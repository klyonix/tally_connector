app_name = "kx_tally"
app_title = "Tally Connector"
app_publisher = "KlyONIX Tech"
app_description = "ERPNext to Tally Prime XML Export & Sync"
app_email = "rk@klyonix.com"
app_license = "AGPLv3"
app_version = "2.0.0"

required_apps = ["erpnext"]

# A site running this app under its old name, tally_connector, is carried over.
before_install = "kx_tally.takeover.before_install"
after_install = "kx_tally.takeover.after_install"

before_tests = "kx_tally.tests.site.before_tests"

# ──────────────────────────────────────────────
# Desk Home Screen
# ──────────────────────────────────────────────
add_to_apps_screen = [
	{
		"name": "kx_tally",
		# No `logo` key: the tile falls back to a default. The original pointed
		# at /assets/.../images/tally-logo.png, which has never existed in this
		# tree - a dead asset path is worse than no icon. Add one under
		# kx_tally/public/images/ and put the key back.
		"title": "Tally Connector",
		"route": "/tally-connector",
		"has_permission": "kx_tally.api.sync.has_app_permission",
	}
]

# ──────────────────────────────────────────────
# Scheduled tasks
# ──────────────────────────────────────────────
scheduler_events = {
	"hourly": ["kx_tally.api.sync.auto_sync_to_tally"],
	"daily": ["kx_tally.api.sync.daily_full_sync"],
}

# ──────────────────────────────────────────────
# Whitelisted API methods
# ──────────────────────────────────────────────
# (all frappe.whitelist decorated functions are auto-registered)

# ──────────────────────────────────────────────
# DocType JS overrides
# ──────────────────────────────────────────────
doctype_js = {
	"Sales Invoice": "tally_connector/doctype/overrides/sales_invoice_tally.js",
	"Purchase Invoice": "tally_connector/doctype/overrides/purchase_invoice_tally.js",
	"Payment Entry": "tally_connector/doctype/overrides/payment_entry_tally.js",
	"Journal Entry": "tally_connector/doctype/overrides/journal_entry_tally.js",
}

# NOTE: app_include_js / app_include_css are intentionally omitted.
# Those keys require a compiled bundle under assets/kx_tally/
# which needs an esbuild entry point. Since this app has no custom
# bundle, removing them prevents the ERR_INVALID_ARG_TYPE build error.

website_route_rules = [
	{"from_route": "/tally-connector/<path:app_path>", "to_route": "kx_tally"},
	{"from_route": "/tally-connector", "to_route": "kx_tally"},
]
