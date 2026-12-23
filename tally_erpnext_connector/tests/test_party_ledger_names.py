"""
Every party has a Tally ledger of its own, whatever it is called.

Tally holds one ledger per name, compared without case or punctuation. A
customer and a supplier of the same name, two customers sharing one, or a
party named like an account all went to one ledger: the second was dropped
from the masters and its vouchers were posted to the first, so the supplier's
bills sat on the customer and its GSTIN was lost.
"""

from __future__ import annotations

import frappe
from frappe.tests import IntegrationTestCase

from tally_erpnext_connector.tally.extract.masters import extract_masters
from tally_erpnext_connector.tally.extract.naming import _party_name, _party_names, renamed_parties
from tally_erpnext_connector.utils.ledgers import ledger_name

TWIN = "Twin Probe Traders"
# The same name to Tally, which ignores case and punctuation; a different one
# to the database, so a second customer can be made.
TWIN_AGAIN = "Twin-Probe Traders"


def _forget():
	"""The names are decided once a request; a test makes parties between asks."""
	cache = getattr(frappe.local, "request_cache", None)
	if cache is not None:
		cache.clear()


class TestPartiesWithOneName(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.company = frappe.db.get_value("Company", {}, "name")
		customer_group = frappe.db.get_value("Customer Group", {"is_group": 0}, "name")
		supplier_group = frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
		territory = frappe.db.get_value("Territory", {"is_group": 0}, "name") or "All Territories"

		def customer(name):
			return (
				frappe.get_doc(
					{
						"doctype": "Customer",
						"customer_name": name,
						"customer_group": customer_group,
						"territory": territory,
					}
				)
				.insert(ignore_permissions=True, set_name=frappe.generate_hash(length=10))
				.name
			)

		cls.customer = customer(TWIN)
		cls.second_customer = customer(TWIN_AGAIN)
		cls.supplier = (
			frappe.get_doc({"doctype": "Supplier", "supplier_name": TWIN, "supplier_group": supplier_group})
			.insert(ignore_permissions=True)
			.name
		)
		account = frappe.db.get_value(
			"Account", {"company": cls.company, "is_group": 0, "account_type": ""}, "name"
		)
		cls.account_ledger = ledger_name(account, cls.company)
		cls.named_like_an_account = customer(cls.account_ledger)
		_forget()

	def tearDown(self):
		_forget()

	def test_the_first_customer_keeps_the_name(self):
		self.assertEqual(_party_name("Customer", self.customer), TWIN)

	def test_a_supplier_of_the_same_name_has_its_own_ledger(self):
		self.assertEqual(_party_name("Supplier", self.supplier), f"{TWIN} (Supplier)")

	def test_a_second_customer_of_the_same_name_is_told_apart_by_its_id(self):
		self.assertEqual(
			_party_name("Customer", self.second_customer), f"{TWIN_AGAIN} ({self.second_customer})"
		)

	def test_a_party_named_like_an_account_does_not_take_the_account(self):
		self.assertEqual(
			_party_name("Customer", self.named_like_an_account), f"{self.account_ledger} (Customer)"
		)

	def test_no_two_parties_share_a_ledger(self):
		names = list(_party_names().values())
		self.assertEqual(len(names), len(set(names)))

	def test_each_is_a_ledger_in_the_masters(self):
		ledgers = {l.name: l.parent for l in extract_masters(self.company).ledgers}
		for party in (TWIN, f"{TWIN} (Supplier)", f"{TWIN_AGAIN} ({self.second_customer})"):
			self.assertIn(party, ledgers)
		self.assertNotEqual(ledgers[TWIN], ledgers[f"{TWIN} (Supplier)"], "a supplier went under debtors")

	def test_every_one_is_listed_with_why(self):
		mine = {r["party"]: r for r in renamed_parties()}
		self.assertEqual(mine[self.supplier]["shared_with"], f"Customer {self.customer}")
		self.assertEqual(mine[self.named_like_an_account]["shared_with"], "an account")
		self.assertNotIn(self.customer, mine)
