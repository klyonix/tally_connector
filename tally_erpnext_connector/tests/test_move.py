"""
Moving a company's books from Tally into an empty ERPNext company, end to end.

A company is made for the purpose and the invented books in
`fixtures/tally_books` are moved into it: the chart, the parties, the balances
as on the last day of the day book, and the check that every ledger in ERPNext
now holds what Tally said. Nothing here is committed. The move commits as it
goes, so commits are held for the class and everything is rolled back after it.
"""

from __future__ import annotations

import os
from decimal import Decimal
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from tally_erpnext_connector.api import move

HERE = os.path.join(os.path.dirname(__file__), "fixtures", "tally_books")
COMPANY, ABBR = "Move Probe Pvt Ltd", "MVPRB"
AS_ON = "2026-04-30"


def _upload(name):
	with open(os.path.join(HERE, name), "rb") as fh:
		return (
			frappe.get_doc({"doctype": "File", "file_name": name, "content": fh.read(), "is_private": 1})
			.insert(ignore_permissions=True)
			.file_url
		)


class TestMovingACompany(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.held = patch.object(frappe.db, "commit", lambda *a, **k: None)
		cls.held.start()
		cls.addClassCleanup(cls.held.stop)

		frappe.db.set_single_value("Tally Settings", "sync_enabled", 1)
		if not frappe.db.exists("Fiscal Year", {"year_start_date": "2026-04-01"}):
			frappe.get_doc(
				{
					"doctype": "Fiscal Year",
					"year": "2026-2027 Move Probe",
					"year_start_date": "2026-04-01",
					"year_end_date": "2027-03-31",
				}
			).insert(ignore_permissions=True)
		if not frappe.db.exists("Company", COMPANY):
			frappe.get_doc(
				{
					"doctype": "Company",
					"company_name": COMPANY,
					"abbr": ABBR,
					"country": "India",
					"default_currency": "INR",
					"chart_of_accounts": "Standard",
				}
			).insert(ignore_permissions=True)
		cls.masters, cls.day_book = _upload("masters.xml"), _upload("day_book.xml")

		cls.preview = move.preview(cls.masters, COMPANY, AS_ON, cls.day_book)
		queued = {}
		with patch.object(frappe, "enqueue", side_effect=lambda method, **kw: queued.update(kw)):
			cls.started = move.start(cls.masters, COMPANY, AS_ON, cls.day_book)
		cls.result = move.run(**{k: v for k, v in queued.items() if k not in ("queue", "timeout")})
		cls.log = frappe.get_doc("Tally Import Log", cls.started["log"])

	def test_the_preview_said_it_could_be_moved(self):
		self.assertTrue(self.preview["can_import"], self.preview["findings"])
		self.assertEqual(self.preview["source"]["masters"], "Demo Traders Pvt Ltd")
		self.assertEqual(self.preview["counts"]["customers"], 2)
		self.assertEqual(self.preview["counts"]["suppliers"], 1)
		self.assertEqual(self.preview["counts"]["vouchers"], 3)
		self.assertEqual(self.preview["period"]["to"], "2026-04-20")

	def test_every_ledger_holds_what_tally_said(self):
		self.assertTrue(self.result["success"], self.result.get("error") or self.result.get("differences"))
		self.assertEqual(self.result["differences"], [])
		self.assertEqual(self.log.status, "Success", self.log.error_log)

	def test_a_renamed_tax_group_arrives_as_a_tax_group(self):
		self.assertEqual(frappe.db.get_value("Account", f"GST Dues - {ABBR}", "account_type"), "Tax")
		self.assertEqual(
			frappe.db.get_value("Account", f"Output GST - {ABBR}", "parent_account"), f"GST Dues - {ABBR}"
		)

	def test_parties_arrive_as_customers_and_suppliers(self):
		self.assertTrue(frappe.db.exists("Customer", "Asha Textiles"))
		self.assertTrue(frappe.db.exists("Customer", "Bharat Mills"))
		self.assertTrue(frappe.db.exists("Supplier", "Chennai Yarns"))
		group = frappe.db.get_value("Customer", "Asha Textiles", "customer_group")
		self.assertFalse(frappe.db.get_value("Customer Group", group, "is_group"))

	def test_a_party_with_a_gstin_that_fails_is_unregistered(self):
		if not frappe.get_meta("Supplier").has_field("gst_category"):
			self.skipTest("no GST category on this site")
		self.assertEqual(frappe.db.get_value("Supplier", "Chennai Yarns", "gst_category"), "Unregistered")
		self.assertEqual(
			frappe.db.get_value("Customer", "Asha Textiles", "gst_category"), "Registered Regular"
		)

	def test_a_customer_owes_its_balance_as_on_the_date(self):
		from frappe.query_builder.functions import Sum

		gl = frappe.qb.DocType("GL Entry")
		owed = (
			frappe.qb.from_(gl)
			.select(Sum(gl.debit) - Sum(gl.credit))
			.where((gl.company == COMPANY) & (gl.party == "Asha Textiles") & (gl.is_cancelled == 0))
		).run()[0][0]
		self.assertEqual(Decimal(str(owed)), Decimal("156800"))

	def test_the_result_lists_what_was_made(self):
		made = {doctype for doctype, _name in frappe.parse_json(self.log.summary)["created"]}
		self.assertTrue({"Account", "Customer", "Supplier", "Journal Entry"} <= made)
		self.assertEqual(Decimal(self.result["left_in_temporary_opening"]), 0)

	def test_a_second_move_into_the_same_company_is_refused(self):
		with self.assertRaises(frappe.ValidationError) as raised:
			move.start(self.masters, COMPANY, AS_ON, self.day_book)
		self.assertIn("already has entries", str(raised.exception))

	def test_a_date_before_the_day_book_ends_blocks_the_move(self):
		preview = move.preview(self.masters, COMPANY, "2026-04-15", self.day_book)
		checks = {row["check"] for row in preview["findings"] if row["severity"] == "blocking"}
		self.assertIn("date", checks)
