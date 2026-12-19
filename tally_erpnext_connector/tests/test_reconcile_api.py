"""
The balance reconciliation endpoint, against the site's own books.

Tally is replaced: its balances are built from the export's own movements, so
a Tally that holds exactly what ERPNext sent reads as matched, and one moved
ledger reads as one difference.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from tally_erpnext_connector.api import export as export_api
from tally_erpnext_connector.tally.extract import extract
from tally_erpnext_connector.tally.reconcile import movements
from tally_erpnext_connector.utils.connection import TallyConnector


class TestReconcilingBalances(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.company = frappe.get_all("Company", pluck="name")[0]
		cls.moved = movements(extract(cls.company, None, None).vouchers)

	def _tally(self, shift=None):
		"""Balances as a Tally holding exactly these movements would give them."""
		balances = {
			name: {"opening": Decimal("0.00"), "closing": value} for name, value in self.moved.items()
		}
		if shift:
			name, by = shift
			balances[name]["closing"] += by
		return balances

	def _run(self, answer):
		with patch.object(TallyConnector, "ledger_balances", return_value=answer):
			return export_api.reconcile_balances(company=self.company)

	def test_a_tally_holding_what_erpnext_sent_matches_every_ledger(self):
		if not self.moved:
			self.skipTest("this site has no vouchers to reconcile")
		result = self._run(self._tally())
		self.assertTrue(result["success"])
		self.assertEqual(result["matched"], len(self.moved))
		self.assertEqual(result["rows"], [])

	def test_a_ledger_that_moved_differently_is_listed(self):
		if not self.moved:
			self.skipTest("this site has no vouchers to reconcile")
		ledger = sorted(self.moved)[0]
		result = self._run(self._tally(shift=(ledger, Decimal("10.00"))))
		self.assertEqual(result["mismatched"], 1)
		self.assertEqual(result["rows"][0]["ledger"], ledger)
		self.assertEqual(result["rows"][0]["difference"], "10.00")

	def test_a_tally_that_does_not_answer_compares_nothing(self):
		result = self._run(None)
		self.assertFalse(result["success"])
		self.assertIn("did not answer", result["error"])

	def test_a_period_reads_the_balance_on_the_day_before_it(self):
		dates = []

		def balances(_self, as_of):
			dates.append(str(as_of))
			return {}

		with patch.object(TallyConnector, "ledger_balances", balances):
			export_api.reconcile_balances(from_date="2026-04-01", to_date="2026-06-30", company=self.company)
		self.assertEqual(dates, ["2026-06-30", "2026-03-31"])


class TestReconcilingStock(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.company = frappe.db.get_value("Stock Ledger Entry", {"is_cancelled": 0}, "company")
		if not cls.company:
			raise cls.skipTest(cls, "nothing has moved stock here")
		cls.held = export_api._stock_on(cls.company, frappe.utils.today())

	def _run(self, answer):
		with patch.object(TallyConnector, "stock_balances", return_value=answer):
			return export_api.reconcile_stock(company=self.company)

	def test_a_tally_holding_what_erpnext_holds_matches(self):
		answer = {name: {"quantity": q, "value": -v} for name, (q, v) in self.held.items()}
		result = self._run(answer)
		self.assertTrue(result["success"])
		self.assertEqual(result["rows"], [])

	def test_an_item_tally_holds_more_of_is_listed(self):
		if not self.held:
			self.skipTest("no item has a stock ledger here")
		name, (quantity, value) = next(iter(self.held.items()))
		answer = {n: {"quantity": q, "value": -v} for n, (q, v) in self.held.items()}
		answer[name] = {"quantity": quantity + 1, "value": -value}
		rows = self._run(answer)["rows"]
		self.assertEqual([r["item"] for r in rows], [name])

	def test_no_answer_compares_nothing(self):
		result = self._run(None)
		self.assertFalse(result["success"])
		self.assertIn("did not answer", result["error"])
