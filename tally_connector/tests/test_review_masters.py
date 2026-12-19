"""
Ledgers and stock items created in Tally, brought back through the review list.

The stand-in Tally answers with its groups, the ledgers and items changed past
a count, and a payment keyed in Tally to a ledger only Tally has. Approving the
ledger makes the account, and the payment is ready straight after, without
another read. Nothing here is committed.
"""

from __future__ import annotations

from xml.sax.saxutils import escape

import frappe
from frappe.tests import IntegrationTestCase

from tally_connector.tests.test_review_list import FakeTally, _entry, _voucher
from tally_connector.utils import inbox, inbox_masters
from tally_connector.utils.ledgers import group_name, ledger_name

TALLY = "Masters Probe Co"
GSTIN = "33AABCA1234F1ZG"


def _group(name, parent, revenue, positive, reserved=""):
	reserved_el = f"<RESERVEDNAME>{escape(reserved)}</RESERVEDNAME>" if reserved else ""
	return (
		f'<GROUP NAME="{escape(name)}"><PARENT>{escape(parent)}</PARENT>{reserved_el}'
		f"<ISREVENUE>{revenue}</ISREVENUE><ISDEEMEDPOSITIVE>{positive}</ISDEEMEDPOSITIVE></GROUP>"
	)


def _ledger(name, parent, alter, inner=""):
	return (
		alter,
		f'<LEDGER NAME="{escape(name)}"><PARENT>{escape(parent)}</PARENT><GUID>l-{alter}</GUID>'
		f"<MASTERID>{alter}</MASTERID><ALTERID>{alter}</ALTERID>{inner}</LEDGER>",
	)


def _item(name, unit, alter, hsn=""):
	hsn_el = f"<HSNDETAILS.LIST><HSNCODE>{hsn}</HSNCODE></HSNDETAILS.LIST>" if hsn else ""
	return (
		alter,
		f'<STOCKITEM NAME="{escape(name)}"><PARENT>&#4; Primary</PARENT><BASEUNITS>{escape(unit)}</BASEUNITS>'
		f"<GUID>i-{alter}</GUID><MASTERID>{alter}</MASTERID><ALTERID>{alter}</ALTERID>{hsn_el}</STOCKITEM>",
	)


class TestBringingMastersBack(IntegrationTestCase):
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
		cls.expense_group = frappe.db.get_value(
			"Account",
			{"company": cls.company, "root_type": "Expense", "is_group": 1, "parent_account": ["is", "set"]},
			"name",
		)
		cls.bank = frappe.db.get_value(
			"Account", {"company": cls.company, "account_type": "Bank", "is_group": 0}, "name"
		)
		expenses = group_name(cls.expense_group, cls.company)
		bank = ledger_name(cls.bank, cls.company)
		cls.uom = frappe.db.get_value("UOM", {}, "name")
		groups = "".join(
			[
				_group("Current Assets", "&#4; Primary", "No", "Yes", "Current Assets"),
				_group("Customers", "Current Assets", "No", "Yes", "Sundry Debtors"),
				_group(expenses, "&#4; Primary", "Yes", "Yes"),
				_group("Courier Costs", expenses, "Yes", "Yes"),
			]
		)
		gst = f"<LEDGSTREGDETAILS.LIST><GSTREGISTRATIONTYPE>Regular</GSTREGISTRATIONTYPE><GSTIN>{GSTIN}</GSTIN></LEDGSTREGDETAILS.LIST>"
		cls.tally = FakeTally(
			{
				"g-courier": (
					31,
					_voucher(
						"Payment",
						"P-M1",
						"g-courier",
						31,
						[
							_entry("Masters Probe Courier Charges", "-450.00"),
							_entry(bank, "450.00"),
						],
					),
				),
			},
			groups=groups,
			ledgers=[
				_ledger("Masters Probe Kiran Stores", "Customers", 21, gst),
				_ledger("Masters Probe Courier Charges", "Courier Costs", 22),
				_ledger(bank, "Bank Accounts", 23),
				_ledger("Profit & Loss A/c", "&#4; Primary", 24),
			],
			items=[
				_item("Masters Probe Widget", cls.uom, 25, hsn="84713010"),
				_item("Masters Probe Gadget", "Zorks", 26),
			],
		)
		cls.first = inbox.read_from_tally("2026-04-01", connector=cls.tally)
		cls.statuses = {
			r.tally_name: (r.status, r.becomes)
			for r in frappe.get_all(
				inbox_masters.DOCTYPE,
				filters={"tally_company": TALLY},
				fields=["tally_name", "status", "becomes"],
			)
		}

	def _master(self, name):
		return frappe.get_doc(inbox_masters.DOCTYPE, {"tally_company": TALLY, "tally_name": name})

	def test_only_what_erpnext_has_not_got_is_listed(self):
		self.assertTrue(self.first["success"], self.first)
		self.assertEqual(
			self.statuses,
			{
				"Masters Probe Kiran Stores": ("Waiting", "Customer"),
				"Masters Probe Courier Charges": ("Waiting", "Account"),
				"Masters Probe Widget": ("Waiting", "Item"),
				"Masters Probe Gadget": ("Waiting", "Item"),
			},
		)

	def test_a_ledger_whose_group_erpnext_lacks_goes_under_the_group_above(self):
		row = self._master("Masters Probe Courier Charges")
		self.assertIn("Courier Costs", row.notes)
		self.assertEqual(frappe.parse_json(row.details)["account"]["parent_account"], self.expense_group)

	def test_an_item_whose_unit_erpnext_lacks_is_stopped(self):
		self.assertIn("Zorks", self._master("Masters Probe Gadget").problems)

	def test_approving_a_customer_makes_one_with_its_gstin(self):
		doctype, name = inbox_masters.approve(self._master("Masters Probe Kiran Stores").name)
		self.assertEqual(doctype, "Customer")
		if frappe.get_meta("Customer").has_field("gstin"):
			self.assertEqual(frappe.db.get_value("Customer", name, "gstin"), GSTIN)

	def test_approving_an_item_makes_it_with_tallys_hsn(self):
		doctype, name = inbox_masters.approve(self._master("Masters Probe Widget").name)
		self.assertEqual((doctype, frappe.db.get_value("Item", name, "stock_uom")), ("Item", self.uom))
		if frappe.get_meta("Item").has_field("gst_hsn_code"):
			self.assertEqual(frappe.db.get_value("Item", name, "gst_hsn_code"), "84713010")

	def test_a_voucher_stopped_for_want_of_a_ledger_goes_through_once_it_is_approved(self):
		voucher = frappe.get_doc(inbox.DOCTYPE, {"tally_company": TALLY, "guid": "g-courier"})
		self.assertIn("Masters Probe Courier Charges", voucher.problems)
		_doctype, account = inbox_masters.approve(self._master("Masters Probe Courier Charges").name)
		self.assertEqual(frappe.db.get_value("Account", account, "parent_account"), self.expense_group)
		voucher.reload()
		self.assertEqual(voucher.problems or "", "")
		draft = inbox.approve(voucher.name)
		accounts = {a.account for a in frappe.get_doc("Journal Entry", draft).accounts}
		self.assertIn(account, accounts)

	def test_a_quiet_tally_reads_no_masters(self):
		cache = getattr(frappe.local, "request_cache", None)
		if cache is not None:
			cache.clear()
		frappe.clear_document_cache("Tally Settings", "Tally Settings")
		again = inbox.read_from_tally(connector=self.tally)
		self.assertFalse(again["masters_changed"])
