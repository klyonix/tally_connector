"""
Vouchers entered in Tally, brought back to ERPNext through a person.

ERPNext is the book of record and Tally receives it. Somebody still keys
vouchers into Tally - a receipt taken at the counter, a journal the auditor
asked for - and those never reached ERPNext. This reads them back into a list
where a person decides, one at a time, what each becomes. Nothing reaches
ERPNext's ledger unseen: approving makes a draft, which the person submits.

Three things make that safe.

**Only what changed is read.** Tally keeps a change counter for the company
that moves on every voucher created, altered or cancelled. An unmoved counter
means nothing to read; a moved one is followed by a read of just the vouchers
whose own counter is past the last one seen, which Tally filters itself.

**What this connector sent is told apart from what was keyed in Tally.** A
voucher this connector sent is on the sync ledger by its number, its GUID or
Tally's id for it. Where Tally renumbered it, a voucher of the same date and
the same value as one recorded as sent is taken as that one. Those are kept,
marked as from ERPNext, so an edit made to them in Tally can be seen.

**What comes back does not go out again.** An approved voucher's draft is put
on the sync ledger as already in Tally, which is the outcome nothing is ever
sent for, so submitting it does not post it to Tally a second time.

A voucher deleted in Tally leaves no counter to see and is not noticed here.
"""

from __future__ import annotations

import json
from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import add_days, getdate, now_datetime, today

from tally_erpnext_connector.tally.extract_rules import tally_key

DOCTYPE = "Tally Inbound Voucher"

WAITING = "Waiting"
APPROVED = "Approved"
REJECTED = "Rejected"
NOT_SUPPORTED = "Not supported"
FROM_ERPNEXT = "From ERPNext"
CHANGED = "Changed in Tally"
CANCELLED = "Cancelled in Tally"

# What a person can still decide on.
OPEN = (WAITING,)

# The kinds that become a Journal Entry, by the setting that names each in
# Tally and Tally's own name for it.
ACCOUNTING_KINDS = {
	"journal": ("journal_voucher_type", "Journal"),
	"payment": ("payment_voucher_type", "Payment"),
	"receipt": ("receipt_voucher_type", "Receipt"),
	"contra": ("contra_voucher_type", "Contra"),
}

# How far past today a read looks, so a voucher dated ahead is still read.
AHEAD_DAYS = 366


def _settings():
	return frappe.get_cached_doc("Tally Settings")


def _role_of(kind, settings):
	"""journal, payment, receipt or contra for a Tally voucher type; None for anything else."""
	key = tally_key(kind)
	for role, (field, default) in ACCOUNTING_KINDS.items():
		if key in {tally_key(settings.get(field) or default), tally_key(default)}:
			return role
	return None


# ─────────────────────────────────────────────────────────────────────────────
# Tally's ledgers, back to ERPNext
# ─────────────────────────────────────────────────────────────────────────────


def ledger_map(company):
	"""Each Tally ledger this connector names, by Tally's way of comparing names, to what it is in ERPNext.

	The same names the export gives: an account by its name less the company
	abbreviation, a party by the name the party resolution gave it. A party
	is looked up before an account, as Tally's ledger for a party is the party.
	"""
	from tally_erpnext_connector.tally.extract.naming import _party_names
	from tally_erpnext_connector.utils.ledgers import ledger_name

	out = {}
	for row in frappe.get_all(
		"Account",
		filters={"company": company, "is_group": 0, "disabled": 0},
		fields=["name", "account_type", "account_currency"],
		limit_page_length=0,
	):
		out[tally_key(ledger_name(row.name, company))] = {
			"account": row.name,
			"account_type": row.account_type,
			"currency": row.account_currency,
		}
	for (party_type, party), name in _party_names().items():
		out[tally_key(name)] = {"party_type": party_type, "party": party}
	return out


def _party_account(party_type, party, company):
	from erpnext.accounts.party import get_party_account

	return get_party_account(party_type, party, company)


def _bill_reference(party_type, bills):
	"""The ERPNext invoice a line settles, where Tally names one this connector sent.

	This connector names a bill after the ERPNext document, so an `Agst Ref`
	to that name is that invoice.
	"""
	doctype = {"Customer": "Sales Invoice", "Supplier": "Purchase Invoice"}.get(party_type)
	if not doctype:
		return None
	for bill in bills:
		if (bill.get("kind") or "").strip().lower() == "agst ref" and frappe.db.exists(
			doctype, {"name": bill.get("name"), "docstatus": 1}
		):
			return doctype, bill.get("name")
	return None


def map_lines(voucher, mapping, company):
	"""Each of the voucher's lines with what it is in ERPNext, and what stops it.

	Tally's sign throughout: negative is a debit.
	"""
	lines, problems = [], []
	currency = frappe.get_cached_value("Company", company, "default_currency")
	for posting in voucher.postings:
		found = mapping.get(tally_key(posting.ledger))
		line = {
			"ledger": posting.ledger,
			"amount": str(posting.amount),
			"bills": [{"name": b.name, "kind": b.kind, "amount": str(b.amount)} for b in posting.bills],
			"instrument": posting.instrument,
		}
		if not found:
			problems.append(
				_("Tally ledger {0} matches no ERPNext account or party in {1}.").format(
					posting.ledger, company
				)
			)
		elif found.get("party"):
			account = _party_account(found["party_type"], found["party"], company)
			line.update(party_type=found["party_type"], party=found["party"], account=account)
			if not account:
				problems.append(
					_("{0} {1} has no receivable or payable account in {2}.").format(
						found["party_type"], found["party"], company
					)
				)
			reference = _bill_reference(found["party_type"], line["bills"])
			if reference:
				line.update(reference_type=reference[0], reference_name=reference[1])
		else:
			line.update(account=found["account"], account_type=found["account_type"])
			if found.get("currency") and found["currency"] != currency:
				problems.append(
					_("{0} is kept in {1}, and a voucher from Tally is in {2}.").format(
						found["account"], found["currency"], currency
					)
				)
		lines.append(line)
	if voucher.total() != 0:
		problems.append(_("Its lines total {0} rather than nought.").format(voucher.total()))
	return lines, problems


# ─────────────────────────────────────────────────────────────────────────────
# Ours, or keyed in Tally
# ─────────────────────────────────────────────────────────────────────────────


def _sent(company, tally_company):
	"""What the sync ledger says this connector sent to this company."""
	from tally_erpnext_connector.utils.sync_ledger import IN_TALLY, NEEDS_A_PERSON

	rows = frappe.get_all(
		"Tally Sync Record",
		filters={
			"erpnext_company": company,
			"tally_company": tally_company,
			"outcome": ["in", [*IN_TALLY, *NEEDS_A_PERSON]],
		},
		fields=["source_doctype", "source_name", "voucher_number", "tally_guid", "tally_voucher_id"],
		limit_page_length=0,
	)
	return {
		"numbers": {r.voucher_number for r in rows if r.voucher_number},
		"guids": {r.tally_guid for r in rows if r.tally_guid},
		"ids": {r.tally_voucher_id for r in rows if r.tally_voucher_id},
		"names": {r.source_name for r in rows},
	}


def _value(voucher):
	return sum((-p.amount for p in voucher.postings if p.amount < 0), Decimal("0"))


def _sent_by_date_and_value(company, names, vouchers):
	"""(date, value) of each sent document on the dates these vouchers carry.

	For a voucher Tally renumbered: its number no longer says it was ours,
	and a document of ours on the same day for the same value does.
	"""
	dates = sorted({v.date for v in vouchers if v.date})
	if not dates or not names:
		return set()
	from frappe.query_builder.functions import Sum

	gl = frappe.qb.DocType("GL Entry")
	rows = (
		frappe.qb.from_(gl)
		.select(gl.voucher_no, gl.posting_date, Sum(gl.debit).as_("value"))
		.where(
			(gl.company == company)
			& (gl.is_cancelled == 0)
			& (gl.posting_date.isin(dates))
			& (gl.voucher_no.isin(sorted(names)))
		)
		.groupby(gl.voucher_no, gl.posting_date)
	).run(as_dict=True)
	return {(getdate(r.posting_date), Decimal(str(r.value or 0)).quantize(Decimal("0.01"))) for r in rows}


def is_ours(voucher, sent, by_value):
	"""Whether this connector sent this voucher, and how that is known; (bool, how)."""
	if voucher.guid and voucher.guid in sent["guids"]:
		return True, "GUID"
	if voucher.master_id and voucher.master_id in sent["ids"]:
		return True, "Tally's id"
	if voucher.number and voucher.number in sent["numbers"]:
		return True, "number"
	if voucher.remote_id and voucher.remote_id in sent["names"]:
		return True, "remote id"
	if (voucher.date, _value(voucher).quantize(Decimal("0.01"))) in by_value:
		return True, "date and value"
	return False, ""


# ─────────────────────────────────────────────────────────────────────────────
# Reading
# ─────────────────────────────────────────────────────────────────────────────


def _company_pair():
	from tally_erpnext_connector.api.export import _resolve_company

	settings = _settings()
	company = _resolve_company(settings.get("erpnext_company") or None)
	tally_company = (settings.company_name_in_tally or "").strip()
	if not tally_company:
		frappe.throw(_("Set the company name in Tally in Tally Settings before reading from it."))
	return company, tally_company


def read_from_tally(from_date=None, connector=None):
	"""Bring back whatever changed in Tally since the last read. Returns what was found.

	`from_date` is needed the first time, and is kept: vouchers dated before it
	are left alone, which is what stops a first read pulling a decade of books.
	"""
	from tally_erpnext_connector.tally.books import iter_vouchers
	from tally_erpnext_connector.utils.connection import TallyConnector

	settings = _settings()
	company, tally_company = _company_pair()
	start = getdate(from_date) if from_date else settings.get("inbox_from_date")
	if not start:
		frappe.throw(_("Choose the date to bring Tally's vouchers back from."))
	start = getdate(start)
	if from_date and getdate(from_date) != getdate(settings.get("inbox_from_date") or "1900-01-01"):
		frappe.db.set_single_value("Tally Settings", {"inbox_from_date": start, "inbox_checkpoint": 0})
		frappe.clear_document_cache("Tally Settings", "Tally Settings")

	conn = connector or TallyConnector()
	same = (settings.get("inbox_checkpoint_company") or "") == tally_company and not from_date
	checkpoint = int(settings.get("inbox_checkpoint") or 0) if same else 0
	master_checkpoint = int(settings.get("inbox_master_checkpoint") or 0) if same else 0

	# Masters first, so a voucher read in the same go can be mapped to a
	# ledger somebody approves from this same list.
	from tally_erpnext_connector.utils.inbox_masters import read_masters

	masters = read_masters(company, tally_company, conn, master_checkpoint)
	if masters is None:
		return {
			"success": False,
			"error": _("Tally did not answer with its ledgers and items, so nothing was read on a guess."),
		}
	master_counts, master_checkpoint = masters
	frappe.db.set_single_value(
		"Tally Settings",
		{"inbox_master_checkpoint": master_checkpoint, "inbox_checkpoint_company": tally_company},
	)
	if not same:
		frappe.db.set_single_value("Tally Settings", "inbox_checkpoint", 0)

	mark = conn.voucher_mark()
	if mark is not None and checkpoint and mark <= checkpoint:
		frappe.clear_document_cache("Tally Settings", "Tally Settings")
		return {"success": True, "changed": False, "read": 0, "mark": mark, **master_counts}

	body = conn.vouchers_changed(checkpoint, start, add_days(today(), AHEAD_DAYS))
	if body is None:
		return {
			"success": False,
			"error": _("Tally did not answer with its vouchers, so nothing was read on a guess."),
		}
	vouchers = [v for v in iter_vouchers(body, skip_unposted=False) if v.guid and not v.optional]
	counts = _take(vouchers, company, tally_company)

	frappe.db.set_single_value(
		"Tally Settings",
		{
			"inbox_checkpoint": max([checkpoint, mark or 0, *(v.alter_id for v in vouchers)]),
			"inbox_checkpoint_company": tally_company,
		},
	)
	frappe.clear_document_cache("Tally Settings", "Tally Settings")
	return {"success": True, "changed": True, "read": len(vouchers), "mark": mark, **counts, **master_counts}


def _take(vouchers, company, tally_company):
	settings = _settings()
	mapping = ledger_map(company)
	sent = _sent(company, tally_company)
	by_value = _sent_by_date_and_value(company, sent["names"], vouchers)
	known = {
		r.guid: r
		for r in frappe.get_all(
			DOCTYPE,
			filters={"tally_company": tally_company, "guid": ["in", [v.guid for v in vouchers] or [""]]},
			fields=["name", "guid", "status", "alter_id"],
		)
	}
	counts = {"new": 0, "ours": 0, "changed": 0, "cancelled": 0, "updated": 0}
	now = now_datetime()
	for voucher in vouchers:
		row = known.get(voucher.guid)
		if row is None:
			counts[_add(voucher, company, tally_company, mapping, sent, by_value, settings, now)] += 1
		else:
			outcome = _refresh(row, voucher, company, mapping, now)
			if outcome:
				counts[outcome] += 1
	return counts


def _content(voucher, company, mapping):
	lines, problems = map_lines(voucher, mapping, company)
	return {
		"voucher_type": voucher.kind,
		"voucher_number": voucher.number,
		"voucher_date": voucher.date,
		"party": voucher.party,
		"narration": voucher.narration,
		"reference": voucher.reference,
		"amount": float(_value(voucher)),
		"master_id": voucher.master_id,
		"alter_id": voucher.alter_id,
		"lines": json.dumps(lines, indent=1),
	}, problems


def _unsupported(voucher, settings):
	"""Why a voucher cannot become a Journal Entry, or None when it can."""
	if voucher.has_stock or voucher.is_invoice:
		return _("It carries stock or is an invoice; enter it in ERPNext as one.")
	if not _role_of(voucher.kind, settings):
		return _(
			"A {0} voucher is not one this list can make a Journal Entry of; enter it in ERPNext."
		).format(voucher.kind)
	return None


def _add(voucher, company, tally_company, mapping, sent, by_value, settings, now):
	content, problems = _content(voucher, company, mapping)
	ours, how = is_ours(voucher, sent, by_value)
	unsupported = _unsupported(voucher, settings)
	if ours:
		status, problems, outcome = (
			FROM_ERPNEXT,
			[_("Sent by this connector, known by its {0}.").format(how)],
			"ours",
		)
	elif voucher.cancelled:
		status, outcome = CANCELLED, "cancelled"
	elif unsupported:
		status, problems, outcome = NOT_SUPPORTED, [unsupported], "new"
	else:
		status, outcome = WAITING, "new"
	doc = frappe.new_doc(DOCTYPE)
	doc.update(content)
	doc.update(
		{
			"company": company,
			"tally_company": tally_company,
			"guid": voucher.guid,
			"status": status,
			"problems": "\n".join(problems),
			"first_seen": now,
			"last_seen": now,
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	return outcome


def _refresh(row, voucher, company, mapping, now):
	"""A voucher seen before. Its content follows Tally until somebody has decided on it."""
	values = {"last_seen": now}
	outcome = None
	moved = int(voucher.alter_id or 0) > int(row.alter_id or 0)
	if row.status in (WAITING, NOT_SUPPORTED, REJECTED):
		content, problems = _content(voucher, company, mapping)
		values.update(content)
		if row.status != NOT_SUPPORTED:
			values["problems"] = "\n".join(problems)
		if voucher.cancelled and row.status == WAITING:
			values["status"], outcome = CANCELLED, "cancelled"
		elif moved:
			outcome = "updated"
	elif row.status in (APPROVED, FROM_ERPNEXT) and moved:
		values["status"] = CANCELLED if voucher.cancelled else CHANGED
		values["alter_id"] = voucher.alter_id
		values["problems"] = (
			_("Cancelled in Tally after it was in ERPNext; settle it in ERPNext.")
			if voucher.cancelled
			else _("Changed in Tally after it was in ERPNext; compare the two and settle the difference.")
		)
		outcome = "cancelled" if voucher.cancelled else "changed"
	frappe.db.set_value(DOCTYPE, row.name, values, update_modified=bool(outcome))
	return outcome


# ─────────────────────────────────────────────────────────────────────────────
# Deciding
# ─────────────────────────────────────────────────────────────────────────────


def _open(name):
	"""The row, locked, if a person can still decide on it."""
	frappe.db.get_value(DOCTYPE, name, "name", for_update=True)
	doc = frappe.get_doc(DOCTYPE, name)
	if doc.status not in OPEN:
		frappe.throw(_("{0} is {1}; only a voucher waiting can be decided on.").format(name, doc.status))
	return doc


def _journal_type(role, lines):
	if role == "contra":
		return "Contra Entry"
	if role in ("payment", "receipt"):
		kinds = {line.get("account_type") for line in lines}
		if "Bank" in kinds:
			return "Bank Entry"
		if "Cash" in kinds:
			return "Cash Entry"
	return "Journal Entry"


def approve(name):
	"""A draft Journal Entry made from the voucher, mapped afresh. Returns its name.

	Mapped again rather than trusting what was stored, because an account or
	party may have been added in ERPNext since the voucher was read, and a
	draft built on the old reading would carry the old problem.
	"""
	doc = _open(name)
	lines, problems = map_lines(_voucher_from(doc), ledger_map(doc.company), doc.company)
	if problems:
		frappe.db.set_value(DOCTYPE, doc.name, "problems", "\n".join(problems))
		frappe.throw("\n".join(problems), title=_("Not ready"))

	role = _role_of(doc.voucher_type, _settings())
	entry = frappe.new_doc("Journal Entry")
	entry.company = doc.company
	entry.posting_date = doc.voucher_date
	entry.voucher_type = _journal_type(role, lines)
	if entry.voucher_type == "Bank Entry":
		entry.cheque_no = (
			doc.reference
			or next((l["instrument"] for l in lines if l.get("instrument")), "")
			or doc.voucher_number
		)[:140]
		entry.cheque_date = doc.voucher_date
	entry.user_remark = "\n".join(
		part
		for part in (doc.narration, _("From Tally: {0} {1}").format(doc.voucher_type, doc.voucher_number))
		if part
	)
	for line in lines:
		amount = Decimal(line["amount"])
		row = {
			"account": line["account"],
			"debit_in_account_currency": float(-amount) if amount < 0 else 0,
			"credit_in_account_currency": float(amount) if amount > 0 else 0,
		}
		if line.get("party"):
			row.update(party_type=line["party_type"], party=line["party"])
		if line.get("reference_name"):
			row.update(reference_type=line["reference_type"], reference_name=line["reference_name"])
		entry.append("accounts", row)
	entry.insert()

	_record_as_in_tally(entry.name, doc)
	doc.db_set(
		{
			"status": APPROVED,
			"erpnext_doctype": "Journal Entry",
			"erpnext_document": entry.name,
			"decided_by": frappe.session.user,
			"decided_on": now_datetime(),
			"problems": "",
			"lines": json.dumps(lines, indent=1),
		}
	)
	return entry.name


def _voucher_from(doc):
	"""The voucher as it was read, rebuilt from the row, so it can be mapped afresh."""
	from tally_erpnext_connector.tally.books import BillRef, TallyPosting, TallyVoucher

	return TallyVoucher(
		guid=doc.guid,
		kind=doc.voucher_type,
		date=getdate(doc.voucher_date),
		number=doc.voucher_number,
		postings=[
			TallyPosting(
				ledger=line["ledger"],
				amount=Decimal(line["amount"]),
				bills=[BillRef(b["name"], b["kind"], Decimal(b["amount"])) for b in line.get("bills") or []],
				instrument=line.get("instrument") or "",
			)
			for line in json.loads(doc.lines or "[]")
		],
	)


def recheck(company):
	"""Map every waiting voucher afresh, and settle every waiting master ERPNext now has.

	Run after a master is approved, so a voucher stopped for want of that
	ledger is ready without another read of Tally; and on request, after
	somebody has made an account or a party in ERPNext by hand.
	"""
	from tally_erpnext_connector.tally.extract.naming import _party_names
	from tally_erpnext_connector.utils.inbox_masters import settle_waiting

	# A party just made is a name the cached resolution has not seen.
	cache = getattr(frappe.local, "request_cache", None)
	if cache is not None:
		cache.clear()
	_party_names()
	mapping = ledger_map(company)
	ready = 0
	for name in frappe.get_all(DOCTYPE, filters={"company": company, "status": WAITING}, pluck="name"):
		doc = frappe.get_doc(DOCTYPE, name)
		lines, problems = map_lines(_voucher_from(doc), mapping, company)
		if doc.problems and not problems:
			ready += 1
		frappe.db.set_value(
			DOCTYPE, name, {"problems": "\n".join(problems), "lines": json.dumps(lines, indent=1)}
		)
	settle_waiting(company)
	return ready


def _record_as_in_tally(entry, doc):
	"""Put the draft on the sync ledger as already in Tally, so it is never sent there."""
	from tally_erpnext_connector.utils.sync_ledger import EXISTING, note_attempt, note_outcome

	record = note_attempt(
		"Journal Entry",
		entry,
		doc.company,
		doc.tally_company,
		voucher_type=doc.voucher_type,
		voucher_number=doc.voucher_number,
		tally_guid=doc.guid,
	)
	note_outcome(
		record,
		EXISTING,
		_("Keyed in Tally and brought into ERPNext from the review list as {0}.").format(doc.name),
		tally_voucher_id=doc.master_id,
	)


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


def counts(company=None):
	"""How many rows in each state."""
	from frappe.query_builder.functions import Count

	table = frappe.qb.DocType(DOCTYPE)
	query = frappe.qb.from_(table).select(table.status, Count(table.name).as_("n")).groupby(table.status)
	if company:
		query = query.where(table.company == company)
	return {r.status: r.n for r in query.run(as_dict=True)}
