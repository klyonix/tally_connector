"""
A Tally company that integrates its accounts with its inventory takes no
voucher line on a ledger under Stock-in-Hand.

It values stock from its items, and refuses such a line outright, which a live
TallyPrime was measured doing. The journals built from ERPNext's ledger for
stock documents post exactly such lines. Pure: no site, no Tally.
"""

from __future__ import annotations

import datetime
import unittest
from decimal import Decimal
from unittest.mock import patch

from tally_erpnext_connector.tally.model import Export, Group, Ledger, LedgerLine, Masters, Voucher
from tally_erpnext_connector.tally.validate import REJECTS, TargetCompany, validate
from tally_erpnext_connector.utils.connection import TallyConnector

D = Decimal


def _export():
	masters = Masters(
		groups=[Group(name="Raw Material Stock", parent="Stock-in-Hand")],
		ledgers=[
			Ledger(name="Stores - DT", parent="Raw Material Stock"),
			Ledger(name="Stock Adjustment - DT", parent="Indirect Expenses"),
		],
	)
	journal = Voucher(
		kind="Journal",
		number="MAT-STE-0001",
		date=datetime.date(2026, 5, 11),
		lines=[
			LedgerLine(ledger="Stores - DT", amount=D("-300.00")),
			LedgerLine(ledger="Stock Adjustment - DT", amount=D("300.00")),
		],
	)
	return Export(company="Demo Traders Pvt Ltd", masters=masters, vouchers=[journal])


def _stock_findings(integrated):
	target = TargetCompany(name="Demo Traders Pvt Ltd", integrated=integrated)
	return [f for f in validate(_export(), target).findings if f.check == "stock in hand"]


class TestStockLedgersOnAnIntegratedCompany(unittest.TestCase):
	def test_a_line_on_a_stock_ledger_is_refused_in_tallys_words(self):
		(finding,) = _stock_findings(True)
		self.assertEqual(finding.severity, REJECTS)
		self.assertEqual(finding.subject, "Stores - DT")
		self.assertIn("Ledger under Stock-in-Hand", finding.tally_says)

	def test_a_company_that_is_not_integrated_takes_it(self):
		self.assertEqual(_stock_findings(False), [])

	def test_unknown_is_never_read_as_integrated(self):
		self.assertEqual(_stock_findings(None), [])


ANSWER = """<ENVELOPE><BODY><DATA><COLLECTION>
<COMPANY NAME="Other Co"><BOOKSFROM>20250401</BOOKSFROM><ISINTEGRATED>No</ISINTEGRATED></COMPANY>
<COMPANY NAME="Demo Traders Pvt Ltd"><BOOKSFROM>20260401</BOOKSFROM><ENDINGAT>20270331</ENDINGAT>
<ISINTEGRATED>Yes</ISINTEGRATED></COMPANY>
</COLLECTION></DATA></BODY></ENVELOPE>"""


class TestReadingWhatTallySays(unittest.TestCase):
	def _facts(self, answer, company="Demo Traders Pvt Ltd"):
		conn = object.__new__(TallyConnector)
		conn.company, conn.probe_timeout = company, 5
		with patch.object(TallyConnector, "_post_xml", return_value=(True, answer)):
			return conn.company_facts()

	def test_the_company_of_our_name_is_read_not_the_first(self):
		facts = self._facts(ANSWER)
		self.assertIs(facts["integrated"], True)
		self.assertEqual(facts["books_from"], datetime.date(2026, 4, 1))
		self.assertEqual(facts["period_to"], datetime.date(2027, 3, 31))

	def test_silence_is_unknown(self):
		facts = self._facts(ANSWER.replace("<ISINTEGRATED>Yes</ISINTEGRATED>", ""))
		self.assertIsNone(facts["integrated"])

	def test_no_answer_is_nothing_known(self):
		conn = object.__new__(TallyConnector)
		conn.company, conn.probe_timeout = "Demo Traders Pvt Ltd", 5
		with patch.object(TallyConnector, "_post_xml", return_value=(False, "")):
			self.assertEqual(conn.company_facts(), {})


if __name__ == "__main__":
	unittest.main()
