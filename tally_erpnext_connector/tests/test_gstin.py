"""
A GSTIN Tally would take as given is caught before the file is written.

The check digit was held against india_compliance's own validator over 2,000
generated numbers before this was written; these cases pin the rules it
enforces.

Pure: no site.
"""

from __future__ import annotations

import copy
import unittest

from tally_erpnext_connector.tally import golden
from tally_erpnext_connector.tally.gstin import check_digit, problems, state_code
from tally_erpnext_connector.tally.model import Address
from tally_erpnext_connector.tally.validate import WRONG, validate

VALID = "33AABCU9603R1ZU"  # Tamil Nadu


class TestTheRules(unittest.TestCase):
	def test_a_valid_gstin_has_no_problems(self):
		self.assertEqual(problems(VALID, "Tamil Nadu"), [])
		self.assertEqual(check_digit(VALID[:14]), VALID[14])

	def test_a_mistyped_character_fails_the_check_digit(self):
		mistyped = VALID[:5] + "D" + VALID[6:]
		self.assertIn("check digit", problems(mistyped)[0])

	def test_lower_case_is_named(self):
		self.assertIn("capitals", problems(VALID.lower())[0])

	def test_a_pan_in_the_gstin_field_is_named_as_a_pan(self):
		self.assertIn("is a PAN", problems("AABCU9603R")[0])

	def test_the_wrong_length_is_named(self):
		self.assertIn("14 characters", problems(VALID[:14])[0])

	def test_characters_a_gstin_cannot_hold(self):
		self.assertIn("only digits and capital letters", problems("33AABCU9603R1Z-")[0])

	def test_a_state_that_disagrees_with_the_code(self):
		found = problems(VALID, "Karnataka")
		self.assertIn("state code 33", found[0])
		self.assertIn("Karnataka (29)", found[0])

	def test_state_names_match_the_way_addresses_write_them(self):
		self.assertEqual(state_code("TAMIL NADU"), "33")
		self.assertEqual(state_code("Orissa"), "21")
		self.assertEqual(state_code("Jammu & Kashmir"), "01")
		self.assertEqual(problems(VALID, "tamil-nadu"), [])

	def test_an_unknown_state_is_not_guessed_at(self):
		self.assertIsNone(state_code("Atlantis"))
		self.assertEqual(problems(VALID, "Atlantis"), [])

	def test_a_central_registration_is_not_held_to_a_state(self):
		central = "9917USA29001OSL"
		central = central[:14] + check_digit(central[:14])
		self.assertEqual(problems(central, "Karnataka"), [])

	def test_no_gstin_is_no_problem(self):
		self.assertEqual(problems("", "Tamil Nadu"), [])


class TestTheValidatorReportsIt(unittest.TestCase):
	def _export(self, gstin, state="Tamil Nadu"):
		export = copy.deepcopy(golden.load("sale_domestic_gst"))
		for ledger in export.masters.ledgers:
			if ledger.address:
				ledger.address = Address(lines=ledger.address.lines, state=state, gstin=gstin)
		for voucher in export.vouchers:
			if voucher.party_address:
				voucher.party_address = Address(lines=voucher.party_address.lines, state=state, gstin=gstin)
		return export

	def _gstin_findings(self, export):
		return [f for f in validate(export).findings if f.check == "gstin"]

	def test_a_clean_export_has_no_gstin_finding(self):
		self.assertEqual(self._gstin_findings(golden.load("sale_domestic_gst")), [])

	def test_a_bad_gstin_is_a_books_wrong_finding_on_each_subject(self):
		findings = self._gstin_findings(self._export(VALID[:-1] + "A"))
		self.assertTrue(findings)
		self.assertTrue(all(f.severity == WRONG for f in findings))
		subjects = [f.subject for f in findings]
		self.assertEqual(len(subjects), len(set(subjects)), "one finding per subject")
		self.assertIn("SINV-0001", subjects)

	def test_a_finding_does_not_stop_the_export(self):
		"""Tally imports a bad GSTIN, so it is not a blocking finding."""
		report = validate(self._export("AABCU9603R"))
		self.assertTrue(any(f.check == "gstin" for f in report.findings))
		self.assertFalse(any(f.check == "gstin" for f in report.blocking))


if __name__ == "__main__":
	unittest.main()
