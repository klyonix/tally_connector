"""
Two pushes into one Tally company never run at once.

Each push reads the sync ledger before it sends. Two at once both read it
before either has written to it, both decide the same vouchers are new, and
Tally has no upsert to catch the second copy. The hourly sync and a person
pressing Push to Tally are enough to make that happen.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from tally_erpnext_connector.tally import model
from tally_erpnext_connector.utils import connection
from tally_erpnext_connector.utils.sync_ledger import CREATED, note_attempt, note_outcome

TALLY = "Lock Test Co"
ANSWER = {"success": True, "reached": True, "created": 1, "altered": 0, "unknown": False, "errors": []}


def _voucher(number):
	v = model.Voucher(
		kind="Sales", date=datetime.date(2026, 4, 8), number=number, party="Acme", remote_id=number
	)
	v.lines.append(model.LedgerLine(ledger="Acme", amount=Decimal("-1"), is_party=True))
	v.lines.append(model.LedgerLine(ledger="Sales", amount=Decimal("1")))
	return v


class TestOnePushAtATime(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.company = frappe.db.get_value("Company", {}, "name")

	def tearDown(self):
		frappe.db.delete("Tally Sync Record", {"tally_company": TALLY})
		frappe.db.commit()  # nosemgrep: frappe-manual-commit - a push commits its rows, so the test clears them for good

	def test_a_second_push_does_not_start_while_the_first_runs(self):
		with (
			patch.object(connection, "PUSH_LOCK_WAIT", 0.1),
			patch.object(connection, "push_to_tally", return_value=ANSWER) as sent,
			connection.one_push_at_a_time(TALLY) as first,
		):
			self.assertTrue(first)
			second = connection.push_vouchers(TALLY, [_voucher("LOCK-1")], erpnext_company=self.company)
			masters = connection.push_masters(TALLY, {"ledgers": []})
		self.assertFalse(sent.called, "the second push sent while the first held the company")
		for out in (second, masters):
			self.assertFalse(out["success"])
			self.assertTrue(out["held_elsewhere"])
			self.assertIn("Another push", out["errors"][0])

	def test_another_company_in_tally_is_not_held(self):
		with (
			patch.object(connection, "PUSH_LOCK_WAIT", 0.1),
			patch.object(connection, "push_to_tally", return_value=ANSWER) as sent,
			connection.one_push_at_a_time("Some Other Co"),
		):
			out = connection.push_vouchers(TALLY, [_voucher("LOCK-2")], erpnext_company=self.company)
		self.assertTrue(sent.called)
		self.assertTrue(out["success"])

	def test_the_lock_is_let_go_after_a_push(self):
		with patch.object(connection, "push_to_tally", return_value=ANSWER):
			connection.push_vouchers(TALLY, [_voucher("LOCK-3")], erpnext_company=self.company)
		with patch.object(connection, "PUSH_LOCK_WAIT", 0.1), connection.one_push_at_a_time(TALLY) as ours:
			self.assertTrue(ours)

	def test_the_lock_is_let_go_after_a_push_that_raised(self):
		with (
			patch.object(connection, "push_to_tally", side_effect=RuntimeError("boom")),
			self.assertRaises(RuntimeError),
		):
			connection.push_vouchers(TALLY, [_voucher("LOCK-4")], erpnext_company=self.company)
		with patch.object(connection, "PUSH_LOCK_WAIT", 0.1), connection.one_push_at_a_time(TALLY) as ours:
			self.assertTrue(ours)

	def test_what_was_recorded_since_the_file_was_built_is_not_sent(self):
		"""The caller read the ledger when it built the file; another push
		finished in between and recorded one of these as sent."""
		gone, fresh = _voucher("LOCK-5"), _voucher("LOCK-6")
		row = note_attempt("Sales Invoice", "LOCK-5", self.company, TALLY)
		note_outcome(row, CREATED)
		with patch.object(connection, "push_to_tally", return_value=ANSWER) as sent:
			out = connection.push_vouchers(TALLY, [gone, fresh], erpnext_company=self.company)
		self.assertEqual(out["sent"], 1)
		xml = sent.call_args.args[0]
		self.assertIn("LOCK-6", xml)
		self.assertNotIn("LOCK-5", xml)
