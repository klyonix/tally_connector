"""
Installing over a site that had this app under its old name.

Until 1.2 the app was `tally_connector`. A site that had it keeps every
setting, sync record and review-list row, because the DocTypes keep their
names and their module, Tally Connector. Two things still say the old name:
the module's row, which Frappe would otherwise try to create a second time
and fail on, and the site's list of installed apps, which would go on naming
an app the bench no longer has. Both move to the new name here, before
Frappe installs it. On a site that never had the old app nothing is done.
"""

from __future__ import annotations

import frappe

OLD_APP = "tally_connector"
NEW_APP = "tally_erpnext_connector"
MODULE = "Tally Connector"


def before_install():
	moved = False
	if frappe.db.get_value("Module Def", MODULE, "app_name") == OLD_APP:
		frappe.db.set_value("Module Def", MODULE, "app_name", NEW_APP, update_modified=False)
		moved = True

	if OLD_APP in frappe.get_installed_apps():
		from frappe.installer import remove_from_installed_apps

		remove_from_installed_apps(OLD_APP)
		moved = True

	if moved:
		print(f"Moved {MODULE} from {OLD_APP} to {NEW_APP}; its data is kept.")
