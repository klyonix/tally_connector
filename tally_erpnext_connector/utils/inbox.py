"""
Vouchers entered in Tally, brought back to ERPNext through a person.

A journal, payment, receipt or contra becomes a draft Journal Entry. A sales
or purchase voucher with stock items becomes a draft Sales or Purchase
Invoice with those items, its ledger lines left over becoming its taxes and
charges. A credit or debit note with stock items becomes the same invoice as
a return, against the invoice it names where ERPNext has that one. ERPNext
works the invoice out itself, and the draft is kept only when its total is
Tally's to the paisa.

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

# The kinds that become an invoice, the same way. A credit note is a sale
# returned and a debit note a purchase returned.
INVOICE_KINDS = {
	"sales": ("sales_voucher_type", "Sales"),
	"purchase": ("purchase_voucher_type", "Purchase"),
	"credit_note": ("credit_note_voucher_type", "Credit Note"),
	"debit_note": ("debit_note_voucher_type", "Debit Note"),
}
MAKES = {
	"sales": "Sales Invoice",
	"purchase": "Purchase Invoice",
	"credit_note": "Sales Invoice",
	"debit_note": "Purchase Invoice",
}
# What the review list calls each draft.
DRAFT_OF = {
	"sales": "Sales Invoice",
	"purchase": "Purchase Invoice",
	"credit_note": "Sales Invoice return",
	"debit_note": "Purchase Invoice return",
}
RETURNS = {"credit_note", "debit_note"}

# How far past today a read looks, so a voucher dated ahead is still read.
AHEAD_DAYS = 366


def _settings():
	return frappe.get_cached_doc("Tally Settings")


def _role_of(kind, settings):
	"""journal, payment, receipt, contra, sales, purchase, credit_note or debit_note for a Tally voucher type; None for anything else."""
	key = tally_key(kind)
	for role, (field, default) in {**ACCOUNTING_KINDS, **INVOICE_KINDS}.items():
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


def item_map():
	"""Each stock item name Tally may use, by Tally's way of comparing names, to the ERPNext Item.

	The name the export gives an item comes first; an item's own code second,
	which is the name an item made from this list's own masters carries.
	"""
	from tally_erpnext_connector.tally.extract.naming import stock_item_name

	rows = frappe.get_all("Item", fields=["name", "item_name", "stock_uom", "disabled"], limit_page_length=0)
	out = {}
	for row in rows:
		out[tally_key(stock_item_name(row.name, row.item_name))] = row
	for row in rows:
		out.setdefault(tally_key(row.name), row)
	return out


def _conversion(item_code, uom, stock_uom):
	"""How many of the item's stock unit one `uom` is, or None where ERPNext does not say."""
	if uom == stock_uom:
		return Decimal("1")
	factor = frappe.db.get_value(
		"UOM Conversion Detail", {"parent": item_code, "parenttype": "Item", "uom": uom}, "conversion_factor"
	)
	return Decimal(str(factor)) if factor else None


def _money(value):
	return Decimal(value).quantize(Decimal("0.01"))


def _returned_invoice(doctype, party, bills, company):
	"""The submitted invoice a credit or debit note is against, where its bills name one; or None.

	Tally names the bill a note settles on the party's line. A bill this
	connector sent is named after the ERPNext invoice; a bill opened by an
	invoice keyed in Tally and approved here is named by Tally's number, and
	the review list knows the invoice that number became.
	"""
	field = "customer" if doctype == "Sales Invoice" else "supplier"
	for bill in bills:
		if (bill.kind or "").strip().lower() != "agst ref" or not bill.name:
			continue
		names = [bill.name]
		names += frappe.get_all(
			DOCTYPE,
			filters={
				"company": company,
				"voucher_number": bill.name,
				"status": APPROVED,
				"erpnext_doctype": doctype,
			},
			pluck="erpnext_document",
		)
		for name in names:
			if name and frappe.db.exists(
				doctype,
				{"name": name, "docstatus": 1, "is_return": 0, "company": company, field: party},
			):
				return name
	return None


def map_invoice(voucher, mapping, company, role):
	"""The invoice a sales, purchase, credit or debit note voucher becomes, and what stops it; (plan, problems).

	The items come from its stock lines. Its ledger lines, less the party and
	less what the stock lines put on the sales or purchase ledger, are its
	taxes and charges: a tax account by its rate on the net total, which is
	how GST must be written in ERPNext, anything else by its amount, and the
	company's round-off account as the rounding. Amounts in the plan are the
	invoice's own way round, so a sale, a purchase and either note all read
	positive; a note's draft is a return, which turns them round again.
	"""
	from tally_erpnext_connector.utils.inbox_masters import _uom_for

	is_return = role in RETURNS
	selling = role in ("sales", "credit_note")
	party_type = "Customer" if selling else "Supplier"
	# Tally's sign of what a sale earns and a purchase costs: credit, debit.
	# A note goes the other way.
	sign = Decimal(1) if selling else Decimal(-1)
	if is_return:
		sign = -sign
	problems = []

	parties = {}
	bills = {}
	totals = {}
	for posting in voucher.postings:
		key = tally_key(posting.ledger)
		found = mapping.get(key) or {}
		if found.get("party"):
			parties.setdefault((found["party_type"], found["party"]), Decimal(0))
			parties[(found["party_type"], found["party"])] += posting.amount
			bills.setdefault((found["party_type"], found["party"]), []).extend(posting.bills)
		else:
			ledger, amount = totals.get(key, (posting.ledger, Decimal(0)))
			totals[key] = (ledger, amount + posting.amount)

	party = None
	against = None
	if not parties:
		problems.append(
			_("It names no {0}; one for cash is entered in ERPNext by hand.").format(_(party_type))
		)
	elif len(parties) > 1:
		problems.append(_("It names more than one party; an invoice is for one."))
	else:
		(found_type, found_party), amount = next(iter(parties.items()))
		if found_type != party_type:
			problems.append(
				_("{0} is a {1} in ERPNext, and a {2} is made out to a {3}.").format(
					found_party, _(found_type), _(MAKES[role]), _(party_type)
				)
			)
		party = found_party
		total = -sign * amount
		if is_return and found_type == party_type:
			against = _returned_invoice(
				MAKES[role], found_party, bills.get((found_type, found_party), []), company
			)

	known = item_map()
	items, net = [], Decimal(0)
	for line in voucher.items:
		value = sign * line.amount
		quantity = abs(line.quantity)
		row = {
			"tally_item": line.item,
			"quantity": str(line.quantity),
			"unit": line.unit,
			"rate": str(line.rate),
			"amount": str(line.amount),
			"ledger": line.ledger,
		}
		items.append(row)
		key = tally_key(line.ledger)
		ledger, amount = totals.get(key, (line.ledger, Decimal(0)))
		totals[key] = (ledger, amount - line.amount)
		net += value
		if value <= 0 or not quantity:
			problems.append(
				_("{0} has a quantity of {1} for {2}, the wrong way round for a {3} voucher.").format(
					line.item, line.quantity, line.amount, voucher.kind
				)
			)
			continue
		item = known.get(tally_key(line.item))
		if not item:
			problems.append(_("Tally stock item {0} matches no ERPNext Item.").format(line.item))
		elif item.disabled:
			problems.append(_("Item {0} is disabled in ERPNext.").format(item.name))
		account = (mapping.get(key) or {}).get("account")
		if not account:
			problems.append(
				_("{0} is put on {1}, which matches no ERPNext account.").format(
					line.item, line.ledger or _("no ledger")
				)
			)
		if not item:
			continue
		uom = _uom_for(line.unit) if line.unit else item.stock_uom
		factor = _conversion(item.name, uom, item.stock_uom) if uom else None
		if not uom:
			problems.append(_("Unit {0} on {1} is not a UOM in ERPNext.").format(line.unit, line.item))
		elif factor is None:
			problems.append(
				_("Item {0} has no conversion from {1} to {2}.").format(item.name, uom, item.stock_uom)
			)
		# The amount is Tally's; the rate is what makes it, so a discount is kept.
		rate = line.rate if line.rate and _money(line.rate * quantity) == _money(value) else value / quantity
		row.update(
			item_code=item.name,
			uom=uom,
			conversion_factor=str(factor or 1),
			qty=str(quantity),
			erp_rate=str(rate),
			value=str(value),
			account=account,
		)

	round_off = frappe.get_cached_value("Company", company, "round_off_account")
	charges, rounding = [], Decimal(0)
	for key, (ledger, remaining) in totals.items():
		if not remaining:
			continue
		value = sign * remaining
		found = mapping.get(key) or {}
		account = found.get("account")
		if not account:
			continue  # named already by the ledger check
		if account == round_off:
			rounding += value
			continue
		charge = {"ledger": ledger, "account": account, "value": str(value)}
		if found.get("account_type") == "Tax" and net:
			charge.update(
				charge_type="On Net Total", rate=str((value / net * 100).quantize(Decimal("0.001")))
			)
		else:
			charge.update(charge_type="Actual")
		charges.append(charge)

	plan = {
		"doctype": MAKES[role],
		"is_return": is_return,
		"return_against": against,
		"party_type": party_type,
		"party": party,
		"items": items,
		"charges": charges,
		"rounding": str(rounding),
		"total": str(_money(total)) if party else "0",
	}
	return plan, problems


def _check(voucher, mapping, company, settings):
	"""The voucher's lines, the invoice it becomes where it is one, and everything that stops it."""
	lines, problems = map_lines(voucher, mapping, company)
	role = _role_of(voucher.kind, settings)
	plan = None
	if role in INVOICE_KINDS and voucher.items:
		plan, more = map_invoice(voucher, mapping, company, role)
		problems += more
	return lines, plan, problems


def _raw_items(voucher):
	return [
		{
			"tally_item": line.item,
			"quantity": str(line.quantity),
			"unit": line.unit,
			"rate": str(line.rate),
			"amount": str(line.amount),
			"ledger": line.ledger,
		}
		for line in voucher.items
	]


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
	lines, plan, problems = _check(voucher, mapping, company, _settings())
	return {
		"voucher_type": voucher.kind,
		"voucher_number": voucher.number,
		"voucher_date": voucher.date,
		"party": voucher.party,
		"narration": voucher.narration,
		"reference": voucher.reference,
		"reference_date": voucher.reference_date,
		"amount": float(_value(voucher)),
		"master_id": voucher.master_id,
		"alter_id": voucher.alter_id,
		"lines": json.dumps(lines, indent=1),
		"items": json.dumps(plan["items"] if plan else _raw_items(voucher), indent=1),
	}, problems


def _unsupported(voucher, settings):
	"""Why a voucher cannot become a draft here, or None when it can."""
	role = _role_of(voucher.kind, settings)
	if role in INVOICE_KINDS:
		if not voucher.items:
			return _(
				"A {0} voucher with no stock items is not one this list can make a {1} of; enter it in ERPNext."
			).format(voucher.kind, _(DRAFT_OF[role]))
		return None
	if voucher.has_stock or voucher.is_invoice:
		return _("It carries stock or is an invoice of a kind this list does not make; enter it in ERPNext.")
	if not role:
		return _("A {0} voucher is not one this list can make a draft of; enter it in ERPNext.").format(
			voucher.kind
		)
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
	"""A draft made from the voucher, mapped afresh. Returns its name; the row says which doctype.

	Mapped again rather than trusting what was stored, because an account,
	party or item may have been added in ERPNext since the voucher was read,
	and a draft built on the old reading would carry the old problem.
	"""
	doc = _open(name)
	settings = _settings()
	lines, plan, problems = _check(_voucher_from(doc), ledger_map(doc.company), doc.company, settings)
	if problems:
		frappe.db.set_value(DOCTYPE, doc.name, "problems", "\n".join(problems))
		frappe.throw("\n".join(problems), title=_("Not ready"))

	if plan:
		doctype, made = plan["doctype"], _make_invoice(doc, plan)
	else:
		doctype, made = "Journal Entry", _make_journal(doc, _role_of(doc.voucher_type, settings), lines)

	_record_as_in_tally(doctype, made, doc)
	doc.db_set(
		{
			"status": APPROVED,
			"erpnext_doctype": doctype,
			"erpnext_document": made,
			"decided_by": frappe.session.user,
			"decided_on": now_datetime(),
			"problems": "",
			"lines": json.dumps(lines, indent=1),
			"items": json.dumps(plan["items"] if plan else json.loads(doc.items or "[]"), indent=1),
		}
	)
	return made


def _remark(doc):
	return "\n".join(
		part
		for part in (doc.narration, _("From Tally: {0} {1}").format(doc.voucher_type, doc.voucher_number))
		if part
	)


def _make_journal(doc, role, lines):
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
	entry.user_remark = _remark(doc)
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
	return entry.name


def _make_invoice(doc, plan):
	"""The draft invoice, kept only if ERPNext's total for it is Tally's.

	Stock is not moved by it: the invoice books the money, as Tally's did,
	and the goods move in ERPNext the way they always do there.

	A credit or debit note is a return: its quantities and any charge by
	amount are negative, as ERPNext keeps them, and so is its total. Against
	an invoice ERPNext has, it lowers that invoice's outstanding, or keeps its
	own where that is already less than the note.
	"""
	sales = plan["doctype"] == "Sales Invoice"
	is_return = bool(plan.get("is_return"))
	way = -1 if is_return else 1
	invoice = frappe.new_doc(plan["doctype"])
	invoice.company = doc.company
	invoice.set_posting_time = 1
	invoice.posting_date = doc.voucher_date
	invoice.due_date = doc.voucher_date
	invoice.update_stock = 0
	invoice.ignore_pricing_rule = 1
	rounded = bool(Decimal(plan["rounding"]))
	invoice.disable_rounded_total = 0 if rounded else 1
	invoice.remarks = _remark(doc)
	if is_return:
		invoice.is_return = 1
		invoice.return_against = plan.get("return_against")
	if sales:
		invoice.customer = plan["party"]
	else:
		invoice.supplier = plan["party"]
		invoice.bill_no = (doc.reference or doc.voucher_number or "")[:140]
		invoice.bill_date = doc.reference_date or doc.voucher_date
	for item in plan["items"]:
		rate = float(Decimal(item["erp_rate"]))
		invoice.append(
			"items",
			{
				"item_code": item["item_code"],
				"qty": way * float(Decimal(item["qty"])),
				"uom": item["uom"],
				"conversion_factor": float(Decimal(item["conversion_factor"])),
				"price_list_rate": rate,
				"rate": rate,
				("income_account" if sales else "expense_account"): item["account"],
			},
		)
	for charge in plan["charges"]:
		row = {
			"charge_type": charge["charge_type"],
			"account_head": charge["account"],
			"description": charge["ledger"],
		}
		if charge["charge_type"] == "Actual":
			row["tax_amount"] = way * float(Decimal(charge["value"]))
		else:
			row["rate"] = float(Decimal(charge["rate"]))
		if not sales:
			row.update(category="Total", add_deduct_tax="Add")
		invoice.append("taxes", row)

	frappe.db.savepoint("tally_invoice")
	invoice.insert()
	got = way * _money(str(invoice.rounded_total if rounded else invoice.grand_total))
	if got != Decimal(plan["total"]):
		frappe.db.rollback(save_point="tally_invoice")
		problem = _(
			"ERPNext works this invoice out at {0} and Tally has {1}. Check the items' tax templates and the taxes, then try again."
		).format(got, plan["total"])
		frappe.db.set_value(DOCTYPE, doc.name, "problems", problem)
		frappe.throw(problem, title=_("Not the same total"))
	return invoice.name


def _voucher_from(doc):
	"""The voucher as it was read, rebuilt from the row, so it can be mapped afresh."""
	from tally_erpnext_connector.tally.books import BillRef, TallyItemLine, TallyPosting, TallyVoucher

	return TallyVoucher(
		guid=doc.guid,
		kind=doc.voucher_type,
		date=getdate(doc.voucher_date),
		number=doc.voucher_number,
		reference=doc.reference or "",
		items=[
			TallyItemLine(
				item=line["tally_item"],
				quantity=Decimal(line["quantity"]),
				unit=line.get("unit") or "",
				rate=Decimal(line.get("rate") or 0),
				amount=Decimal(line["amount"]),
				ledger=line.get("ledger") or "",
			)
			for line in json.loads(doc.get("items") or "[]")
		],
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
	settings = _settings()
	ready = 0
	for name in frappe.get_all(DOCTYPE, filters={"company": company, "status": WAITING}, pluck="name"):
		doc = frappe.get_doc(DOCTYPE, name)
		voucher = _voucher_from(doc)
		lines, plan, problems = _check(voucher, mapping, company, settings)
		if doc.problems and not problems:
			ready += 1
		frappe.db.set_value(
			DOCTYPE,
			name,
			{
				"problems": "\n".join(problems),
				"lines": json.dumps(lines, indent=1),
				"items": json.dumps(plan["items"] if plan else _raw_items(voucher), indent=1),
			},
		)
	settle_waiting(company)
	return ready


def _record_as_in_tally(doctype, made, doc):
	"""Put the draft on the sync ledger as already in Tally, so it is never sent there."""
	from tally_erpnext_connector.utils.sync_ledger import EXISTING, note_attempt, note_outcome

	record = note_attempt(
		doctype,
		made,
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
