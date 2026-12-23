"""
Opening a Tally export: the encodings it arrives in, the zips it travels in,
and the files no Tally export is.

Pure: no site, no Tally.
"""

from __future__ import annotations

import io
import unittest
import zipfile
from unittest.mock import patch

from tally_erpnext_connector.tally import stream
from tally_erpnext_connector.tally.books import read_groups_and_ledgers
from tally_erpnext_connector.tally.stream import UnsafeExport, open_export

MASTERS = (
	"<ENVELOPE><BODY><IMPORTDATA><REQUESTDATA><TALLYMESSAGE>"
	'<LEDGER NAME="Café Mumbai"><PARENT>Sundry Debtors</PARENT></LEDGER>'
	"</TALLYMESSAGE></REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>"
)


def _read(raw: bytes) -> str:
	return open_export(raw).read().decode("utf-8")


def _zip(**members) -> bytes:
	buffer = io.BytesIO()
	with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
		for name, body in members.items():
			archive.writestr(name.replace("__", "/"), body)
	return buffer.getvalue()


class TestEncodings(unittest.TestCase):
	def test_utf16_with_its_mark(self):
		self.assertEqual(_read(MASTERS.encode("utf-16")), MASTERS)

	def test_utf16_that_lost_its_mark(self):
		"""Saved again by another program, the mark goes and the encoding stays."""
		self.assertEqual(_read(MASTERS.encode("utf-16-le")), MASTERS)
		self.assertEqual(_read(MASTERS.encode("utf-16-be")), MASTERS)

	def test_utf8_with_and_without_its_mark(self):
		self.assertEqual(_read(MASTERS.encode("utf-8")), MASTERS)
		self.assertEqual(_read(MASTERS.encode("utf-8-sig")), MASTERS)

	def test_a_ledger_name_survives_utf16_without_a_mark(self):
		_groups, ledgers, _removed = read_groups_and_ledgers(MASTERS.encode("utf-16-le"))
		self.assertIn("Café Mumbai", ledgers)


class TestFilesNoTallyExportIs(unittest.TestCase):
	BOMB = (
		'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
		'<!ENTITY lol2 "&lol;&lol;&lol;&lol;">]><ENVELOPE>&lol2;</ENVELOPE>'
	)

	def test_a_declaration_of_entities_is_refused(self):
		with self.assertRaises(UnsafeExport):
			_read(self.BOMB.encode("utf-8"))

	def test_it_is_refused_in_utf16_too(self):
		with self.assertRaises(UnsafeExport):
			_read(self.BOMB.encode("utf-16"))

	def test_a_forbidden_character_inside_the_word_does_not_hide_it(self):
		"""Tally's own `&#4;` is removed before parsing, so it must be removed
		before this looks as well."""
		with self.assertRaises(UnsafeExport):
			_read(b'<!DOC&#4;TYPE x [<!ENTITY a "b">]><x>&a;</x>')

	def test_a_declaration_split_between_two_reads_is_still_seen(self):
		raw = b" " * 62 + b'<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>'
		with patch.object(stream, "CHUNK", 5), self.assertRaises(UnsafeExport):
			_read(raw)

	def test_the_parser_never_expands_an_entity_it_was_handed(self):
		"""Belt and braces: were a declaration ever to reach the parser, it is
		not acted on."""
		raw = io.BytesIO(b'<!DOCTYPE x [<!ENTITY a "expanded">]><x><LEDGER NAME="n">&a;</LEDGER></x>')
		texts = [el.text for el in stream.iter_elements(raw, ("LEDGER",))]
		self.assertNotIn("expanded", texts)


class TestZips(unittest.TestCase):
	def test_the_one_export_in_a_zip_is_read(self):
		self.assertEqual(_read(_zip(**{"Master.xml": MASTERS})), MASTERS)

	def test_what_a_mac_adds_to_a_zip_is_passed_over(self):
		raw = _zip(**{"__MACOSX__._Master.xml": "junk", "._Master.xml": "junk", "Master.xml": MASTERS})
		self.assertEqual(_read(raw), MASTERS)

	def test_an_export_in_utf16_inside_a_zip(self):
		self.assertEqual(_read(_zip(**{"DayBook.xml": MASTERS.encode("utf-16")})), MASTERS)

	def test_two_exports_in_one_zip_are_refused_not_guessed_between(self):
		with self.assertRaises(UnsafeExport) as raised:
			_read(_zip(**{"Master.xml": MASTERS, "DayBook.xml": MASTERS}))
		self.assertIn("2 XML files", str(raised.exception))

	def test_a_zip_without_an_export_is_refused(self):
		with self.assertRaises(UnsafeExport):
			_read(_zip(**{"notes.txt": "hello"}))

	def test_a_zip_that_unpacks_to_more_than_any_export_is_refused(self):
		with patch.object(stream, "MAX_UNPACKED", 100), self.assertRaises(UnsafeExport):
			_read(_zip(**{"Master.xml": MASTERS}))


if __name__ == "__main__":
	unittest.main()
