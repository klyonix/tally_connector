"""
Credit and debit notes keyed in Tally, brought back as draft returns.

A credit note is a sale returned and becomes a Sales Invoice return; a debit
note is a purchase returned and becomes a Purchase Invoice return. Where the
party's line names the bill the note settles, and ERPNext has that invoice,
the return is made against it. Nothing here is committed.
"""

from __future__ import annotations

import frappe
from frappe.tests import IntegrationTestCase

from tally_erpnext_connector.tally.extract.naming import stock_item_name
from tally_erpnext_connector.tests.test_review_invoices import (
	ITEM,
	_invoice,
	_leaf,
	_ledger_with_stock,
	_party,
	_stock_line,
)
from tally_erpnext_connector.tests.test_review_list import FakeTally, _entry
from tally_erpnext_connector.utils import inbox
from tally_erpnext_connector.utils.ledgers import ledger_name

TALLY = "Note Probe Co"
CUSTOMER = "Note Probe Customer"
SUPPLIER = "Note Probe Supplier"


class TestNotesFromTally(IntegrationTestCase):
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
		cls.customer, customer_ledger = _party("Customer", CUSTOMER)
		cls.supplier, supplier_ledger = _party("Supplier", SUPPLIER)
		cls.income = _leaf(cls.company, "Note Probe Sales", "Income")
		cls.expense = _leaf(cls.company, "Note Probe Purchases", "Expense")
		cls.tax = _leaf(cls.company, "Note Probe Tax", "Liability", "Tax")
		income, expense = ledger_name(cls.income, cls.company), ledger_name(cls.expense, cls.company)
		tax = ledger_name(cls.tax, cls.company)
		item = stock_item_name(ITEM, ITEM)

		# An invoice ERPNext made and sent, which a credit note in Tally names.
		cls.original_sale = cls._sale(10, 250)

		cls.tally = FakeTally(
			{
				# 4 returned at 250, tax at 18% returned with them; no bill named.
				"n-credit": (
					31,
					_invoice(
						"Credit Note",
						"CN-1",
						"n-credit",
						31,
						[
							_entry(customer_ledger, "1180.00"),
							_entry(tax, "-180.00"),
							_stock_line(item, 4, "250.00", "-1000.00", income),
						],
					),
				),
				# 2 returned against the invoice ERPNext sent.
				"n-against": (
					32,
					_invoice(
						"Credit Note",
						"CN-2",
						"n-against",
						32,
						[
							_entry(customer_ledger, "500.00", bill=(cls.original_sale, "Agst Ref")),
							_stock_line(item, 2, "250.00", "-500.00", income),
						],
					),
				),
				# A purchase keyed in Tally, and a debit note against its bill.
				"n-purchase": (
					33,
					_invoice(
						"Purchase",
						"P-N1",
						"n-purchase",
						33,
						[
							_entry(supplier_ledger, "5000.00"),
							_ledger_with_stock(expense, "-5000.00", item, 10, "500.00"),
						],
						reference="SUP/91",
					),
				),
				"n-debit": (
					34,
					_invoice(
						"Debit Note",
						"DN-1",
						"n-debit",
						34,
						[
							_entry(supplier_ledger, "-1500.00", bill=("P-N1", "Agst Ref")),
							_ledger_with_stock(expense, "1500.00", item, 3, "500.00"),
						],
						reference="SUP/91-R",
					),
				),
				"n-no-items": (
					35,
					_invoice(
						"Credit Note",
						"CN-3",
						"n-no-items",
						35,
						[_entry(customer_ledger, "50.00"), _entry(income, "-50.00")],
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

	@classmethod
	def _sale(cls, qty, rate):
		invoice = frappe.get_doc(
			{
				"doctype": "Sales Invoice",
				"company": cls.company,
				"customer": cls.customer,
				"set_posting_time": 1,
				"posting_date": "2026-04-01",
				"due_date": "2026-04-01",
				"update_stock": 0,
				"items": [{"item_code": ITEM, "qty": qty, "rate": rate, "income_account": cls.income}],
			}
		).insert(ignore_permissions=True)
		invoice.submit()
		return invoice.name

	def _row(self, guid):
		return frappe.get_doc(inbox.DOCTYPE, {"guid": guid, "tally_company": TALLY})

	def test_notes_with_items_wait_and_one_without_items_does_not(self):
		self.assertTrue(self.first["success"], self.first)
		for guid in ("n-credit", "n-against", "n-purchase", "n-debit"):
			self.assertEqual(self.sorted[guid], (inbox.WAITING, ""), guid)
		status, reason = self.sorted["n-no-items"]
		self.assertEqual(status, inbox.NOT_SUPPORTED)
		self.assertIn("Sales Invoice return", reason)

	def test_a_credit_note_becomes_a_sales_invoice_return(self):
		row = self._row("n-credit")
		name = inbox.approve(row.name)
		note = frappe.get_doc("Sales Invoice", name)
		self.assertEqual((note.docstatus, note.is_return, note.customer), (0, 1, self.customer))
		self.assertFalse(note.return_against)
		line = note.items[0]
		self.assertEqual((line.item_code, line.qty, line.rate), (ITEM, -4, 250))
		self.assertEqual(line.income_account, self.income)
		tax = note.taxes[0]
		self.assertEqual((tax.account_head, tax.charge_type, tax.rate), (self.tax, "On Net Total", 18))
		self.assertEqual(note.grand_total, -1180)
		self.assertIn("From Tally: Credit Note CN-1", note.remarks)
		row.reload()
		self.assertEqual((row.status, row.erpnext_doctype), (inbox.APPROVED, "Sales Invoice"))

	def test_a_credit_note_naming_an_erpnext_invoice_is_made_against_it(self):
		name = inbox.approve(self._row("n-against").name)
		note = frappe.get_doc("Sales Invoice", name)
		self.assertEqual((note.is_return, note.return_against), (1, self.original_sale))
		self.assertEqual((note.items[0].qty, note.grand_total), (-2, -500))

	def test_a_debit_note_against_a_purchase_from_tally_is_made_against_its_invoice(self):
		purchase = inbox.approve(self._row("n-purchase").name)
		frappe.get_doc("Purchase Invoice", purchase).submit()
		name = inbox.approve(self._row("n-debit").name)
		note = frappe.get_doc("Purchase Invoice", name)
		self.assertEqual((note.is_return, note.return_against), (1, purchase))
		self.assertEqual((note.supplier, note.bill_no), (self.supplier, "SUP/91-R"))
		line = note.items[0]
		self.assertEqual((line.qty, line.rate, line.expense_account), (-3, 500, self.expense))
		self.assertEqual(note.grand_total, -1500)

	def test_only_a_submitted_invoice_of_the_same_party_named_agst_ref_is_returned_against(self):
		from decimal import Decimal

		from tally_erpnext_connector.tally.books import BillRef

		def against(party, name, kind="Agst Ref"):
			return inbox._returned_invoice(
				"Sales Invoice", party, [BillRef(name, kind, Decimal(1))], self.company
			)

		self.assertEqual(against(self.customer, self.original_sale), self.original_sale)
		self.assertIsNone(against(self.customer, self.original_sale, "New Ref"))
		self.assertIsNone(against(self.customer, "No Such Bill"))
		other, _ledger = _party("Customer", "Note Probe Other Customer")
		self.assertIsNone(against(other, self.original_sale))
