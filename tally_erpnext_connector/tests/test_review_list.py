"""
Vouchers keyed in Tally, brought back to ERPNext through a person.

Tally is stood in for by an object that answers the two questions the review
list asks: what its change counter stands at, and which vouchers changed
past a given count, in the shape a collection read returns them. Everything
between that answer and the draft Journal Entry is the real code, and nothing
here is committed.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch
from xml.sax.saxutils import escape

import frappe
from frappe.tests import IntegrationTestCase

from tally_erpnext_connector.tally.extract.naming import _party_names
from tally_erpnext_connector.utils import inbox
from tally_erpnext_connector.utils.connection import TallyConnector
from tally_erpnext_connector.utils.ledgers import ledger_name

TALLY = "Review Probe Co"
CUSTOMER = "Review Probe Customer"


def _entry(ledger, amount, bill=None):
	bills = ""
	if bill:
		name, kind = bill
		bills = (
			f"<BILLALLOCATIONS.LIST><NAME>{escape(name)}</NAME><BILLTYPE>{kind}</BILLTYPE>"
			f"<AMOUNT>{amount}</AMOUNT></BILLALLOCATIONS.LIST>"
		)
	positive = "Yes" if Decimal(amount) < 0 else "No"
	return (
		f"<ALLLEDGERENTRIES.LIST><LEDGERNAME>{escape(ledger)}</LEDGERNAME>"
		f"<ISDEEMEDPOSITIVE>{positive}</ISDEEMEDPOSITIVE><AMOUNT>{amount}</AMOUNT>{bills}"
		"</ALLLEDGERENTRIES.LIST>"
	)


def _voucher(kind, number, guid, alter, entries, cancelled=False, invoice=False, date="20260410"):
	return (
		f'<VOUCHER VCHTYPE="{kind}"><DATE>{date}</DATE><VOUCHERTYPENAME>{kind}</VOUCHERTYPENAME>'
		f"<VOUCHERNUMBER>{number}</VOUCHERNUMBER><GUID>{guid}</GUID><MASTERID>{alter + 1000}</MASTERID>"
		f"<ALTERID>{alter}</ALTERID><NARRATION>Keyed in Tally</NARRATION>"
		f"<ISCANCELLED>{'Yes' if cancelled else 'No'}</ISCANCELLED>"
		f"<ISINVOICE>{'Yes' if invoice else 'No'}</ISINVOICE>{''.join(entries)}</VOUCHER>"
	)


def bank_account(company):
	"""A bank ledger of the company, made for the test where a fresh company has none."""
	found = frappe.db.get_value(
		"Account", {"company": company, "account_type": "Bank", "is_group": 0}, "name"
	)
	if found:
		return found
	parent = frappe.db.get_value(
		"Account", {"company": company, "account_type": "Bank", "is_group": 1}, "name"
	) or frappe.db.get_value("Account", {"company": company, "root_type": "Asset", "is_group": 1}, "name")
	return (
		frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": "Review Probe Bank",
				"parent_account": parent,
				"company": company,
				"account_type": "Bank",
			}
		)
		.insert(ignore_permissions=True)
		.name
	)


class FakeTally:
	"""Answers as Tally does: a counter, and the vouchers past a count."""

	def __init__(self, vouchers, groups="", ledgers=(), items=()):
		self.vouchers = dict(vouchers)  # guid -> (alter, xml)
		self.groups = groups
		self.ledgers = list(ledgers)  # (alter, xml)
		self.items = list(items)  # (alter, xml)

	def master_mark(self):
		return max((alter for alter, _xml in [*self.ledgers, *self.items]), default=0)

	def masters_changed(self, type_name, since=None):
		if type_name == "Group":
			body = self.groups
		else:
			chosen = self.ledgers if type_name == "Ledger" else self.items
			body = "".join(xml for alter, xml in chosen if since is None or alter > since)
		return f"<ENVELOPE><BODY><DATA><COLLECTION>{body}</COLLECTION></DATA></BODY></ENVELOPE>".encode()

	def voucher_mark(self):
		return max((alter for alter, _xml in self.vouchers.values()), default=0)

	def vouchers_changed(self, since, from_date, to_date):
		self.asked = (since, from_date, to_date)
		body = "".join(xml for alter, xml in self.vouchers.values() if alter > since)
		return f"<ENVELOPE><BODY><DATA><COLLECTION>{body}</COLLECTION></DATA></BODY></ENVELOPE>".encode()


class TestTheReviewList(IntegrationTestCase):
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
			},
		)
		frappe.clear_document_cache("Tally Settings", "Tally Settings")
		if not frappe.db.exists("Customer", CUSTOMER):
			frappe.get_doc(
				{
					"doctype": "Customer",
					"customer_name": CUSTOMER,
					"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
					"territory": frappe.db.get_value("Territory", {"is_group": 0}, "name")
					or "All Territories",
				}
			).insert(ignore_permissions=True)
		cls._forget()
		cls.bank = bank_account(cls.company)
		cls.expense = frappe.db.get_value(
			"Account",
			{"company": cls.company, "root_type": "Expense", "is_group": 0, "account_type": ""},
			"name",
		)
		bank, expense = ledger_name(cls.bank, cls.company), ledger_name(cls.expense, cls.company)
		customer = frappe.db.get_value("Customer", {"customer_name": CUSTOMER}, "name")
		customer_ledger = _party_names()[("Customer", customer)]
		# A document this connector sent, on the sync ledger by its number.
		from tally_erpnext_connector.utils.sync_ledger import CREATED, note_attempt, note_outcome

		note_outcome(
			note_attempt(
				"Sales Invoice", "ACC-SINV-REVIEW-1", cls.company, TALLY, voucher_number="ACC-SINV-REVIEW-1"
			),
			CREATED,
		)
		cls.tally = FakeTally(
			{
				"g-receipt": (
					11,
					_voucher(
						"Receipt",
						"R-T1",
						"g-receipt",
						11,
						[
							_entry(customer_ledger, "5000.00", ("Advance 1", "On Account")),
							_entry(bank, "-5000.00"),
						],
					),
				),
				"g-unknown": (
					12,
					_voucher(
						"Payment",
						"P-T2",
						"g-unknown",
						12,
						[
							_entry("Ledger Nobody Has", "-700.00"),
							_entry(bank, "700.00"),
						],
					),
				),
				"g-ours": (
					13,
					_voucher(
						"Journal",
						"ACC-SINV-REVIEW-1",
						"g-ours",
						13,
						[
							_entry(expense, "-10.00"),
							_entry(bank, "10.00"),
						],
					),
				),
				"g-sale": (
					14,
					_voucher(
						"Sales",
						"S-T4",
						"g-sale",
						14,
						[
							_entry(customer_ledger, "-118.00"),
							_entry(expense, "118.00"),
						],
						invoice=True,
					),
				),
				"g-cancelled": (
					15,
					_voucher(
						"Journal",
						"J-T5",
						"g-cancelled",
						15,
						[
							_entry(expense, "-50.00"),
							_entry(bank, "50.00"),
						],
						cancelled=True,
					),
				),
				"g-edit": (
					16,
					_voucher(
						"Receipt",
						"R-T6",
						"g-edit",
						16,
						[
							_entry(customer_ledger, "900.00"),
							_entry(bank, "-900.00"),
						],
					),
				),
			}
		)
		cls.first = inbox.read_from_tally("2026-04-01", connector=cls.tally)
		cls.statuses = {
			r.guid: r.status
			for r in frappe.get_all(
				inbox.DOCTYPE, filters={"tally_company": TALLY}, fields=["guid", "status"]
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

	def test_the_first_read_sorts_what_it_found(self):
		self.assertTrue(self.first["success"], self.first)
		self.assertEqual(self.first["read"], 6)
		statuses = self.statuses
		self.assertEqual(statuses["g-receipt"], inbox.WAITING)
		self.assertEqual(statuses["g-ours"], inbox.FROM_ERPNEXT)
		self.assertEqual(statuses["g-sale"], inbox.NOT_SUPPORTED)
		self.assertEqual(statuses["g-cancelled"], inbox.CANCELLED)

	def test_a_ledger_erpnext_does_not_have_is_named_and_stops_approval(self):
		row = self._row("g-unknown")
		self.assertIn("Ledger Nobody Has", row.problems)
		with self.assertRaises(frappe.ValidationError):
			inbox.approve(row.name)

	def test_approving_makes_a_draft_that_is_never_sent_to_tally(self):
		row = self._row("g-receipt")
		name = inbox.approve(row.name)
		entry = frappe.get_doc("Journal Entry", name)
		self.assertEqual(entry.docstatus, 0)
		self.assertEqual(entry.voucher_type, "Bank Entry")
		lines = {
			(a.account, a.party or ""): (a.debit_in_account_currency, a.credit_in_account_currency)
			for a in entry.accounts
		}
		self.assertEqual(lines[(self.bank, "")], (5000, 0))
		self.assertIn("From Tally: Receipt R-T1", entry.user_remark)
		self.assertEqual(self._row("g-receipt").status, inbox.APPROVED)

		from tally_erpnext_connector.utils.sync_ledger import EXISTING, unsent

		record = frappe.get_doc("Tally Sync Record", {"source_name": name, "tally_company": TALLY})
		self.assertEqual(record.outcome, EXISTING)

		class Sent:
			remote_id, number, source_doctype = name, name, "Journal Entry"

		todo, _skipped = unsent([Sent()], self.company, TALLY, source_doctype="Journal Entry")
		self.assertEqual(todo, [], "an approved voucher would be sent back to Tally")

		with self.assertRaises(frappe.ValidationError):
			inbox.approve(row.name)

		# The person who approved it submits it, and ERPNext takes it as it is.
		entry.submit()
		self.assertEqual(entry.docstatus, 1)

	def test_a_quiet_tally_is_not_read_again(self):
		self._forget()
		again = inbox.read_from_tally(connector=self.tally)
		self.assertFalse(again["changed"])

	def test_an_edit_in_tally_after_approval_is_flagged(self):
		inbox.approve(self._row("g-edit").name)
		_alter, xml = self.tally.vouchers["g-edit"]
		self.tally.vouchers["g-edit"] = (40, xml.replace("<ALTERID>16</ALTERID>", "<ALTERID>40</ALTERID>"))
		self._forget()
		result = inbox.read_from_tally(connector=self.tally)
		self.assertEqual(self.tally.asked[0], 16, "only what changed past the last count is asked for")
		self.assertEqual(result["changed"], 1)
		self.assertEqual(self._row("g-edit").status, inbox.CHANGED)

	def test_rejecting_needs_a_reason_and_keeps_it(self):
		row = self._row("g-unknown")
		with self.assertRaises(frappe.ValidationError):
			inbox.reject(row.name, "  ")
		inbox.reject(row.name, "Keyed twice; the other one is in ERPNext.")
		row.reload()
		self.assertEqual((row.status, row.decided_by), (inbox.REJECTED, frappe.session.user))
