"""
A Tally company's books read into a plan, with no site and no Tally.

The fixture is an invented company exported the way Tally exports one: its
primary groups under `&#4; Primary`, two groups renamed from what Tally called
them, a party written twice, dated lists of GST and mailing details, and an
item invoice whose sales ledger is posted only inside its stock line.
"""

from __future__ import annotations

import os
import unittest
from decimal import Decimal

from tally_erpnext_connector.tally.books import iter_vouchers, read_groups_and_ledgers, source_company
from tally_erpnext_connector.tally.plan import BLOCKING, WARNING, build_plan

HERE = os.path.join(os.path.dirname(__file__), "fixtures", "tally_books")
MASTERS = os.path.join(HERE, "masters.xml")
DAY_BOOK = os.path.join(HERE, "day_book.xml")
D = Decimal


def _plan(with_day_book=True):
	groups, ledgers, _removed = read_groups_and_ledgers(MASTERS)
	vouchers = list(iter_vouchers(DAY_BOOK)) if with_day_book else []
	return build_plan(groups, ledgers, vouchers)


def _checks(plan, severity=None):
	return [(f.check, f.subject) for f in plan.findings if severity is None or f.severity == severity]


class TestReadingTheBooks(unittest.TestCase):
	def test_the_company_the_files_came_from(self):
		self.assertEqual(source_company(MASTERS), "Demo Traders Pvt Ltd")
		self.assertEqual(source_company(DAY_BOOK), "Demo Traders Pvt Ltd")

	def test_primary_is_the_top_of_the_tree_not_a_missing_group(self):
		groups, _ledgers, _removed = read_groups_and_ledgers(MASTERS)
		self.assertEqual(groups["Capital Account"].parent, "")
		self.assertNotIn("group parent", [c for c, _s in _checks(_plan())])

	def test_a_renamed_group_keeps_what_it_is(self):
		groups, _ledgers, _removed = read_groups_and_ledgers(MASTERS)
		self.assertEqual(groups["GST Dues"].identity, "Duties & Taxes")
		self.assertEqual(groups["Customers"].identity, "Sundry Debtors")

	def test_the_latest_of_a_dated_list_is_the_one_in_force(self):
		_groups, ledgers, _removed = read_groups_and_ledgers(MASTERS)
		asha = ledgers["Asha Textiles"]
		self.assertEqual(asha.gstin, "33AABCA1234F1ZG")
		self.assertEqual(asha.registration, "Regular")
		self.assertEqual(asha.address, ["12 Mount Road", "Chennai"])
		self.assertEqual(asha.pincode, "600002")

	def test_a_master_written_twice_keeps_what_the_first_copy_said(self):
		_groups, ledgers, _removed = read_groups_and_ledgers(MASTERS)
		self.assertEqual(ledgers["Asha Textiles"].gstin, "33AABCA1234F1ZG")

	def test_cancelled_vouchers_are_not_read(self):
		self.assertEqual([v.number for v in iter_vouchers(DAY_BOOK)], ["S-001", "R-001", "P-001"])

	def test_an_item_invoice_balances_through_its_stock_line(self):
		"""The sales ledger is posted only inside the stock line. Read without
		it, every item invoice is out by its whole value."""
		sale = next(v for v in iter_vouchers(DAY_BOOK) if v.number == "S-001")
		self.assertIn("Sales", [p.ledger for p in sale.postings])
		self.assertTrue(sale.balances(), sale.total())


class TestThePlan(unittest.TestCase):
	def test_nothing_blocks_these_books(self):
		self.assertEqual(_checks(_plan(), BLOCKING), [])

	def test_parties_are_found_under_a_renamed_debtors_group(self):
		plan = _plan()
		self.assertEqual(plan.party_kind.get("Asha Textiles"), "Customer")
		self.assertEqual(plan.party_kind.get("Bharat Mills"), "Customer")
		self.assertEqual(plan.party_kind.get("Chennai Yarns"), "Supplier")
		self.assertEqual(sum(1 for p in plan.parties if p.name == "Asha Textiles"), 1)

	def test_a_renamed_tax_group_is_still_a_tax_group(self):
		plan = _plan()
		account = next(a for a in plan.accounts if a.name == "GST Dues")
		self.assertEqual(account.account_type, "Tax")

	def test_balances_are_carried_to_the_end_of_the_day_book(self):
		closing = _plan().closing()
		self.assertEqual(closing["Asha Textiles"], D("-156800.00"))
		self.assertEqual(closing["HDFC Bank"], D("-293000.00"))
		self.assertEqual(closing["Sales"], D("10000.00"))
		self.assertEqual(closing["Office Rent"], D("-12000.00"))
		self.assertEqual(_plan().trial_balance(), 0)

	def test_without_a_day_book_the_balances_are_the_opening_ones(self):
		self.assertEqual(_plan(with_day_book=False).closing()["Asha Textiles"], D("-150000.00"))


class TestTidyingParties(unittest.TestCase):
	def _party(self, name):
		return next(p for p in _plan().parties if p.name == name)

	def test_a_state_is_named_the_way_the_gst_network_names_it(self):
		self.assertEqual(self._party("Asha Textiles").state, "Tamil Nadu")

	def test_a_phone_loses_the_marks_round_it(self):
		self.assertEqual(self._party("Asha Textiles").phone, "98400 12345")

	def test_a_pan_that_is_not_one_is_left_off_and_said(self):
		self.assertEqual(self._party("Bharat Mills").pan, "")
		self.assertIn(("PAN", "Bharat Mills"), _checks(_plan(), WARNING))
		self.assertEqual(self._party("Asha Textiles").pan, "AABCA1234F")

	def test_the_gstin_says_which_state_a_party_is_in(self):
		self.assertEqual(self._party("Bharat Mills").state, "Karnataka")
		self.assertIn(("GST state", "Bharat Mills"), _checks(_plan(), WARNING))

	def test_a_gstin_that_fails_its_check_digit_is_left_off_and_said(self):
		self.assertEqual(self._party("Chennai Yarns").gstin, "")
		self.assertIn(("GSTIN", "Chennai Yarns"), _checks(_plan(), WARNING))


class TestAnOpeningDifference(unittest.TestCase):
	def test_it_is_carried_with_a_warning_not_refused(self):
		"""Tally allows it and shows it on the balance sheet; it is the
		company's real position."""
		groups, ledgers, _removed = read_groups_and_ledgers(MASTERS)
		ledgers["Petty Cash"].opening = D("-20500.00")
		plan = build_plan(groups, ledgers, [])
		self.assertEqual(plan.trial_balance(), D("-500.00"))
		self.assertIn(("opening difference", "the whole company"), _checks(plan, WARNING))
		self.assertEqual(_checks(plan, BLOCKING), [])


if __name__ == "__main__":
	unittest.main()
