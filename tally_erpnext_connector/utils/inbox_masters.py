"""
Ledgers and stock items created in Tally, brought back to ERPNext through a person.

A voucher keyed in Tally often names a ledger keyed there too: a new customer
at the counter, an expense head the auditor added. ERPNext has never heard of
it, and the voucher waits for want of it. This reads back what Tally created
or changed since the last read and lists each master ERPNext has not got, with
what approving would make of it:

    a ledger under Sundry Debtors       a Customer
    a ledger under Sundry Creditors     a Supplier
    any other ledger                    an Account, under the account of its group's name
    a stock item                        an Item

Where it sits is read from Tally's own tree of groups, by what each group is
rather than what it is called, so a renamed Sundry Debtors still holds the
customers. Approving makes the record with the approver's own permission, and
the vouchers waiting are looked at again straight after, so one stopped for
want of it can go through without another read of Tally.
"""

from __future__ import annotations

import dataclasses
import json

import frappe
from frappe import _
from frappe.utils import now_datetime

from tally_erpnext_connector.tally.extract_rules import tally_key

DOCTYPE = "Tally Inbound Master"

WAITING = "Waiting"
APPROVED = "Approved"
REJECTED = "Rejected"
IN_ERPNEXT = "In ERPNext"

# Tally's own ledgers that ERPNext keeps its own way and needs no copy of.
NOT_BROUGHT = {tally_key("Profit & Loss A/c")}


# ─────────────────────────────────────────────────────────────────────────────
# What ERPNext already has
# ─────────────────────────────────────────────────────────────────────────────


def _group_accounts(company):
	"""Tally's name for each ERPNext group account, compared Tally's way, to the account."""
	from tally_erpnext_connector.utils.ledgers import group_name

	return {
		tally_key(group_name(row.name, company)): row.name
		for row in frappe.get_all(
			"Account", filters={"company": company, "is_group": 1}, fields=["name"], limit_page_length=0
		)
	}


def _items_held():
	held = set()
	for row in frappe.get_all("Item", fields=["name", "item_name"], limit_page_length=0):
		held.add(tally_key(row.name))
		held.add(tally_key(row.item_name))
	return held


def _uom_for(unit):
	"""The ERPNext UOM a Tally unit is, by its name or the symbol the export gives it."""
	from tally_erpnext_connector.tally.extract.naming import unit_name

	wanted = tally_key(unit)
	if not wanted:
		return None
	for name in frappe.get_all("UOM", pluck="name", limit_page_length=0):
		if wanted in (tally_key(name), tally_key(unit_name(name))):
			return name
	return None


def _item_group_for(parent):
	if parent:
		wanted = tally_key(parent)
		for row in frappe.get_all(
			"Item Group", fields=["name", "item_group_name", "is_group"], limit_page_length=0
		):
			if wanted in (tally_key(row.name), tally_key(row.item_group_name)):
				return row.name, None
	default = frappe.db.get_single_value("Stock Settings", "item_group") or "All Item Groups"
	note = (
		_("Tally's stock group {0} has no item group of its name in ERPNext, so it goes in {1}.").format(
			parent, default
		)
		if parent
		else None
	)
	return default, note


# ─────────────────────────────────────────────────────────────────────────────
# What each becomes
# ─────────────────────────────────────────────────────────────────────────────


def _ledger_plan(ledger, groups, company, group_accounts):
	"""(becomes, details, problems, notes) for a ledger ERPNext has not got."""
	from tally_erpnext_connector.tally import plan as books_plan
	from tally_erpnext_connector.utils.importer import _roots

	kind = books_plan.party_kind(ledger.parent, groups)
	if kind:
		scratch = books_plan.ImportPlan()
		party = books_plan.PartyPlan(
			kind=kind,
			name=ledger.name,
			group=ledger.parent,
			gstin=ledger.gstin,
			registration=ledger.registration,
			state=ledger.state,
			country=ledger.country,
			pincode=ledger.pincode,
			address=list(ledger.address),
			pan=ledger.pan,
			email=ledger.email,
			phone=ledger.phone,
		)
		books_plan._tidy_party(scratch, party)
		notes = [f.detail for f in scratch.findings]
		return kind, {"party": dataclasses.asdict(party)}, [], notes

	root_type = books_plan._nature(ledger.parent, groups) if ledger.parent in groups else None
	account_type = books_plan._account_type(ledger.parent, groups)
	notes, problems = [], []
	if account_type == "Stock":
		account_type = ""
		notes.append(
			_(
				"Tally holds stock on it; ERPNext moves a stock account only through stock transactions, so it is made untyped."
			)
		)
	parent = None
	for group in books_plan._ancestry(ledger.parent, groups):
		parent = group_accounts.get(tally_key(group.name)) or group_accounts.get(tally_key(group.identity))
		if parent:
			if group.name != ledger.parent:
				notes.append(
					_(
						"Tally's group {0} has no account of its name in ERPNext, so it goes under {1}."
					).format(ledger.parent, parent)
				)
			break
	if not parent:
		if not root_type:
			problems.append(
				_(
					"Its group {0} is not one Tally said anything about, so where it belongs is not known."
				).format(ledger.parent or "-")
			)
		else:
			parent = _roots(company).get(root_type)
			if parent:
				notes.append(
					_(
						"No group above it in Tally has an account of its name in ERPNext, so it goes at the top of {0}."
					).format(root_type)
				)
			else:
				problems.append(_("{0} has no {1} root account.").format(company, root_type))
	return (
		"Account",
		{"account": {"account_name": ledger.name, "parent_account": parent, "account_type": account_type}},
		problems,
		notes,
	)


def _hsn_problem(hsn):
	"""What India Compliance would say about this HSN code on a sales item, or None.

	Asked of India Compliance itself, so the rule is the one its settings set
	on this site rather than a copy of it: the item would otherwise be refused
	only when somebody approved it.
	"""
	try:
		from india_compliance.gst_india.doctype.gst_hsn_code.gst_hsn_code import validate_hsn_code
	except ImportError:
		return None
	try:
		validate_hsn_code(hsn)
	except frappe.ValidationError as e:
		frappe.clear_last_message()
		return _("{0} Tally gives it {1}.").format(str(e).strip(), hsn or _("no HSN code"))
	return None


def _item_plan(item):
	uom = _uom_for(item.unit)
	group, note = _item_group_for(item.parent)
	problems = []
	if not uom:
		problems.append(
			_("Its unit {0} is not a UOM in ERPNext; make it, then read from Tally again.").format(
				item.unit or "-"
			)
		)
	hsn_problem = _hsn_problem(item.hsn)
	if hsn_problem:
		problems.append(hsn_problem)
	values = {
		"item_code": item.name,
		"item_name": item.name,
		"item_group": group,
		"stock_uom": uom,
		"description": item.description,
	}
	if item.hsn and frappe.get_meta("Item").has_field("gst_hsn_code"):
		values["gst_hsn_code"] = item.hsn
	return ("Item", {"item": values}, problems, [note] if note else [])


# ─────────────────────────────────────────────────────────────────────────────
# Reading
# ─────────────────────────────────────────────────────────────────────────────


def read_masters(company, tally_company, conn, checkpoint):
	"""Bring back the masters changed since `checkpoint`. Returns (counts, new checkpoint), or None."""
	from tally_erpnext_connector.tally.books import read_groups_and_ledgers, read_stock_items
	from tally_erpnext_connector.utils.inbox import ledger_map

	mark = conn.master_mark()
	if mark is not None and checkpoint and mark <= checkpoint:
		return {"masters_changed": False}, checkpoint

	groups_body = conn.masters_changed("Group")
	ledgers_body = conn.masters_changed("Ledger", checkpoint)
	items_body = conn.masters_changed("StockItem", checkpoint)
	if groups_body is None or ledgers_body is None or items_body is None:
		return None
	groups, _ledgers, _removed = read_groups_and_ledgers(groups_body)
	_groups, ledgers, _removed = read_groups_and_ledgers(ledgers_body)
	items = read_stock_items(items_body)

	mapped = ledger_map(company)
	group_accounts = _group_accounts(company)
	held_items = _items_held()
	counts = {"ledgers": 0, "items": 0}
	now = now_datetime()
	for ledger in ledgers.values():
		key = tally_key(ledger.name)
		if key in NOT_BROUGHT or key in mapped:
			continue
		becomes, details, problems, notes = _ledger_plan(ledger, groups, company, group_accounts)
		if _upsert(
			"Ledger", ledger, ledger.parent, becomes, details, problems, notes, company, tally_company, now
		):
			counts["ledgers"] += 1
	for item in items.values():
		if tally_key(item.name) in held_items:
			continue
		becomes, details, problems, notes = _item_plan(item)
		if _upsert(
			"Stock Item", item, item.parent, becomes, details, problems, notes, company, tally_company, now
		):
			counts["items"] += 1

	alters = [x.alter_id for x in (*ledgers.values(), *items.values())]
	return {"masters_changed": True, **counts}, max([checkpoint or 0, mark or 0, *alters])


def _upsert(kind, master, under, becomes, details, problems, notes, company, tally_company, now):
	"""Add the master to the list, or bring a waiting one up to date. True for one newly listed."""
	identity = {"tally_company": tally_company, "kind": kind}
	identity.update({"guid": master.guid} if master.guid else {"tally_name": master.name})
	values = {
		"tally_name": master.name,
		"under": under,
		"becomes": becomes,
		"master_id": master.master_id,
		"alter_id": master.alter_id,
		"details": json.dumps(details, indent=1, default=str),
		"problems": "\n".join(problems),
		"notes": "\n".join(n for n in notes if n),
		"last_seen": now,
	}
	existing = frappe.db.get_value(DOCTYPE, identity, ["name", "status"], as_dict=True)
	if existing:
		if existing.status == WAITING:
			frappe.db.set_value(DOCTYPE, existing.name, values)
		return False
	doc = frappe.new_doc(DOCTYPE)
	doc.update({**identity, **values, "company": company, "guid": master.guid, "kind": kind})
	doc.update({"status": WAITING, "first_seen": now})
	doc.flags.ignore_permissions = True
	doc.insert()
	return True


# ─────────────────────────────────────────────────────────────────────────────
# Deciding
# ─────────────────────────────────────────────────────────────────────────────


def _open(name):
	frappe.db.get_value(DOCTYPE, name, "name", for_update=True)
	doc = frappe.get_doc(DOCTYPE, name)
	if doc.status != WAITING:
		frappe.throw(_("{0} is {1}; only one waiting can be decided on.").format(name, doc.status))
	return doc


def _may_create(doctype):
	if not frappe.has_permission(doctype, "create"):
		frappe.throw(_("Not permitted to create a {0}.").format(_(doctype)), frappe.PermissionError)


def approve(name):
	"""Make the record. Returns (doctype, name)."""
	from tally_erpnext_connector.tally.plan import ImportPlan, PartyPlan
	from tally_erpnext_connector.utils.importer import ensure_parties

	doc = _open(name)
	if doc.problems:
		frappe.throw(doc.problems, title=_("Not ready"))
	details = json.loads(doc.details or "{}")

	if doc.becomes in ("Customer", "Supplier"):
		_may_create(doc.becomes)
		party = PartyPlan(**details["party"])
		_made, mapping = ensure_parties(ImportPlan(parties=[party]), doc.company, commit_every=0)
		made = (doc.becomes, mapping[party.name])
	elif doc.becomes == "Account":
		_may_create("Account")
		values = details["account"]
		account = frappe.new_doc("Account")
		account.update(
			{
				"account_name": values["account_name"].strip(),
				"parent_account": values["parent_account"],
				"company": doc.company,
				"is_group": 0,
			}
		)
		if values.get("account_type"):
			account.account_type = values["account_type"]
		account.insert()
		made = ("Account", account.name)
	else:
		_may_create("Item")
		values = details["item"]
		item = frappe.new_doc("Item")
		item.update({**values, "is_stock_item": 1})
		item.insert()
		made = ("Item", item.name)

	doc.db_set(
		{
			"status": APPROVED,
			"erpnext_doctype": made[0],
			"erpnext_document": made[1],
			"decided_by": frappe.session.user,
			"decided_on": now_datetime(),
		}
	)
	from tally_erpnext_connector.utils.inbox import recheck

	recheck(doc.company)
	return made


def reject(name, reason):
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Say why, so whoever reads this list next knows."))
	doc = _open(name)
	doc.db_set(
		{
			"status": REJECTED,
			"reason": reason[:1000],
			"decided_by": frappe.session.user,
			"decided_on": now_datetime(),
		}
	)


def settle_waiting(company):
	"""Mark as in ERPNext every waiting master a record of its name has since appeared for."""
	from tally_erpnext_connector.utils.inbox import ledger_map

	mapped, held = ledger_map(company), _items_held()
	for row in frappe.get_all(
		DOCTYPE, filters={"company": company, "status": WAITING}, fields=["name", "kind", "tally_name"]
	):
		key = tally_key(row.tally_name)
		if (row.kind == "Ledger" and key in mapped) or (row.kind == "Stock Item" and key in held):
			frappe.db.set_value(DOCTYPE, row.name, "status", IN_ERPNEXT)


def counts(company=None):
	from frappe.query_builder.functions import Count

	table = frappe.qb.DocType(DOCTYPE)
	query = frappe.qb.from_(table).select(table.status, Count(table.name).as_("n")).groupby(table.status)
	if company:
		query = query.where(table.company == company)
	return {r.status: r.n for r in query.run(as_dict=True)}
