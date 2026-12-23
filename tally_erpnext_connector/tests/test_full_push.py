"""
A full export's push, end to end over real HTTP, against `MockTally`.

Push to Tally on the full export sent each file whole: no batches, and nothing
written to the sync ledger. So a second full push posted every voucher a second
time, which this found the first time it ran against a server that keeps what
it is sent. Everything here between the export and the socket is the real
code; only Tally is replaced.

The books are this site's own, which on CI are the demo books `before_tests`
writes.
"""

from __future__ import annotations

import datetime

import frappe
from frappe.tests import IntegrationTestCase

from tally_erpnext_connector.api import export as export_api
from tally_erpnext_connector.tally.extract import extract
from tally_erpnext_connector.tests.mock_tally import MockTally
from tally_erpnext_connector.utils.connection import MASTER_BATCH, VOUCHER_BATCH

SETTINGS = ("tally_host", "tally_port", "company_name_in_tally", "sync_enabled")


def _financial_year_start(day):
	return datetime.date(day.year if day.month >= 4 else day.year - 1, 4, 1)


class MockTallyCase(IntegrationTestCase):
	"""Points the connector at a fresh `MockTally` for each test."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.company = frappe.get_all("Company", pluck="name")[0]
		cls.vouchers = extract(cls.company, None, None).vouchers
		if not cls.vouchers:
			raise cls.skipTest(cls, "this site has no vouchers to push")

	def setUp(self):
		earliest = min(v.date for v in self.vouchers)
		self.tally = MockTally(books_from=_financial_year_start(earliest)).start()
		self.saved = frappe.db.get_value("Tally Settings", "Tally Settings", SETTINGS, as_dict=True)
		self._forget_records()
		frappe.db.set_single_value(
			"Tally Settings",
			{
				"tally_host": "127.0.0.1",
				"tally_port": self.tally.port,
				"company_name_in_tally": self.tally.company,
				"sync_enabled": 1,
			},
		)
		frappe.db.commit()
		frappe.clear_document_cache("Tally Settings", "Tally Settings")
		self._forget_snapshots()

	def tearDown(self):
		self.tally.stop()
		frappe.db.set_single_value("Tally Settings", dict(self.saved))
		self._forget_records()
		frappe.db.commit()
		frappe.clear_document_cache("Tally Settings", "Tally Settings")

	def _forget_records(self):
		"""The sync ledger refuses to delete its rows, rightly; a test cleans up its own."""
		frappe.db.delete("Tally Sync Record", {"tally_company": self.tally.company})

	def _forget_snapshots(self):
		"""What Tally holds is asked afresh, as it is on every new request."""
		cache = getattr(frappe.local, "request_cache", None)
		if cache is not None:
			cache.clear()

	def _push(self):
		self._forget_snapshots()
		result = export_api.export_all(company=self.company, push_to_tally_flag=True, background=False)
		if result.get("log"):
			self.addCleanup(self._drop_log, result["log"])
		return result

	def _drop_log(self, log):
		frappe.delete_doc("Tally Export Log", log, force=True, ignore_permissions=True)
		frappe.db.commit()


class TestAFullPush(MockTallyCase):
	def test_every_voucher_lands_once(self):
		result = self._push()
		self.assertTrue(result.get("success"), result.get("error") or result.get("blocking"))
		self.assertEqual(sorted(self.tally.numbers()), sorted(v.number for v in self.vouchers))

	def test_a_second_full_push_posts_nothing_twice(self):
		self._push()
		first = len(self.tally.vouchers)
		second = self._push()
		self.assertEqual(len(self.tally.vouchers), first, "a second full push duplicated vouchers")
		self.assertEqual(second["counts"]["vouchers_already_sent"], first)

	def test_what_was_sent_is_on_the_sync_ledger(self):
		self._push()
		recorded = frappe.get_all(
			"Tally Sync Record",
			filters={"tally_company": self.tally.company, "outcome": ["in", ("Created", "Altered")]},
			pluck="source_name",
		)
		self.assertEqual(len(recorded), len(self.vouchers))

	def test_it_goes_in_batches(self):
		"""One request per batch, and no batch over the limit, for masters and vouchers both."""
		result = self._push()
		masters, vouchers = result["tally_masters"], result["tally_vouchers"]
		self.assertEqual(self.tally.imports, len(masters["batches"]) + len(vouchers["batches"]))
		self.assertTrue(all(b["masters"] <= MASTER_BATCH for b in masters["batches"]))
		self.assertTrue(all(b["vouchers"] <= VOUCHER_BATCH for b in vouchers["batches"]))
		kinds = {b["kind"] for b in masters["batches"]}
		self.assertGreater(len(kinds), 1, "masters go a kind at a time, never as one file")

	def test_refused_masters_stop_the_vouchers_and_are_named(self):
		# A company without one of Tally's own groups refuses every ledger under it.
		del self.tally.masters["GROUP"]["sundrydebtors"]
		result = self._push()
		if not result.get("tally_masters", {}).get("refused"):
			self.skipTest("these books have no ledger under Sundry Debtors")
		self.assertFalse(result["success"])
		self.assertIn("masters", result["error"])
		self.assertEqual(self.tally.vouchers, [], "no voucher goes into a company missing its masters")
