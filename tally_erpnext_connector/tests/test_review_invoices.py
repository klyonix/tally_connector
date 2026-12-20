"""
Sales and purchase vouchers keyed in Tally, brought back as draft invoices.

Tally is stood in for as in the review list's own tests. Its vouchers come in
both shapes Tally writes an item invoice in: the stock lines in a list of their
own with the sales ledger inside each, as an export writes them, and the stock
lines inside the purchase ledger's own line, as a collection read can return
them. Nothing here is committed.
"""

from __future__ import annotations

import json
from decimal import Decimal
from xml.sax.saxutils import escape

import frappe
from frappe.tests import IntegrationTestCase

from tally_erpnext_connector.tally.books import iter_vouchers
from tally_erpnext_connector.tally.extract.naming import _party_names, stock_item_name
from tally_erpnext_connector.tests.test_review_list import FakeTally, _entry
from tally_erpnext_connector.utils import inbox
from tally_erpnext_connector.utils.ledgers import ledger_name

TALLY = "Invoice Probe Co"
CUSTOMER = "Invoice Probe Customer"
SUPPLIER = "Invoice Probe Supplier"
ITEM = "Invoice Probe Widget"


def _stock_line(item, quantity, rate, amount, ledger):
	"""A stock line as an export writes it, with its ledger inside."""
	return (
		f"<ALLINVENTORYENTRIES.LIST><STOCKITEMNAME>{escape(item)}</STOCKITEMNAME>"
		f"<RATE>{rate}/Nos</RATE><AMOUNT>{amount}</AMOUNT>"
		f"<ACTUALQTY> {quantity} Nos</ACTUALQTY><BILLEDQTY> {quantity} Nos</BILLEDQTY>"
		f"<ACCOUNTINGALLOCATIONS.LIST><LEDGERNAME>{escape(ledger)}</LEDGERNAME>"
		f"<AMOUNT>{amount}</AMOUNT></ACCOUNTINGALLOCATIONS.LIST></ALLINVENTORYENTRIES.LIST>"
	)


def _ledger_with_stock(ledger, amount, item, quantity, rate):
	"""A ledger line carrying its stock lines inside, as a collection read can return it."""
	return (
		f"<ALLLEDGERENTRIES.LIST><LEDGERNAME>{escape(ledger)}</LEDGERNAME><AMOUNT>{amount}</AMOUNT>"
		f"<INVENTORYALLOCATIONS.LIST><STOCKITEMNAME>{escape(item)}</STOCKITEMNAME>"
		f"<RATE>{rate}/Nos</RATE><AMOUNT>{amount}</AMOUNT><BILLEDQTY> {quantity} Nos</BILLEDQTY>"
		"</INVENTORYALLOCATIONS.LIST></ALLLEDGERENTRIES.LIST>"
	)


def _invoice(kind, number, guid, alter, parts, reference=""):
	ref = f"<REFERENCE>{reference}</REFERENCE><REFERENCEDATE>20260408</REFERENCEDATE>" if reference else ""
	return (
		f'<VOUCHER VCHTYPE="{kind}"><DATE>20260410</DATE><VOUCHERTYPENAME>{kind}</VOUCHERTYPENAME>'
		f"<VOUCHERNUMBER>{number}</VOUCHERNUMBER><GUID>{guid}</GUID><MASTERID>{alter + 2000}</MASTERID>"
		f"<ALTERID>{alter}</ALTERID><NARRATION>Keyed in Tally</NARRATION>{ref}"
		f"<ISCANCELLED>No</ISCANCELLED><ISINVOICE>Yes</ISINVOICE>{''.join(parts)}</VOUCHER>"
	)


def _leaf(company, name, root_type, account_type=""):
	"""A leaf account of the company, made for the test."""
	found = frappe.db.get_value("Account", {"company": company, "account_name": name}, "name")
	if found:
		return found
	parent = None
	if account_type == "Tax":
		parent = frappe.db.get_value(
			"Account", {"company": company, "is_group": 1, "account_type": "Tax"}, "name"
		)
	parent = parent or frappe.db.get_value(
		"Account", {"company": company, "is_group": 1, "root_type": root_type}, "name", order_by="lft"
	)
	return (
		frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": name,
				"parent_account": parent,
				"company": company,
				"account_type": account_type,
			}
		)
		.insert(ignore_permissions=True)
		.name
	)


def _party(doctype, name):
	if not frappe.db.exists(doctype, {f"{doctype.lower()}_name": name}):
		values = {"doctype": doctype, f"{doctype.lower()}_name": name}
		if doctype == "Customer":
			values.update(
				customer_group=frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
				territory=frappe.db.get_value("Territory", {"is_group": 0}, "name") or "All Territories",
			)
		else:
			values["supplier_group"] = frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
		frappe.get_doc(values).insert(ignore_permissions=True)
	code = frappe.db.get_value(doctype, {f"{doctype.lower()}_name": name}, "name")
	# The names are kept for the request, and this party may be newer than them.
	cache = getattr(frappe.local, "request_cache", None)
	if cache is not None:
		cache.clear()
	return code, _party_names()[(doctype, code)]


class TestInvoicesFromTally(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.company = frappe.db.get_value("Company", {}, "name")
		frappe.db.set_single_value(
			"Tally Settings",
			{
				"sync_enabled": 1,
				"erpnext_company": cls.company,
				"company_name_in_tally": TALLY,
				"inbox_from_date": None,
				"inbox_checkpoint": 0,
				"inbox_master_checkpoint": 0,
			},
		)
		frappe.clear_document_cache("Tally Settings", "Tally Settings")
		if not frappe.db.exists("Item", ITEM):
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": ITEM,
					"item_name": ITEM,
					"item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
					"stock_uom": "Nos",
					"is_stock_item": 0,
					"gst_hsn_code": "84713010",
				}
			).insert(ignore_permissions=True)
		cls._forget()
		cls.customer, customer_ledger = _party("Customer", CUSTOMER)
		cls.supplier, supplier_ledger = _party("Supplier", SUPPLIER)
		cls.income = _leaf(cls.company, "Invoice Probe Sales", "Income")
		cls.expense = _leaf(cls.company, "Invoice Probe Purchases", "Expense")
		cls.tax = _leaf(cls.company, "Invoice Probe Tax", "Liability", "Tax")
		cls.freight = _leaf(cls.company, "Invoice Probe Freight", "Income")
		income, expense = ledger_name(cls.income, cls.company), ledger_name(cls.expense, cls.company)
		tax, freight = ledger_name(cls.tax, cls.company), ledger_name(cls.freight, cls.company)
		item = stock_item_name(ITEM, ITEM)

		cls.tally = FakeTally(
			{
				# 40 at 250, a tenth off on the rate, freight, and tax at 18% on the net.
				"i-sale": (
					21,
					_invoice(
						"Sales",
						"S-I1",
						"i-sale",
						21,
						[
							_entry(customer_ledger, "-10820.00"),
							_entry(tax, "1620.00"),
							_entry(freight, "200.00"),
							_stock_line(item, 40, "250.00", "9000.00", income),
						],
					),
				),
				"i-purchase": (
					22,
					_invoice(
						"Purchase",
						"P-I2",
						"i-purchase",
						22,
						[
							_entry(supplier_ledger, "5900.00"),
							_ledger_with_stock(expense, "-5000.00", item, 10, "500.00"),
							_entry(tax, "-900.00"),
						],
						reference="SUP/77",
					),
				),
				"i-unknown": (
					23,
					_invoice(
						"Sales",
						"S-I3",
						"i-unknown",
						23,
						[
							_entry(customer_ledger, "-100.00"),
							_stock_line("Thing Nobody Has", 1, "100.00", "100.00", income),
						],
					),
				),
				"i-no-items": (
					24,
					_invoice(
						"Sales",
						"S-I4",
						"i-no-items",
						24,
						[_entry(customer_ledger, "-50.00"), _entry(income, "50.00")],
					),
				),
			}
		)
		cls.first = inbox.read_from_tally("2026-04-01", connector=cls.tally)
		cls.sorted = {
			r.guid: (r.status, r.problems or "")
			for r in frappe.get_all(
				inbox.DOCTYPE, filters={"tally_company": TALLY}, fields=["guid", "status", "problems"]
			)
		}

	@staticmethod
	def _forget():
		cache = getattr(frappe.local, "request_cache", None)
		if cache is not None:
			cache.clear()
		frappe.clear_document_cache("Tally Settings", "Tally Settings")

	def _row(self, guid):
		return frappe.get_doc(inbox.DOCTYPE, {"guid": guid, "tally_company": TALLY})

	def test_item_invoices_wait_and_one_without_items_does_not(self):
		self.assertTrue(self.first["success"], self.first)
		self.assertEqual(self.sorted["i-sale"], (inbox.WAITING, ""))
		self.assertEqual(self.sorted["i-purchase"], (inbox.WAITING, ""))
		self.assertEqual(self.sorted["i-no-items"][0], inbox.NOT_SUPPORTED)

	def test_a_sale_becomes_a_draft_sales_invoice_with_tallys_total(self):
		row = self._row("i-sale")
		name = inbox.approve(row.name)
		invoice = frappe.get_doc("Sales Invoice", name)
		self.assertEqual((invoice.docstatus, invoice.customer), (0, self.customer))
		self.assertEqual(invoice.update_stock, 0)
		self.assertEqual(len(invoice.items), 1)
		line = invoice.items[0]
		self.assertEqual((line.item_code, line.qty, line.rate), (ITEM, 40, 225))
		self.assertEqual((line.amount, line.income_account), (9000, self.income))
		taxes = {t.account_head: t for t in invoice.taxes}
		self.assertEqual((taxes[self.tax].charge_type, taxes[self.tax].rate), ("On Net Total", 18))
		self.assertEqual((taxes[self.freight].charge_type, taxes[self.freight].tax_amount), ("Actual", 200))
		self.assertEqual(invoice.grand_total, 10820)
		self.assertIn("From Tally: Sales S-I1", invoice.remarks)

		row.reload()
		self.assertEqual((row.status, row.erpnext_doctype), (inbox.APPROVED, "Sales Invoice"))
		from tally_erpnext_connector.utils.sync_ledger import EXISTING

		record = frappe.get_doc("Tally Sync Record", {"source_name": name, "tally_company": TALLY})
		self.assertEqual((record.source_doctype, record.outcome), ("Sales Invoice", EXISTING))

	def test_a_purchase_read_with_its_stock_inside_the_ledger_becomes_a_purchase_invoice(self):
		row = self._row("i-purchase")
		items = json.loads(row.get("items"))
		self.assertEqual([i["tally_item"] for i in items], [ITEM], "stock lines inside a ledger are read")
		name = inbox.approve(row.name)
		invoice = frappe.get_doc("Purchase Invoice", name)
		self.assertEqual((invoice.supplier, invoice.bill_no), (self.supplier, "SUP/77"))
		self.assertEqual(str(invoice.bill_date), "2026-04-08")
		line = invoice.items[0]
		self.assertEqual((line.qty, line.rate, line.expense_account), (10, 500, self.expense))
		self.assertEqual(invoice.grand_total, 5900)

	def test_an_item_erpnext_does_not_have_is_named_and_stops_approval(self):
		row = self._row("i-unknown")
		self.assertIn("Thing Nobody Has", row.problems)
		with self.assertRaises(frappe.ValidationError):
			inbox.approve(row.name)

	def test_a_total_that_is_not_tallys_keeps_no_draft(self):
		row = self._row("i-sale")
		_lines, plan, problems = inbox._check(
			inbox._voucher_from(row), inbox.ledger_map(self.company), self.company, inbox._settings()
		)
		self.assertEqual(problems, [])
		plan["total"] = "10821.00"
		before = frappe.db.count("Sales Invoice", {"customer": self.customer, "docstatus": 0})
		with self.assertRaises(frappe.ValidationError):
			inbox._make_invoice(row, plan)
		self.assertEqual(
			frappe.db.count("Sales Invoice", {"customer": self.customer, "docstatus": 0}), before
		)
		self.assertIn("10821.00", self._row("i-sale").problems)


class TestBothShapesOfAnItemInvoice(IntegrationTestCase):
	"""The reader takes either shape, and counts no line twice."""

	def _read(self, parts):
		body = f"<ENVELOPE><BODY><DATA><COLLECTION>{_invoice('Sales', 'S-X', 'g-x', 1, parts)}</COLLECTION></DATA></BODY></ENVELOPE>"
		return next(iter_vouchers(body.encode(), skip_unposted=False))

	def test_stock_lines_with_the_ledger_inside(self):
		voucher = self._read(
			[
				_entry("Asha Textiles", "-118.00"),
				_entry("GST", "18.00"),
				_stock_line("Yarn", 2, "50.00", "100.00", "Sales"),
			]
		)
		self.assertTrue(voucher.balances())
		self.assertEqual(
			[(i.item, i.quantity, i.ledger) for i in voucher.items], [("Yarn", Decimal(2), "Sales")]
		)

	def test_stock_lines_inside_the_ledger(self):
		voucher = self._read(
			[
				_entry("Asha Textiles", "-118.00"),
				_entry("GST", "18.00"),
				_ledger_with_stock("Sales", "100.00", "Yarn", 2, "50.00"),
			]
		)
		self.assertTrue(voucher.balances())
		self.assertEqual([(i.item, i.ledger) for i in voucher.items], [("Yarn", "Sales")])

	def test_both_at_once_count_the_sales_ledger_once(self):
		voucher = self._read(
			[
				_entry("Asha Textiles", "-118.00"),
				_entry("GST", "18.00"),
				_entry("Sales", "100.00"),
				_stock_line("Yarn", 2, "50.00", "100.00", "Sales"),
			]
		)
		self.assertTrue(voucher.balances(), voucher.total())
		self.assertEqual(len(voucher.items), 1)
