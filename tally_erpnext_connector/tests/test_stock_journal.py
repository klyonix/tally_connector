"""
A stock movement as Tally keeps it: a Stock Journal with no ledger.

Pure: no site, no Tally. The shape is the one Tally writes itself, read off a
live TallyPrime's export of a keyed stock journal.
"""

from __future__ import annotations

import datetime
import unittest
from decimal import Decimal

from lxml import etree

from tally_erpnext_connector.tally.model import Export, InventoryLine, Masters, StockItem, Unit, Voucher
from tally_erpnext_connector.tally.read import read_vouchers
from tally_erpnext_connector.tally.render import render_masters, render_vouchers
from tally_erpnext_connector.tally.validate import validate

D = Decimal


def _transfer():
	"""Ten kilos moved from the store to the factory floor at thirty a kilo."""
	return Voucher(
		kind="Stock Journal",
		number="MAT-STE-0001",
		date=datetime.date(2026, 5, 11),
		narration="Stock Entry MAT-STE-0001",
		remote_id="MAT-STE-0001/stock",
		source_doctype="Stock Entry",
		stock_only=True,
		inventory=[
			InventoryLine(
				item="Cotton Yarn",
				quantity=D("10"),
				unit="Kgs",
				rate=D("30"),
				amount=D("300.00"),
				ledger="",
				godown="Stores",
				inward=False,
			),
			InventoryLine(
				item="Cotton Yarn",
				quantity=D("10"),
				unit="Kgs",
				rate=D("30"),
				amount=D("-300.00"),
				ledger="",
				godown="Factory Floor",
				inward=True,
			),
		],
	)


def _voucher_el(voucher):
	root = etree.fromstring(render_vouchers("Demo Traders Pvt Ltd", [voucher]).encode("utf-8"))
	return next(root.iter("VOUCHER"))


class TestTheShapeTallyWrites(unittest.TestCase):
	def setUp(self):
		self.el = _voucher_el(_transfer())

	def test_it_is_a_consumption_view_and_no_invoice(self):
		self.assertEqual(self.el.get("VCHTYPE"), "Stock Journal")
		self.assertEqual(self.el.get("OBJVIEW"), "Consumption Voucher View")
		self.assertEqual(self.el.findtext("ISINVOICE"), "No")

	def test_out_and_in_go_in_their_own_lists(self):
		out = self.el.find("INVENTORYENTRIESOUT.LIST")
		into = self.el.find("INVENTORYENTRIESIN.LIST")
		self.assertEqual(out.findtext("ISDEEMEDPOSITIVE"), "No")
		self.assertEqual(out.findtext("AMOUNT"), "300.00")
		self.assertEqual(out.findtext("BATCHALLOCATIONS.LIST/GODOWNNAME"), "Stores")
		self.assertEqual(into.findtext("ISDEEMEDPOSITIVE"), "Yes")
		self.assertEqual(into.findtext("AMOUNT"), "-300.00")
		self.assertEqual(into.findtext("BATCHALLOCATIONS.LIST/GODOWNNAME"), "Factory Floor")

	def test_it_posts_to_no_ledger(self):
		for tag in ("ALLLEDGERENTRIES.LIST", "LEDGERENTRIES.LIST", "ACCOUNTINGALLOCATIONS.LIST"):
			self.assertIsNone(next(self.el.iter(tag), None), tag)

	def test_the_lines_are_not_repeated_in_the_all_list(self):
		"""Tally's export repeats them there; sending both would move the stock twice."""
		self.assertIsNone(self.el.find("ALLINVENTORYENTRIES.LIST"))

	def test_a_line_moved_at_no_value_keeps_its_direction(self):
		voucher = _transfer()
		for line in voucher.inventory:
			line.amount = D("0")
		el = _voucher_el(voucher)
		self.assertEqual(
			el.findtext("INVENTORYENTRIESIN.LIST/BATCHALLOCATIONS.LIST/GODOWNNAME"), "Factory Floor"
		)
		self.assertEqual(el.findtext("INVENTORYENTRIESOUT.LIST/BATCHALLOCATIONS.LIST/GODOWNNAME"), "Stores")

	def test_without_godowns_there_is_no_batch_row(self):
		voucher = _transfer()
		voucher.inventory = voucher.inventory[:1]
		voucher.inventory[0].godown = None
		el = _voucher_el(voucher)
		self.assertIsNone(el.find("INVENTORYENTRIESOUT.LIST/BATCHALLOCATIONS.LIST"))


class TestReadBackAndChecked(unittest.TestCase):
	def test_it_reads_back_as_a_stock_journal(self):
		xml = render_vouchers("Demo Traders Pvt Ltd", [_transfer()])
		(voucher,) = read_vouchers(xml)
		self.assertTrue(voucher.stock_only)
		self.assertEqual(
			[(l.godown, l.coming_in) for l in voucher.inventory], [("Factory Floor", True), ("Stores", False)]
		)
		self.assertEqual(voucher.imbalance(), 0)

	def test_the_validator_has_nothing_to_say_about_it(self):
		xml = render_vouchers("Demo Traders Pvt Ltd", [_transfer()])
		masters = Masters(
			units=[Unit(symbol="Kgs")], stock_items=[StockItem(name="Cotton Yarn", base_unit="Kgs")]
		)
		report = validate(
			Export(company="Demo Traders Pvt Ltd", masters=masters, vouchers=read_vouchers(xml))
		)
		checks = {f.check for f in report.findings}
		for check in ("invoice view", "balance", "stock ledger"):
			self.assertNotIn(check, checks)


class TestOpeningStock(unittest.TestCase):
	"""What an item held before the first voucher, on its master."""

	def _item_el(self, opening):
		masters = Masters(
			units=[Unit(symbol="Kgs")],
			stock_items=[StockItem(name="Cotton Yarn", base_unit="Kgs", opening=opening)],
		)
		root = etree.fromstring(render_masters("Demo Traders Pvt Ltd", masters).encode("utf-8"))
		return next(root.iter("STOCKITEM"))

	def test_the_total_and_each_location_add_up(self):
		el = self._item_el([("Stores", D("40"), D("-1200.00")), ("Factory Floor", D("15"), D("-450.00"))])
		self.assertEqual(el.findtext("OPENINGBALANCE"), "55.00 Kgs")
		self.assertEqual(el.findtext("OPENINGVALUE"), "-1650.00")
		self.assertEqual(el.findtext("OPENINGRATE"), "30.00/Kgs")
		rows = el.findall("BATCHALLOCATIONS.LIST")
		self.assertEqual([r.findtext("GODOWNNAME") for r in rows], ["Stores", "Factory Floor"])
		self.assertEqual([r.findtext("OPENINGBALANCE") for r in rows], ["40.00 Kgs", "15.00 Kgs"])

	def test_held_stock_is_negative_the_way_tally_reads_it(self):
		el = self._item_el([(None, D("10"), D("-300.00"))])
		self.assertEqual(el.findtext("OPENINGVALUE"), "-300.00")
		self.assertEqual(el.findtext("BATCHALLOCATIONS.LIST/GODOWNNAME"), "Main Location")

	def test_no_opening_sends_none(self):
		el = self._item_el([])
		self.assertIsNone(el.find("OPENINGBALANCE"))
		self.assertIsNone(el.find("BATCHALLOCATIONS.LIST"))


if __name__ == "__main__":
	unittest.main()
