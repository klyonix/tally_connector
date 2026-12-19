"""
A large export is written, read back and split a record at a time, and every
byte comes out as it did when each file was built whole.

The whole tree is what cost the memory: 26,000 vouchers took an export to a
gigabyte and 52,000 to 1.6 GB, which is past what a hosted worker is given.
These hold the streamed paths to the whole-tree ones they replace.

Pure: no site.
"""

from __future__ import annotations

import copy
import io
import os
import tempfile
import unittest

from tally_erpnext_connector.tally import golden, package
from tally_erpnext_connector.tally.read import read_company, read_export, read_vouchers
from tally_erpnext_connector.tally.render import _STREAMS, render_masters, render_vouchers

COMPANY = "Demo Traders Pvt Ltd"


def _many(times=40):
	vouchers = [v for name in golden.scenarios() for v in golden.load(name).vouchers]
	out = []
	for i in range(times):
		for v in vouchers:
			c = copy.copy(v)
			c.number = f"{v.number}-{i}"
			out.append(c)
	return out


def _streamed(render, *args, **kwargs):
	buf = io.StringIO()
	written = render(*args, out=buf, **kwargs)
	return buf.getvalue(), written


class TestWritingARecordAtATime(unittest.TestCase):
	def test_every_scenario_is_written_byte_for_byte(self):
		for name in golden.scenarios():
			export = golden.load(name)
			with self.subTest(name):
				self.assertEqual(
					_streamed(render_masters, export.company, export.masters)[0],
					render_masters(export.company, export.masters),
				)
				self.assertEqual(
					_streamed(render_vouchers, export.company, export.vouchers)[0],
					render_vouchers(export.company, export.vouchers),
				)

	def test_a_large_file_is_written_byte_for_byte(self):
		vouchers = _many()
		text, written = _streamed(render_vouchers, COMPANY, vouchers)
		self.assertEqual(text, render_vouchers(COMPANY, vouchers))
		self.assertEqual(written, len(vouchers))

	def test_an_empty_file_is_written_as_before(self):
		self.assertEqual(_streamed(render_vouchers, COMPANY, [])[0], render_vouchers(COMPANY, []))

	def test_no_stream_is_left_open(self):
		_streamed(render_vouchers, COMPANY, _many(2))
		self.assertEqual(_STREAMS, {})


class TestReadingARecordAtATime(unittest.TestCase):
	def setUp(self):
		self.tmp = tempfile.TemporaryDirectory()
		self.addCleanup(self.tmp.cleanup)
		self.masters_text = render_masters(COMPANY, golden.load("sale_domestic_gst").masters)
		self.vouchers_text = render_vouchers(COMPANY, _many())
		self.masters_path = os.path.join(self.tmp.name, "m.xml")
		self.vouchers_path = os.path.join(self.tmp.name, "v.xml")
		with open(self.masters_path, "w", encoding="utf-8") as fh:
			fh.write(self.masters_text)
		with open(self.vouchers_path, "w", encoding="utf-8") as fh:
			fh.write(self.vouchers_text)

	def test_a_file_reads_as_its_text_does(self):
		self.assertEqual(
			read_export(self.masters_path, self.vouchers_path),
			read_export(self.masters_text, self.vouchers_text),
		)

	def test_the_company_is_read_from_a_file(self):
		self.assertEqual(read_company(self.vouchers_path), COMPANY)

	def test_a_document_without_messages_is_read_whole(self):
		bare = (
			"<ENVELOPE><VOUCHER><VOUCHERNUMBER>JV-1</VOUCHERNUMBER><DATE>20260401</DATE></VOUCHER></ENVELOPE>"
		)
		self.assertEqual([v.number for v in read_vouchers(bare)], ["JV-1"])

	def test_the_package_splits_a_file_as_it_splits_its_bytes(self):
		from_path = package.split_vouchers(self.vouchers_path)
		from_bytes = package.split_vouchers(self.vouchers_text.encode("utf-8"))
		self.assertEqual(from_path, from_bytes)

	def test_a_one_month_file_splits_into_itself(self):
		april = [v for v in _many() if v.date.month == 4]
		text = render_vouchers(COMPANY, april).encode("utf-8")
		(part,) = package.split_vouchers(text)
		self.assertEqual(part["content"], text, "a month's file is the file with the other months taken out")

	def test_a_package_built_from_paths_verifies(self):
		zipped, manifest = package.build(self.masters_path, self.vouchers_path, {"tally_company": COMPANY})
		self.assertEqual(package.verify(zipped), [])
		self.assertEqual(manifest["totals"]["vouchers"], len(_many()))


class TestCountingInPieces(unittest.TestCase):
	def test_a_tag_across_a_read_boundary_is_counted_once(self):
		with tempfile.NamedTemporaryFile(delete=False) as fh:
			fh.write(b"x" * ((1 << 20) - 5) + b"<TALLYMESSAGE/>" + b"<TALLYMESSAGE/>")
		self.addCleanup(os.unlink, fh.name)
		self.assertEqual(package._count(fh.name), 2)
		with open(fh.name, "rb") as again:
			self.assertEqual(package._count(again.read()), 2)


if __name__ == "__main__":
	unittest.main()
