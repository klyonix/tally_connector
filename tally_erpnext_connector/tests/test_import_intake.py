"""
Import from Tally, given the files Tally actually writes.

Every new customer and supplier in a file used to be put in the root of its
tree, `All Customer Groups` or `All Supplier Groups`, which ERPNext refuses: so
the first party in any file stopped the import. And a UTF-16 export, which is
what Tally writes, was decoded as UTF-8 with the errors replaced.
"""

from __future__ import annotations

import frappe
from frappe.tests import IntegrationTestCase

from tally_erpnext_connector.api import import_data

CUSTOMER, SUPPLIER = "Intake Probe Customer", "Intake Probe Supplier"
FILE = (
	"<ENVELOPE><BODY><IMPORTDATA><REQUESTDATA>"
	f'<TALLYMESSAGE><LEDGER NAME="{CUSTOMER}"><PARENT>Sundry Debtors</PARENT></LEDGER></TALLYMESSAGE>'
	f'<TALLYMESSAGE><LEDGER NAME="{SUPPLIER}"><PARENT>Sundry Creditors</PARENT></LEDGER></TALLYMESSAGE>'
	"</REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>"
)


class TestImportIntake(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.company = frappe.db.get_value("Company", {}, "name")

	def tearDown(self):
		for doctype, name in (("Customer", CUSTOMER), ("Supplier", SUPPLIER)):
			if frappe.db.exists(doctype, name):
				frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit - the import commits, so the test clears up for good

	def _file(self, content):
		doc = frappe.get_doc(
			{"doctype": "File", "file_name": "intake-probe.xml", "content": content, "is_private": 1}
		).insert(ignore_permissions=True)
		self.addCleanup(frappe.delete_doc, "File", doc.name, force=True, ignore_permissions=True)
		return doc

	def test_new_parties_go_in_a_group_erpnext_accepts(self):
		result = import_data._import_xml(FILE, company=self.company)
		self.assertTrue(result["success"], result.get("error"))
		self.assertEqual(result["counts"]["customers"], 1)
		self.assertEqual(result["counts"]["suppliers"], 1)
		group = frappe.db.get_value("Customer", CUSTOMER, "customer_group")
		self.assertFalse(frappe.db.get_value("Customer Group", group, "is_group"))
		group = frappe.db.get_value("Supplier", SUPPLIER, "supplier_group")
		self.assertFalse(frappe.db.get_value("Supplier Group", group, "is_group"))

	def test_a_utf16_export_without_its_mark_is_read(self):
		doc = self._file(FILE.encode("utf-16-le"))
		result = import_data.validate_file(doc.file_url)
		self.assertTrue(result["success"], result.get("error"))
		self.assertEqual(result["objects"], 2)

	def test_a_file_declaring_its_own_entities_is_refused(self):
		doc = self._file('<!DOCTYPE x [<!ENTITY a "b">]><ENVELOPE>&a;</ENVELOPE>')
		with self.assertRaises(frappe.ValidationError) as raised:
			import_data.validate_file(doc.file_url)
		self.assertIn("entities", str(raised.exception))
