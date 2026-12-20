"""
The review list of vouchers keyed in Tally, from the dashboard.

Reading Tally and looking at the list is open to whoever runs an export.
Deciding is not: approving puts a draft in the ledger, so it takes the
narrower roles that importing does, and the draft is made with the approver's
own permission on Journal Entry.
"""

import json

import frappe

from tally_erpnext_connector.api.export import ADMIN_ROLES, EXPORT_ROLES, _require, _require_sync_enabled
from tally_erpnext_connector.utils import inbox, inbox_masters

LIST_FIELDS = [
	"name",
	"status",
	"voucher_type",
	"voucher_number",
	"voucher_date",
	"party",
	"amount",
	"problems",
	"erpnext_doctype",
	"erpnext_document",
	"reason",
	"decided_by",
	"decided_on",
	"last_seen",
]


@frappe.whitelist(methods=["POST"])
def read(from_date: str | None = None):
	"""Bring back from Tally whatever changed since the last read."""
	_require(EXPORT_ROLES)
	_require_sync_enabled()
	return inbox.read_from_tally(from_date)


@frappe.whitelist(methods=["GET", "POST"])
def rows(status: str | None = None, limit: int = 100, start: int = 0):
	"""The list, newest voucher first, with how many are in each state."""
	_require(EXPORT_ROLES)
	filters = {"status": status} if status else {}
	settings = frappe.get_cached_doc("Tally Settings")
	return {
		"rows": frappe.get_list(
			inbox.DOCTYPE,
			filters=filters,
			fields=LIST_FIELDS,
			order_by="voucher_date desc, voucher_number desc",
			limit_start=int(start or 0),
			limit_page_length=min(int(limit or 100), 500),
		),
		"counts": inbox.counts(),
		"from_date": str(settings.get("inbox_from_date") or "") or None,
		"can_decide": bool(set(ADMIN_ROLES) & set(frappe.get_roles()))
		or frappe.session.user == "Administrator",
	}


MASTER_FIELDS = [
	"name",
	"status",
	"kind",
	"tally_name",
	"under",
	"becomes",
	"problems",
	"notes",
	"erpnext_doctype",
	"erpnext_document",
	"reason",
	"decided_by",
	"last_seen",
]


@frappe.whitelist(methods=["GET", "POST"])
def masters(status: str | None = None, limit: int = 100, start: int = 0):
	"""Ledgers and stock items created in Tally that ERPNext has not got."""
	_require(EXPORT_ROLES)
	filters = {"status": status} if status else {}
	return {
		"rows": frappe.get_list(
			inbox_masters.DOCTYPE,
			filters=filters,
			fields=MASTER_FIELDS,
			order_by="kind asc, tally_name asc",
			limit_start=int(start or 0),
			limit_page_length=min(int(limit or 100), 500),
		),
		"counts": inbox_masters.counts(),
	}


@frappe.whitelist(methods=["POST"])
def approve_master(name: str):
	"""Make the Customer, Supplier, Account or Item, then look at the waiting vouchers again."""
	_require(ADMIN_ROLES)
	_require_sync_enabled()
	doctype, made = inbox_masters.approve(name)
	return {"success": True, "doctype": doctype, "name": made}


@frappe.whitelist(methods=["POST"])
def reject_master(name: str, reason: str):
	_require(ADMIN_ROLES)
	inbox_masters.reject(name, reason)
	return {"success": True}


@frappe.whitelist(methods=["POST"])
def recheck():
	"""Map the waiting vouchers afresh, after something was made in ERPNext by hand."""
	_require(EXPORT_ROLES)
	from tally_erpnext_connector.api.export import _resolve_company

	settings = frappe.get_cached_doc("Tally Settings")
	return {
		"success": True,
		"ready": inbox.recheck(_resolve_company(settings.get("erpnext_company") or None)),
	}


@frappe.whitelist(methods=["GET", "POST"])
def detail(name: str):
	"""One voucher with its lines and what each is in ERPNext."""
	_require(EXPORT_ROLES)
	doc = frappe.get_doc(inbox.DOCTYPE, name)
	doc.check_permission("read")
	out = doc.as_dict()
	out["lines"] = json.loads(doc.lines or "[]")
	out["items"] = json.loads(doc.get("items") or "[]")
	role = inbox._role_of(doc.voucher_type, inbox._settings())
	out["makes"] = inbox.DRAFT_OF.get(role, "Journal Entry") if role else ""
	return out


@frappe.whitelist(methods=["POST"])
def approve(name: str):
	"""Make the draft. The person submits it themselves, from the draft."""
	_require(ADMIN_ROLES)
	_require_sync_enabled()
	draft = inbox.approve(name)
	return {
		"success": True,
		"doctype": frappe.db.get_value(inbox.DOCTYPE, name, "erpnext_doctype"),
		"name": draft,
	}


@frappe.whitelist(methods=["POST"])
def reject(name: str, reason: str):
	_require(ADMIN_ROLES)
	inbox.reject(name, reason)
	return {"success": True}


@frappe.whitelist(methods=["GET", "POST"])
def summary():
	"""How many are waiting, for the sidebar and the overview."""
	_require(EXPORT_ROLES)
	return {"counts": inbox.counts(), "masters": inbox_masters.counts()}
