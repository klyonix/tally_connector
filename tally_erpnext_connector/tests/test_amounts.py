"""
Amounts as Tally writes them, read in the company's own currency.

Pure: no site, no Tally. A ledger kept in a foreign currency writes both
figures in one string, and reading the wrong half is a balance out by the
exchange rate that looks like a typing error.
"""

from __future__ import annotations

import unittest
from decimal import Decimal

from tally_erpnext_connector.tally.amounts import base_amount
from tally_erpnext_connector.tally.books import read_groups_and_ledgers
from tally_erpnext_connector.tally.reconcile import parse_amount, parse_balances

D = Decimal


class TestTheCompanysOwnCurrency(unittest.TestCase):
	def test_a_signed_figure(self):
		self.assertEqual(base_amount("-41300.00"), D("-41300.00"))
		self.assertEqual(base_amount("41300"), D("41300"))

	def test_thousands_separators_either_way(self):
		self.assertEqual(base_amount("1,23,456.50"), D("123456.50"))
		self.assertEqual(base_amount("123,456.50"), D("123456.50"))

	def test_a_side_in_words(self):
		self.assertEqual(base_amount("15000.00 Dr"), D("-15000.00"))
		self.assertEqual(base_amount("15000.00 Cr"), D("15000.00"))
		self.assertEqual(base_amount("15000.00 dr."), D("-15000.00"))

	def test_a_currency_symbol_in_front(self):
		self.assertEqual(base_amount("-₹ 705500.00"), D("-705500.00"))
		self.assertEqual(base_amount("-₹705500.00"), D("-705500.00"))
		self.assertEqual(base_amount("-Rs. 705500.00"), D("-705500.00"))

	def test_blank_is_nought(self):
		self.assertEqual(base_amount(""), D("0"))
		self.assertEqual(base_amount(None), D("0"))
		self.assertEqual(base_amount("   "), D("0"))


class TestAForeignCurrency(unittest.TestCase):
	def test_the_figure_after_the_equals_is_read(self):
		self.assertEqual(base_amount("-$8500.00 @ ₹ 83/$ = -₹ 705500.00"), D("-705500.00"))
		self.assertEqual(base_amount("10.00$ = 800.00"), D("800.00"))
		self.assertEqual(base_amount("€ 1,000.00 @ ₹ 90.50/€ = ₹ 90,500.00"), D("90500.00"))

	def test_the_foreign_half_is_never_taken_for_it(self):
		value = base_amount("-$8500.00 @ ₹ 83/$ = -₹ 705500.00")
		self.assertNotEqual(value, D("-8500.00"))


class TestWhatIsNotAnAmount(unittest.TestCase):
	def test_unreadable_is_none_not_nought(self):
		for raw in ("--1234.50", "1 2", "not a number", "12.5.6.7 Dr x", "= "):
			with self.subTest(raw=raw):
				self.assertIsNone(base_amount(raw))


class TestReconcileReadsAForeignLedger(unittest.TestCase):
	def test_one_foreign_ledger_no_longer_makes_the_whole_answer_unknown(self):
		xml = (
			"<ENVELOPE><BODY><DATA><COLLECTION>"
			'<LEDGER NAME="Acme Industries"><OPENINGBALANCE>-100.00</OPENINGBALANCE>'
			"<CLOSINGBALANCE>-2500.00</CLOSINGBALANCE></LEDGER>"
			'<LEDGER NAME="Globex Inc"><OPENINGBALANCE></OPENINGBALANCE>'
			"<CLOSINGBALANCE>-$8500.00 @ ₹ 83/$ = -₹ 705500.00</CLOSINGBALANCE></LEDGER>"
			"</COLLECTION></DATA></BODY></ENVELOPE>"
		)
		balances = parse_balances(xml)
		self.assertIsNotNone(balances)
		self.assertEqual(balances["Globex Inc"]["closing"], D("-705500.00"))
		self.assertEqual(parse_amount("10.00$ = 800.004"), D("800.00"))


class TestAForeignOpeningBalanceOnImport(unittest.TestCase):
	def test_the_opening_is_the_companys_figure_not_nothing(self):
		xml = (
			"<ENVELOPE><BODY><IMPORTDATA><REQUESTDATA><TALLYMESSAGE>"
			'<LEDGER NAME="Globex Inc"><PARENT>Sundry Debtors</PARENT>'
			"<OPENINGBALANCE>-$8500.00 @ ₹ 83/$ = -₹ 705500.00</OPENINGBALANCE></LEDGER>"
			"</TALLYMESSAGE></REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>"
		)
		_groups, ledgers, _removed = read_groups_and_ledgers(xml.encode("utf-8"))
		self.assertEqual(ledgers["Globex Inc"].opening, D("-705500.00"))


if __name__ == "__main__":
	unittest.main()
