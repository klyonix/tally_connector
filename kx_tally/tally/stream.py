"""
A Tally export, opened as something a strict XML parser can read, in pieces.

Tally's own exports are not well-formed XML, and a real one taught the two
things this module exists for.

**Tally writes characters XML 1.0 forbids.** It prefixes its system values with
`&#4;` - `&#4; Not Applicable`, `&#4; Unknown` - 50,193 times in one company's
masters, and a transactions file carried 1,159 raw control characters besides.
A strict parser stops at the first, at line 49. Python's own `ElementTree`,
which is what a first attempt at an importer reaches for, cannot read the file
at all.

**Parsing leniently instead corrupts it, silently.** lxml's `recover=True` reads
the whole file - and after the first bad reference it drops later entities, so
`Duties &amp; Taxes` came out as `Duties  Taxes`. Sixty-seven ledgers named by
vouchers then failed to match their own masters, where the true number is ten.
A parser that invents a mismatch is worse than one that stops.

So the forbidden characters are removed from the text **before** a strict parse,
and nothing else is touched. It streams: a year of vouchers is hundreds of
megabytes as UTF-16, and 6 MB as a zip, which is how it arrives - Frappe refuses
an upload over 25 MB, and the zip is read without being unpacked to disk.

Pure: no frappe.
"""

from __future__ import annotations

import codecs
import io
import re
import zipfile
from collections import Counter

from lxml import etree

# Numeric character references to code points XML 1.0 does not allow: C0
# controls other than tab, line feed and carriage return. Decimal and hex.
FORBIDDEN_REFERENCE = re.compile(
	r"&#(?:[xX]0*(?:[0-8bBcCeEfF]|1[0-9a-fA-F])|0*(?:[0-8]|1[124-9]|2[0-9]|3[01]));"
)
# The same code points, written raw.
FORBIDDEN_CHARACTER = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

# A declaration of its own entities is the one thing a Tally export never has,
# and the one thing a file built to exhaust a parser needs. Refused rather than
# read, because the parse below has the size limits lifted for large files.
DECLARATION = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)

# The largest single file a zip may unpack to. A year of one large company's
# vouchers is a few hundred megabytes as UTF-16; this is several times that,
# and well short of what would fill a worker's disk or memory.
MAX_UNPACKED = 2 << 30

CHUNK = 1 << 20


class UnsafeExport(ValueError):
	"""A file this reader will not open, with the reason in words."""


class CleanStream(io.RawIOBase):
	"""UTF-16 or UTF-8 in, UTF-8 out, forbidden characters removed.

	`removed` counts what was taken out, so a caller can say how much of a file
	was cleaned rather than leave it to be wondered about.
	"""

	def __init__(self, binary, owned=()):
		# What this stream opened on the caller's behalf, closed with it.
		self._owned = [binary, *owned]
		head = binary.read(64)
		self._pending = head
		self._decoder = codecs.getincrementaldecoder(_encoding(head))(errors="replace")
		self._raw = binary
		self._out = b""
		self._tail = ""
		self._seen = ""
		self._done = False
		self.removed = Counter()

	def readable(self):
		return True

	def close(self):
		for handle in self._owned:
			try:
				handle.close()
			except Exception:
				pass
		self._owned = []
		super().close()

	def _fill(self, want):
		while len(self._out) < want and not self._done:
			chunk = self._pending + self._raw.read(CHUNK)
			self._pending = b""
			last = not chunk
			text = self._tail + self._decoder.decode(chunk, final=last)
			self._tail = ""
			# A reference split across two chunks would be missed, so anything
			# from an unfinished `&` onwards waits for the next one.
			cut = text.rfind("&")
			if not last and cut != -1 and ";" not in text[cut:]:
				text, self._tail = text[:cut], text[cut:]
			refs = FORBIDDEN_REFERENCE.findall(text)
			chars = FORBIDDEN_CHARACTER.findall(text)
			if refs:
				self.removed["references"] += len(refs)
				text = FORBIDDEN_REFERENCE.sub("", text)
			if chars:
				self.removed["characters"] += len(chars)
				text = FORBIDDEN_CHARACTER.sub("", text)
			# Checked on what the parser will be given, after the removals: a
			# forbidden character inside the word would otherwise hide it from
			# this and not from the parser. And across the join with the last
			# chunk, so a declaration split between two reads is still seen.
			if DECLARATION.search(self._seen + text):
				raise UnsafeExport(
					"This file declares its own document type or entities, which "
					"no Tally export does, so it is not read."
				)
			self._seen = text[-16:]
			self._out += text.encode("utf-8")
			self._done = last

	def readinto(self, buffer):
		self._fill(len(buffer))
		n = min(len(buffer), len(self._out))
		buffer[:n] = self._out[:n]
		self._out = self._out[n:]
		return n


def _encoding(head: bytes) -> str:
	"""How a Tally export is encoded, from its first bytes.

	Tally writes UTF-16 with a byte order mark, but a file saved again by
	another program can lose the mark and keep the encoding. ASCII text as
	UTF-16 is every other byte nought, which UTF-8 text never has, so the
	noughts say which: a nought first is big-endian, a nought second little.
	"""
	if head.startswith((b"\xff\xfe", b"\xfe\xff")):
		return "utf-16"
	sample = head[:64]
	if b"\x00" in sample:
		return "utf-16-be" if sample[:1] == b"\x00" else "utf-16-le"
	return "utf-8-sig"


def _member(archive):
	"""The one XML file in a zip, or the reason there is not one.

	The folders and shadow files a Mac adds to every zip it makes are not the
	export and are passed over. More than one XML is refused rather than
	guessed at: reading the first of a masters file and a day book is reading
	whichever the zip happened to list first.
	"""
	members = [
		m
		for m in archive.infolist()
		if not m.is_dir()
		and m.filename.lower().endswith(".xml")
		and not m.filename.startswith("__MACOSX/")
		and not m.filename.rsplit("/", 1)[-1].startswith("._")
	]
	if not members:
		raise UnsafeExport("That zip has no XML file in it.")
	if len(members) > 1:
		names = ", ".join(m.filename for m in members[:5])
		raise UnsafeExport(f"That zip holds {len(members)} XML files ({names}). Zip one export at a time.")
	member = members[0]
	if member.file_size > MAX_UNPACKED:
		raise UnsafeExport(
			f"{member.filename} unpacks to {member.file_size // (1 << 20):,} MB, which is more "
			"than any one Tally export should be. Export a shorter period."
		)
	return member


def open_export(source):
	"""A clean stream over a Tally export: a path, a file object, or bytes.

	A zip is read from its one `.xml` member, so the file nobody can upload
	at 166 MB arrives at 6 MB. Raises `UnsafeExport` for a file it will not
	read, with the reason in words.
	"""
	owned = []
	if isinstance(source, (bytes, bytearray)):
		source = io.BytesIO(source)
	elif isinstance(source, str):
		# nosemgrep: frappe-security-file-traversal - a path this code made, not one from a request
		source = open(source, "rb")
		owned.append(source)

	head = source.read(4)
	source.seek(0)
	if head.startswith(b"PK\x03\x04"):
		archive = zipfile.ZipFile(source)
		return CleanStream(archive.open(_member(archive)), owned=[archive, *owned])
	return CleanStream(source, owned=owned)


def iter_elements(stream, tags):
	"""Each finished element with one of these tags, strictly parsed.

	The caller reads what it needs and the element is cleared afterwards, so a
	file of any size is held one object at a time.
	"""
	# `huge_tree` because a year of vouchers is past lxml's default limits;
	# entities and the network stay off, because nothing in a Tally export
	# needs either and lifting the limits is what makes them dangerous.
	try:
		for _event, element in etree.iterparse(
			stream, tag=tags, huge_tree=True, resolve_entities=False, no_network=True, load_dtd=False
		):
			yield element
			element.clear()
			parent = element.getparent()
			if parent is not None:
				while element.getprevious() is not None:
					del parent[0]
	finally:
		# Also when the caller stops early, as a reader looking for one value does.
		stream.close()
