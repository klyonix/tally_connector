"""Every ERPNext document that posts to the ledger reaches Tally.

A full year went to Tally, and every ledger in Tally matched what had been
sent, to the paisa. The year's profit was still wrong: Expense Claims, Stock
Entries and Purchase Receipts post to the ledger and no reader read them. Comparing Tally
with what was sent cannot see what was never sent, so the comparison has to
start from ERPNext's own ledger.

The fix was a list of those three, and the list was the same mistake again:
Delivery Notes and Stock Reconciliations post under perpetual inventory, and
neither was on it. Everything that posts is now sent unless it has a reader
of its own or is deliberately left out.
"""

import datetime
from decimal import Decimal

import frappe
from frappe.tests import IntegrationTestCase

from tally_erpnext_connector.tally.extract import NOT_FROM_THE_LEDGER, NOT_SENT, OWN_READERS, _gl_documents
from tally_erpnext_connector.utils.ledgers import ledger_name
from tally_erpnext_connector.utils.sync_ledger import _doctype_for


class TestEveryPostingDocumentIsRead(IntegrationTestCase):
	def test_every_document_type_that_posts_is_read(self):
		"""A new kind of posting document - payroll, assets, an exchange
		revaluation - fails here the day it first posts, instead of being found
		as a wrong profit in somebody's Tally."""
		posting = set(
			frappe.get_all("GL Entry", filters={"is_cancelled": 0}, pluck="voucher_type", distinct=True)
		)
		from_ledger = {v.source_doctype for v in _gl_documents_everywhere()}
		read = set(OWN_READERS) | from_ledger | set(NOT_SENT)
		self.assertEqual(
			sorted(posting - read), [], "These post to ERPNext's ledger and nothing sends them to Tally."
		)

	def test_a_document_type_no_list_names_is_sent(self):
		"""A Delivery Note posts stock and cost of goods sold, and was on no list."""
		company = frappe.db.get_value("Company", {}, "name")
		stock = frappe.db.get_value(
			"Account", {"company": company, "account_type": "Stock", "is_group": 0}, "name"
		)
		cost = frappe.db.get_value(
			"Account", {"company": company, "account_type": "Cost of Goods Sold", "is_group": 0}, "name"
		)
		if not (stock and cost):
			self.skipTest("this company has no stock and cost of goods sold accounts")
		for account, debit, credit in ((cost, 250, 0), (stock, 0, 250)):
			frappe.get_doc(
				{
					"doctype": "GL Entry",
					"company": company,
					"posting_date": "2026-04-10",
					"account": account,
					"debit": debit,
					"credit": credit,
					"debit_in_account_currency": debit,
					"credit_in_account_currency": credit,
					"voucher_type": "Delivery Note",
					"voucher_no": "DN-COMPLETENESS-PROBE",
					"is_cancelled": 0,
					"docstatus": 1,
				}
			).db_insert()
		vouchers = _gl_documents(company, "2026-04-10", "2026-04-10", only="DN-COMPLETENESS-PROBE")
		self.assertEqual(
			[(v.source_doctype, v.number) for v in vouchers], [("Delivery Note", "DN-COMPLETENESS-PROBE")]
		)
		self.assertEqual(vouchers[0].imbalance(), 0)


def _gl_documents_everywhere():
	for company in frappe.get_all("Company", pluck="name"):
		yield from _gl_documents(company, None, None)


class TestOtherDocumentsCarryTheirOwnLedger(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		row = frappe.db.sql(
			"""
            SELECT company FROM `tabGL Entry`
             WHERE is_cancelled = 0 AND voucher_type NOT IN %s
             LIMIT 1""",
			(NOT_FROM_THE_LEDGER,),
		)
		if not row:
			self.skipTest("no expense claim, stock entry or purchase receipt here")
		self.company = row[0][0]
		self.vouchers = _gl_documents(self.company, None, None)

	def test_one_voucher_per_document(self):
		documents = frappe.db.sql(
			"""
            SELECT COUNT(DISTINCT voucher_no) FROM `tabGL Entry`
             WHERE is_cancelled = 0 AND company = %s AND voucher_type NOT IN %s""",
			(self.company, NOT_FROM_THE_LEDGER),
		)[0][0]
		self.assertEqual(len(self.vouchers), documents)

	def test_each_balances(self):
		self.assertEqual([v.number for v in self.vouchers if v.imbalance() != 0], [])

	def test_the_profit_effect_is_erpnexts(self):
		"""Against the GL's own income and expense, not against the reader's
		own arithmetic, so a ledger mapped to the wrong account shows."""
		expected = frappe.db.sql(
			"""
            SELECT COALESCE(SUM(g.credit - g.debit), 0)
              FROM `tabGL Entry` g JOIN `tabAccount` a ON a.name = g.account
             WHERE g.is_cancelled = 0 AND g.company = %s
               AND g.voucher_type NOT IN %s
               AND a.root_type IN ('Income', 'Expense')""",
			(self.company, NOT_FROM_THE_LEDGER),
		)[0][0]
		roots = {
			ledger_name(a.name, self.company): a.root_type
			for a in frappe.get_all(
				"Account", filters={"company": self.company}, fields=["name", "root_type"]
			)
		}
		got = sum(
			(
				Decimal(str(l.amount))
				for v in self.vouchers
				for l in v.lines
				if roots.get(l.ledger) in ("Income", "Expense")
			),
			Decimal("0"),
		)
		self.assertEqual(got, Decimal(str(expected)).quantize(Decimal("0.01")))

	def test_each_names_its_document(self):
		"""The voucher number is Tally's own where numbering is automatic, so
		the narration is what ties a journal back to its document."""
		for v in self.vouchers[:50]:
			with self.subTest(number=v.number):
				self.assertTrue(v.narration.startswith(f"{v.source_doctype} {v.number}"))


class TestTheSyncLedgerRecordsTheRealDocument(IntegrationTestCase):
	def test_a_journal_from_an_expense_claim_is_recorded_as_one(self):
		from tally_erpnext_connector.tally import model

		v = model.Voucher(
			kind="Journal",
			number="HR-EXP-2025-00001",
			date=datetime.date(2025, 4, 1),
			source_doctype="Expense Claim",
		)
		self.assertEqual(_doctype_for(v), "Expense Claim")

	def test_a_journal_entry_is_still_a_journal_entry(self):
		from tally_erpnext_connector.tally import model

		v = model.Voucher(kind="Journal", number="ACC-JV-1", date=datetime.date(2025, 4, 1))
		self.assertEqual(_doctype_for(v), "Journal Entry")


class TestABankLineAlreadyBookedIsNotSentAgain(IntegrationTestCase):
	"""A reconciled statement line is in the books through its payment or
	journal. Sending it as well moved the bank twice in Tally."""

	def test_only_the_unallocated_part_is_sent(self):
		from tally_erpnext_connector.tally.extract import _bank_transactions

		rows = frappe.get_all(
			"Bank Transaction",
			filters={"docstatus": 1},
			fields=["company", "unallocated_amount"],
			limit_page_length=0,
		)
		if not rows:
			self.skipTest("no bank transactions here")
		for company in {r.company for r in rows}:
			expected = sum(
				flt_(r.unallocated_amount)
				for r in rows
				if r.company == company and flt_(r.unallocated_amount) > 0
			)
			sent = sum(
				abs(Decimal(str(l.amount)))
				for v in _bank_transactions(company, None, None)
				for l in v.lines
				if l.amount > 0
			)
			with self.subTest(company=company):
				self.assertEqual(sent, Decimal(str(expected)).quantize(Decimal("0.01")))


def flt_(value):
	return Decimal(str(value or 0)).quantize(Decimal("0.01"))
