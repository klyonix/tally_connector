"""
After a full push, what Tally holds is checked against what was sent, and a
Tally that misbehaves on the way is handled without posting anything twice.

End to end over real HTTP against `MockTally`, through Push to Tally on the
full export, so the transport's retries, the read-back after a lost reply and
the reconciliation reads are the real code.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from tally_erpnext_connector.api import export as export_api
from tally_erpnext_connector.tests.test_full_push import MockTallyCase
from tally_erpnext_connector.utils import connection
from tally_erpnext_connector.utils.connection import TallyConnector


class TestAfterAPush(MockTallyCase):
	def test_nothing_is_missing_and_every_ledger_reconciles(self):
		self.assertTrue(self._push().get("success"))

		verified = export_api.verify_in_tally(company=self.company)
		self.assertTrue(verified["success"])
		self.assertEqual(verified["missing"], 0, verified["rows"][:5])

		reconciled = export_api.reconcile_balances(company=self.company)
		self.assertTrue(reconciled["success"], reconciled.get("error"))
		self.assertEqual(reconciled["mismatched"] + reconciled["missing_in_tally"], 0, reconciled["rows"][:5])
		self.assertGreater(reconciled["matched"], 0)

	def test_a_voucher_edited_in_tally_shows_as_a_difference(self):
		self._push()
		voucher = self.tally.vouchers[0]
		(first, amount), (second, other) = voucher["lines"][0], voucher["lines"][1]
		# Somebody moves ten rupees between two lines of the voucher, in Tally.
		voucher["lines"][0] = (first, amount + Decimal("10"))
		voucher["lines"][1] = (second, other - Decimal("10"))
		reconciled = export_api.reconcile_balances(company=self.company)
		differ = {row["ledger"]: row["difference"] for row in reconciled["rows"]}
		self.assertEqual(differ.get(first), "10.00")
		self.assertEqual(differ.get(second), "-10.00")

	def test_a_voucher_missing_from_tally_is_named(self):
		self._push()
		gone = self.tally.vouchers.pop()
		verified = export_api.verify_in_tally(company=self.company)
		self.assertEqual([row["voucher_number"] for row in verified["rows"]], [gone["number"]])


class TestWhenTallyMisbehaves(MockTallyCase):
	def _quickly(self):
		"""A push timeout short enough for a test, and no pauses between tries."""
		original = TallyConnector.__init__

		def init(conn):
			original(conn)
			conn.timeout = 0.5

		return (
			patch.object(TallyConnector, "__init__", init),
			patch.object(connection, "SEND_PAUSES", (0, 0)),
			patch.object(connection, "PROBE_PAUSE", 0),
		)

	def test_a_lost_reply_is_read_back_and_nothing_is_sent_twice(self):
		original = self.tally._import

		def lose_the_first_voucher_reply(root):
			reply = original(root)
			report = root.findtext("BODY/IMPORTDATA/REQUESTDESC/REPORTNAME") or ""
			if report == "Vouchers" and not getattr(self, "lost", False):
				self.lost = True
				self.tally.lose_reply = 1
			return reply

		self.tally._import = lose_the_first_voucher_reply
		a, b, c = self._quickly()
		with a, b, c:
			result = self._push()
		self.assertTrue(result.get("success"), result.get("error"))
		self.assertGreater(result["tally_vouchers"]["read_back"], 0)
		self.assertEqual(sorted(self.tally.numbers()), sorted(v.number for v in self.vouchers))

	def test_a_busy_tally_is_tried_again(self):
		self.tally.busy = 2
		a, b, c = self._quickly()
		with a, b, c:
			result = self._push()
		self.assertTrue(result.get("success"), result.get("error"))
		self.assertEqual(len(self.tally.vouchers), len(self.vouchers))
