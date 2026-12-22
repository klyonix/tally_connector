"""Carry a site over from `tally_connector`, this app's name before 2.0.

The app was renamed because the Frappe Cloud Marketplace needs a name nobody
else uses. The doctypes, the module and the `/tally-connector` address kept
theirs, so a site's settings, sync records and logs stay where they are. Only
the rows that say which app owns them have to change, and installing `kx_tally`
changes them.

Another publisher's app is also called `tally_connector`, with a module and a
`Tally Settings` of the same names. Installing over it would overwrite both, so
the install stops instead.
"""

import json

import frappe
from frappe import _

from kx_tally.patches.v1_0 import backfill_new_settings_defaults, backfill_sync_enabled
from kx_tally.patches.v1_1 import merge_duplicate_sync_records

OLD_APP = "tally_connector"
NEW_APP = "kx_tally"
MODULE = "Tally Connector"

# A doctype only this app has. The other `tally_connector` has none by this name.
OUR_DOCTYPE = "Tally Export Log"

# Places a site may name the app outside the installed list. Not every Frappe
# version has all of them.
APP_FIELDS = (
	("Workspace", "app"),
	("Workspace Sidebar", "app"),
	("Sidebar", "app"),
	("Desktop Icon", "app"),
	("User", "default_app"),
)


def before_install():
	"""Take over a site that runs this app under its old name."""
	if not frappe.db.exists("DocType", OUR_DOCTYPE):
		if frappe.db.exists("Module Def", MODULE):
			frappe.throw(
				_(
					"This site already has a {0} module from another app. "
					"KlyONIX Tally Connector uses the same module and Tally Settings names, "
					"so the two cannot share a site. Uninstall the other app first."
				).format(MODULE)
			)
		return

	for doctype, field in APP_FIELDS:
		if frappe.db.table_exists(doctype) and frappe.db.has_column(doctype, field):
			frappe.db.set_value(doctype, {field: OLD_APP}, field, NEW_APP, update_modified=False)
	if frappe.db.get_single_value("System Settings", "default_app") == OLD_APP:
		frappe.db.set_single_value("System Settings", "default_app", NEW_APP)

	# Renamed, not recreated, so a job somebody stopped stays stopped and a patch
	# that has run is not listed as new.
	_rename_prefix("Scheduled Job Type", "method")
	_rename_prefix("Patch Log", "patch")

	# The install adds this row for the new app, and refuses if one is there.
	# Deleted directly: the document's own delete would reach into the module.
	frappe.db.delete("Module Def", {"name": MODULE})

	# The model sync that follows adds a unique key, which fails on duplicates.
	merge_duplicate_sync_records.execute()

	_leave_installed_apps()
	frappe.flags.kx_tally_took_over = True


def after_install():
	"""Run the patches a site on an older release still owes.

	An install marks every patch as done without running it. These are safe to
	run again: they only fill in what has no value.
	"""
	if frappe.flags.pop("kx_tally_took_over", False):
		backfill_new_settings_defaults.execute()
		backfill_sync_enabled.execute()


def _rename_prefix(doctype, field):
	for row in frappe.get_all(doctype, filters={field: ("like", f"{OLD_APP}.%")}, fields=["name", field]):
		new = NEW_APP + row[field].removeprefix(OLD_APP)
		frappe.db.set_value(doctype, row.name, field, new, update_modified=False)


def _leave_installed_apps():
	apps = [app for app in frappe.get_installed_apps() if app != OLD_APP]
	frappe.db.set_global("installed_apps", json.dumps(apps))
	frappe.clear_cache()
