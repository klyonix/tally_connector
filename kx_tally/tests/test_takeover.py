"""
That a site running the app as `tally_connector` keeps its data and its choices.

The install itself is not run here, because the app is already installed on the
site the suite uses. These hold the rows `before_install` changes.
"""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from kx_tally import takeover


class TestTakeover(IntegrationTestCase):
	def setUp(self):
		# The real one clears the cache of the site the suite is running on.
		stop = patch("kx_tally.takeover._leave_installed_apps")
		self.leave = stop.start()
		self.addCleanup(stop.stop)
		self.addCleanup(frappe.flags.pop, "kx_tally_took_over", None)
		self.addCleanup(frappe.db.rollback)

	def test_a_stopped_job_stays_stopped_under_the_new_name(self):
		new = "kx_tally.api.sync.auto_sync_to_tally"
		name = frappe.db.get_value("Scheduled Job Type", {"method": new})
		frappe.db.set_value(
			"Scheduled Job Type", name, {"method": new.replace("kx_tally", "tally_connector"), "stopped": 1}
		)
		takeover.before_install()
		self.assertEqual(frappe.db.get_value("Scheduled Job Type", name, ["method", "stopped"]), (new, 1))

	def test_the_old_module_row_goes_and_the_old_app_is_left(self):
		frappe.db.set_value("Module Def", takeover.MODULE, "app_name", takeover.OLD_APP)
		takeover.before_install()
		self.assertFalse(frappe.db.exists("Module Def", takeover.MODULE))
		self.leave.assert_called_once()

	def test_only_the_app_part_of_a_patch_is_renamed(self):
		frappe.get_doc(
			{"doctype": "Patch Log", "patch": "tally_connector.patches.v9.tally_connector_thing #x"}
		).insert(ignore_permissions=True)
		takeover.before_install()
		self.assertTrue(
			frappe.db.exists("Patch Log", {"patch": "kx_tally.patches.v9.tally_connector_thing #x"})
		)

	def test_another_publishers_app_stops_the_install(self):
		with patch("kx_tally.takeover.OUR_DOCTYPE", "No Such DocType"):
			with self.assertRaises(frappe.ValidationError):
				takeover.before_install()
		self.assertTrue(frappe.db.exists("Module Def", takeover.MODULE))
		self.leave.assert_not_called()
