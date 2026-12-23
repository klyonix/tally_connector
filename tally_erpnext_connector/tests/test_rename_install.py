"""
A site that had the app as `tally_connector` installs it under its new name.

The installed-apps list is never written here: Frappe commits when it changes,
so the two calls that would are stood in for. The module's row is changed in
the test's own transaction and rolled back with it.
"""

from __future__ import annotations

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from tally_erpnext_connector import install


class TestInstallingOverTheOldName(IntegrationTestCase):
	def test_the_module_and_the_installed_app_move_to_the_new_name(self):
		frappe.db.set_value("Module Def", install.MODULE, "app_name", install.OLD_APP, update_modified=False)
		apps = ["frappe", "erpnext", install.OLD_APP]
		with (
			patch("frappe.get_installed_apps", return_value=apps),
			patch("frappe.installer.remove_from_installed_apps") as removed,
		):
			install.before_install()
		self.assertEqual(frappe.db.get_value("Module Def", install.MODULE, "app_name"), install.NEW_APP)
		removed.assert_called_once_with(install.OLD_APP)

	def test_a_site_that_never_had_the_old_app_is_left_alone(self):
		frappe.db.set_value("Module Def", install.MODULE, "app_name", install.NEW_APP, update_modified=False)
		with (
			patch("frappe.get_installed_apps", return_value=["frappe", "erpnext"]),
			patch("frappe.installer.remove_from_installed_apps") as removed,
		):
			install.before_install()
		self.assertEqual(frappe.db.get_value("Module Def", install.MODULE, "app_name"), install.NEW_APP)
		removed.assert_not_called()

	def test_the_hook_is_registered(self):
		from tally_erpnext_connector import hooks

		self.assertEqual(hooks.before_install, "tally_erpnext_connector.install.before_install")
