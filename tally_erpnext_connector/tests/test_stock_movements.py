"""
Stock that moved in ERPNext moves in Tally.

Stock Entries and Stock Reconciliations reached Tally as money only, as
journals built from their ledger entries, so Tally's stock summary moved on
invoices alone. With the switch on, each also goes as a Stock Journal carrying
what moved, and nothing else changes: their money still goes as it did.
"""

from __future__ import annotations

from decimal import Decimal

import frappe
from frappe.tests import IntegrationTestCase

from tally_erpnext_connector.tally import extract as ex
from tally_erpnext_connector.tally.extract.stock import STOCK_SUFFIX, _stock_movements

D = Decimal


def _forget():
	cache = getattr(frappe.local, "request_cache", None)
	if cache is not None:
		cache.clear()
	frappe.clear_document_cache("Tally Settings", "Tally Settings")


class TestStockEntriesBecomeStockJournals(IntegrationTestCase):
	def setUp(self):
		self.company = frappe.db.get_value(
			"Stock Ledger Entry", {"voucher_type": "Stock Entry", "is_cancelled": 0}, "company"
		)
		if not self.company:
			self.skipTest("no stock entry has moved stock here")

	def test_one_stock_journal_per_entry_that_moved_anything(self):
		vouchers = _stock_movements(self.company, None, None)
		self.assertTrue(vouchers)
		for voucher in vouchers:
			with self.subTest(voucher=voucher.number):
				self.assertTrue(voucher.stock_only)
				self.assertEqual(voucher.kind, "Stock Journal")
				self.assertEqual(voucher.remote_id, voucher.number + STOCK_SUFFIX)
				self.assertEqual(voucher.lines, [])

	def test_each_item_moves_by_what_the_stock_ledger_says(self):
		with_godowns = frappe.db.get_single_value("Tally Settings", "include_godowns")
		for voucher in _stock_movements(self.company, None, None):
			expected = {}
			for row in frappe.get_all(
				"Stock Ledger Entry",
				filters={"voucher_no": voucher.number, "is_cancelled": 0},
				fields=["item_code", "actual_qty"],
			):
				expected[row.item_code] = expected.get(row.item_code, D("0")) + D(str(row.actual_qty))
			got = {}
			for line in voucher.inventory:
				signed = line.quantity if line.coming_in else -line.quantity
				got[line.item] = got.get(line.item, D("0")) + signed
			with self.subTest(voucher=voucher.number):
				for item, quantity in expected.items():
					if quantity or with_godowns:
						self.assertEqual(got.get(_name(item), D("0")), quantity, item)


def _name(code):
	from tally_erpnext_connector.tally.extract.naming import stock_item_name

	return stock_item_name(code)


class TestACountGoesAsTheDifference(IntegrationTestCase):
	"""A count of an item without batches stores what the quantity became and
	moves nothing in `actual_qty`. What Tally needs is how far it moved."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.company = frappe.db.get_value("Company", {}, "name")
		cls.item = frappe.db.get_value("Item", {"is_stock_item": 1, "has_batch_no": 0}, "name")
		if not cls.item:
			raise cls.skipTest(cls, "no stock item here")
		cls.warehouse = (
			frappe.get_doc(
				{"doctype": "Warehouse", "warehouse_name": "Count Probe Store", "company": cls.company}
			)
			.insert(ignore_permissions=True)
			.name
		)
		uom = frappe.db.get_value("Item", cls.item, "stock_uom")
		for voucher_type, voucher_no, moved, after, when, value in (
			("Stock Entry", "COUNT-PROBE-IN", 5, 5, "2026-04-01 10:00:00", 500),
			("Stock Reconciliation", "COUNT-PROBE-UP", 0, 8, "2026-04-02 10:00:00", 300),
			("Stock Reconciliation", "COUNT-PROBE-DOWN", 0, 6, "2026-04-03 10:00:00", -200),
		):
			frappe.get_doc(
				{
					"doctype": "Stock Ledger Entry",
					"company": cls.company,
					"item_code": cls.item,
					"warehouse": cls.warehouse,
					"stock_uom": uom,
					"posting_date": when[:10],
					"posting_time": when[11:],
					"posting_datetime": when,
					"voucher_type": voucher_type,
					"voucher_no": voucher_no,
					"actual_qty": moved,
					"qty_after_transaction": after,
					"valuation_rate": 100,
					"stock_value_difference": value,
					"is_cancelled": 0,
					"docstatus": 1,
				}
			).db_insert()

	def _only(self, name):
		(voucher,) = _stock_movements(self.company, None, None, only=name)
		(line,) = voucher.inventory
		return voucher, line

	def test_a_count_above_the_books_comes_in(self):
		voucher, line = self._only("COUNT-PROBE-UP")
		self.assertEqual((line.quantity, line.coming_in), (D("3"), True))
		self.assertEqual(voucher.narration, "Stock Reconciliation COUNT-PROBE-UP")

	def test_a_count_below_the_books_goes_out(self):
		_voucher, line = self._only("COUNT-PROBE-DOWN")
		self.assertEqual((line.quantity, line.coming_in), (D("2"), False))
		self.assertEqual(line.amount, D("200.00"))

	def test_the_opening_is_what_the_last_row_before_the_date_left(self):
		"""Six counted on the third, worth six hundred: held, so negative."""
		from tally_erpnext_connector.tally.extract.masters import _opening_stock

		frappe.db.set_value(
			"Stock Ledger Entry",
			{"voucher_no": "COUNT-PROBE-DOWN"},
			"stock_value",
			600,
			update_modified=False,
		)
		opening = _opening_stock(self.company, "2026-04-04", godowns=True)
		mine = [row for row in opening.get(self.item, []) if row[0] and "Count Probe Store" in row[0]]
		self.assertEqual([(q, v) for _g, q, v in mine], [(D("6"), D("-600.00"))])
		before = _opening_stock(self.company, "2026-04-02", godowns=True)
		mine = [row for row in before.get(self.item, []) if row[0] and "Count Probe Store" in row[0]]
		self.assertEqual([q for _g, q, _v in mine], [D("5")])


class TestTheSwitch(IntegrationTestCase):
	def setUp(self):
		self.company = frappe.db.get_value(
			"Stock Ledger Entry", {"voucher_type": "Stock Entry", "is_cancelled": 0}, "company"
		)
		if not self.company:
			self.skipTest("no stock entry has moved stock here")
		self.saved = {
			field: frappe.db.get_single_value("Tally Settings", field)
			for field in ("send_stock_movements", "send_voucher_inventory")
		}
		self.addCleanup(self._restore)

	def _restore(self):
		frappe.db.set_single_value("Tally Settings", dict(self.saved))
		_forget()

	def _journals(self, **values):
		frappe.db.set_single_value("Tally Settings", values)
		_forget()
		return [v for v in ex.extract(self.company, None, None).vouchers if v.stock_only]

	def test_off_sends_none(self):
		self.assertEqual(self._journals(send_stock_movements=0, send_voucher_inventory=1), [])

	def test_on_sends_them(self):
		self.assertTrue(self._journals(send_stock_movements=1, send_voucher_inventory=1))

	def test_an_accounting_only_company_gets_none(self):
		"""Folding a stock journal to accounting would leave an empty voucher."""
		self.assertEqual(self._journals(send_stock_movements=1, send_voucher_inventory=0), [])
