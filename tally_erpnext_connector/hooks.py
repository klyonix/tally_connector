app_name = "tally_erpnext_connector"
app_title = "Tally ERPNext Connector"
app_publisher = "KlyONIX Tech"
app_description = "ERPNext to Tally Prime XML Export & Sync"
app_email = "rk@klyonix.com"
app_license = "AGPLv3"
app_version = "1.0.0"

required_apps = ["erpnext"]

# ──────────────────────────────────────────────
# Desk Home Screen
# ──────────────────────────────────────────────
add_to_apps_screen = [
    {
        "name": "tally_erpnext_connector",
        # No `logo` key: the tile falls back to a default. The original pointed
        # at /assets/.../images/tally-logo.png, which has never existed in this
        # tree - a dead asset path is worse than no icon. Add one under
        # tally_erpnext_connector/public/images/ and put the key back.
        "title": "Tally ERPNext Connector",
        "route": "/tally-erpnext-connector",
        "has_permission": "tally_erpnext_connector.api.sync.has_app_permission",
    }
]

# ──────────────────────────────────────────────
# Scheduled tasks
# ──────────────────────────────────────────────
scheduler_events = {
    "hourly": [
        "tally_erpnext_connector.api.sync.auto_sync_to_tally"
    ],
    "daily": [
        "tally_erpnext_connector.api.sync.daily_full_sync"
    ],
}

# ──────────────────────────────────────────────
# Whitelisted API methods
# ──────────────────────────────────────────────
# (all frappe.whitelist decorated functions are auto-registered)

# ──────────────────────────────────────────────
# DocType JS overrides
# ──────────────────────────────────────────────
doctype_js = {
    "Sales Invoice":    "tally_erpnext_connector/doctype/overrides/sales_invoice_tally.js",
    "Purchase Invoice": "tally_erpnext_connector/doctype/overrides/purchase_invoice_tally.js",
    "Payment Entry":    "tally_erpnext_connector/doctype/overrides/payment_entry_tally.js",
    "Journal Entry":    "tally_erpnext_connector/doctype/overrides/journal_entry_tally.js",
}

# NOTE: app_include_js / app_include_css are intentionally omitted.
# Those keys require a compiled bundle under assets/tally_erpnext_connector/
# which needs an esbuild entry point. Since this app has no custom
# bundle, removing them prevents the ERR_INVALID_ARG_TYPE build error.

website_route_rules = [{'from_route': '/tally-erpnext-connector/<path:app_path>', 'to_route': 'tally_erpnext_connector'}, {'from_route': '/tally-erpnext-connector', 'to_route': 'tally_erpnext_connector'}]
