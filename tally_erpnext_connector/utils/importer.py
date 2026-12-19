"""
Writing a Tally company into ERPNext: the chart, the parties, the balances.

The plan in `tally/plan.py` decides everything; this does it, and does nothing
the plan did not say. That split is what makes the dry run trustworthy - the
screen somebody approves is built from the same object the importer follows.

Three decisions are worth stating here rather than leaving to be read out of the
code.

**Only an empty company.** A company that already has ledger entries is one
where these balances would be added to somebody else's, and no import should be
the thing that discovers that. The refusal is checked before the first write.

**Profit and loss does not become an opening balance.** A cutover carries the
balance sheet; the income and expense of the year that ended is history, and its
net belongs in reserves. So the two sides are told apart and the net is posted
once, to an equity account named after Tally's own, with the figure reported
rather than folded in quietly.

**Parties are parties, not accounts.** Tally keeps a ledger per customer;
ERPNext keeps one receivable account and names the party on the posting, which
is what makes its ageing and statements work. So a ledger under Sundry Debtors
becomes a Customer and its balance a posting with that Customer on it.
"""

from __future__ import annotations

from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import flt, getdate, validate_email_address

from tally_erpnext_connector.tally.plan import erp_key

# How many rows go in one opening Journal Entry, balancing row included.
#
# The ceiling is ERPNext's, not ours: `Journal Entry.submit` hands anything
# over a hundred rows to a background worker instead of posting it. On a bench
# with the scheduler paused that worker never runs, so the import reports
# fourteen entries made and the ledgers stay empty - which is exactly what the
# first end-to-end run did. Ninety-nine rows plus the balancing row is a
# hundred, and a hundred submits in the request.
OPENING_CHUNK = 99

# What Tally calls the ledger its own profit and loss lands in.
PROFIT_AND_LOSS = "Profit & Loss A/c"

GST_CATEGORY = {
	"regular": "Registered Regular",
	"composition": "Registered Composition",
	"unregistered/consumer": "Unregistered",
	"unregistered": "Unregistered",
	"consumer": "Unregistered",
	"unknown": "Unregistered",
}


def default_group(doctype, settings_doctype, field):
	"""The group a new record goes in: the one ERPNext's own settings name, or the first that is not a group.

	`All Customer Groups` and `All Supplier Groups` are the roots of their
	trees, and ERPNext refuses to put a customer or a supplier in a node that
	has children. Naming them sent every new party in a file to that refusal,
	which stopped the import at the first one.
	"""
	named = frappe.db.get_single_value(settings_doctype, field)
	if named and not frappe.db.get_value(doctype, named, "is_group"):
		return named
	return frappe.db.get_value(doctype, {"is_group": 0}, "name", order_by="lft asc")


def company_is_empty(company):
	"""Whether this company has any accounting history of its own yet."""
	return not frappe.db.exists("GL Entry", {"company": company, "is_cancelled": 0})


def readiness(company, as_on, plan):
	"""What this company needs before the plan can be carried out, as findings.

	Asked before anything is written, because each of these otherwise
	surfaces as a refusal half way through: a chart made and the parties not,
	or the parties made and the balances not.
	"""
	from tally_erpnext_connector.tally.plan import BLOCKING, WARNING, Finding

	out = []

	def say(severity, check, detail):
		out.append(Finding(severity, check, company or "the company", detail))

	if not company or not frappe.db.exists("Company", company):
		say(BLOCKING, "company", "choose the ERPNext company the books are moving into")
		return out
	if not company_is_empty(company):
		say(
			BLOCKING,
			"company",
			"this company already has entries in its ledger, and these balances would be added to them",
		)
	if not as_on:
		say(BLOCKING, "date", "choose the date the balances are as on")
		return out
	as_on = getdate(as_on)

	from erpnext.accounts.utils import get_fiscal_year

	if not get_fiscal_year(as_on, company=company, raise_on_missing=False, boolean=True):
		say(BLOCKING, "fiscal year", f"no fiscal year of this company covers {as_on}")
	frozen = frappe.db.get_value("Company", company, "accounts_frozen_till_date")
	if frozen and as_on <= getdate(frozen):
		say(
			BLOCKING,
			"frozen",
			f"this company's accounts are frozen up to {frozen}, so nothing can post on {as_on}",
		)
	if plan.last_date and as_on < plan.last_date:
		say(
			BLOCKING,
			"date",
			f"the day book runs to {plan.last_date}, so balances as on {as_on} cannot include it; "
			"choose its last day or later",
		)
	if plan.closing() and not _temporary_account(company):
		say(
			BLOCKING,
			"temporary opening",
			"this company has no Temporary Opening account to balance the entries through",
		)

	kinds = {p.kind for p in plan.parties}
	for kind, doctype, settings in (
		("Customer", "Customer Group", "Selling Settings"),
		("Supplier", "Supplier Group", "Buying Settings"),
	):
		if kind in kinds and not default_group(doctype, settings, frappe.scrub(doctype)):
			say(
				BLOCKING, "groups", f"there is no {doctype.lower()} that is not a group to put new parties in"
			)
	owing = {plan.party_kind[n] for n in plan.closing() if n in plan.party_kind}
	for kind in owing:
		if not _party_account(company, kind):
			what = "receivable" if kind == "Customer" else "payable"
			say(
				BLOCKING,
				"party account",
				f"this company has no {what} account for the balances of its parties",
			)
	if not frappe.db.get_value("Company", company, "default_receivable_account") and "Customer" in owing:
		say(
			WARNING,
			"party account",
			"no default receivable account is set, so the first receivable account is used",
		)
	if not frappe.db.get_value("Company", company, "default_payable_account") and "Supplier" in owing:
		say(
			WARNING,
			"party account",
			"no default payable account is set, so the first payable account is used",
		)
	return out


def _roots(company):
	rows = frappe.get_all(
		"Account",
		filters={"company": company, "parent_account": ("in", ["", None])},
		fields=["name", "root_type"],
	)
	return {r.root_type: r.name for r in rows}


def _existing(company):
	rows = frappe.get_all(
		"Account", filters={"company": company}, fields=["name", "account_name", "is_group"]
	)
	return {erp_key(r.account_name): r for r in rows}


def _promote_to_group(name):
	"""Make an existing leaf account a group, so Tally's children can hang off it.

	ERPNext's own default chart carries several names Tally uses for groups -
	`Unsecured Loans` is a leaf there and a group with four ledgers under it in
	a real Tally company. Reusing the account and then parenting to it is
	refused by ERPNext ("Parent account ... can not be a ledger"), so it is
	converted first. Only ever in an empty company, so there is no posting to
	invalidate; the account type goes with the conversion because ERPNext
	refuses a typed account as a group, and a group's type is inherited by its
	children anyway.
	"""
	doc = frappe.get_doc("Account", name)
	if doc.is_group:
		return
	doc.is_group = 1
	doc.account_type = None
	doc.flags.ignore_permissions = True
	doc.save()


def ensure_chart(company, plan, tick=None, created=None):
	"""Every Tally group and ledger as an ERPNext account. Returns the mapping.

	An account of the same name already in the company is used rather than a
	second one made beside it, so running this twice changes nothing.
	"""
	roots = _roots(company)
	have = _existing(company)
	mapping, made = {}, 0

	for entry in plan.accounts:
		if tick:
			tick()
		found = have.get(erp_key(entry.account_name))
		if found:
			if entry.is_group and not found.is_group:
				_promote_to_group(found.name)
				found.is_group = 1
			mapping[entry.name] = found.name
			continue

		parent = mapping.get(entry.parent) or (
			have[erp_key(entry.parent)].name if erp_key(entry.parent) in have else None
		)
		if not parent:
			parent = roots.get(entry.root_type) or roots.get("Liability")
		elif not frappe.db.get_value("Account", parent, "is_group"):
			# A plan entry whose parent the plan itself never declared a group:
			# the same promotion, reached from the child rather than the parent.
			_promote_to_group(parent)

		doc = frappe.new_doc("Account")
		doc.account_name = entry.account_name.strip()
		doc.company = company
		doc.parent_account = parent
		doc.is_group = 1 if entry.is_group else 0
		doc.root_type = entry.root_type
		# A group carries the type so its children inherit it; a leaf that
		# Tally never typed is left untyped rather than guessed at.
		if entry.account_type:
			doc.account_type = entry.account_type
		doc.flags.ignore_permissions = True
		doc.flags.ignore_mandatory = True
		doc.insert()
		have[erp_key(doc.account_name)] = frappe._dict(
			{"name": doc.name, "account_name": doc.account_name, "is_group": doc.is_group}
		)
		mapping[entry.name] = doc.name
		made += 1
		if created is not None:
			created.append(("Account", doc.name))

	return mapping, made


def _address_for(party_kind, party, plan_party, company):
	if not (plan_party.address or plan_party.gstin or plan_party.state):
		return
	doc = frappe.new_doc("Address")
	doc.address_title = party[:100]
	doc.address_type = "Billing"
	lines = list(plan_party.address) or [plan_party.state or "-"]
	doc.address_line1 = lines[0][:240]
	if len(lines) > 1:
		doc.address_line2 = " ".join(lines[1:])[:240]
	doc.city = (lines[-1] if len(lines) > 1 else plan_party.state or "")[:100]
	doc.state = plan_party.state
	doc.country = plan_party.country or "India"
	doc.pincode = plan_party.pincode
	if plan_party.gstin and frappe.get_meta("Address").has_field("gstin"):
		doc.gstin = plan_party.gstin
	doc.append("links", {"link_doctype": party_kind, "link_name": party})
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.insert()
	return doc.name


def ensure_parties(plan, company, with_addresses=True, tick=None, commit_every=200, created=None):
	"""Every Tally party ledger as a Customer or a Supplier.

	Returns what was made and, beside it, what each Tally ledger is called in
	ERPNext - which is not always the same string. A Customer is named by a
	primary key on a case-insensitive collation, so Tally's `NORTHGATE
	SUPPLIES` reuses an existing `Northgate Supplies` rather
	than making a second one, and ERPNext appends a number where a name is
	taken. Everything downstream names the party by this mapping, because
	reconciling against the Tally spelling reads as a balance that never
	arrived when it is sitting there under the other one.
	"""
	made = {"Customer": 0, "Supplier": 0}
	mapping = {}
	seen = 0
	gst_field = frappe.get_meta("Customer").has_field("gst_category")
	groups = {
		"Customer": default_group("Customer Group", "Selling Settings", "customer_group"),
		"Supplier": default_group("Supplier Group", "Buying Settings", "supplier_group"),
	}
	territory = frappe.db.get_single_value("Selling Settings", "territory") or "All Territories"

	for party in plan.parties:
		seen += 1
		if tick:
			tick()
		name = party.name.strip()
		found = frappe.db.exists(party.kind, name)
		if found:
			mapping[party.name] = found
			continue
		doc = frappe.new_doc(party.kind)
		if party.kind == "Customer":
			doc.customer_name = name
			doc.customer_type = "Company"
			doc.customer_group = groups["Customer"]
			doc.territory = territory
		else:
			doc.supplier_name = name
			doc.supplier_group = groups["Supplier"]
		if gst_field:
			doc.gst_category = _gst_category(party)
		if party.gstin and doc.meta.has_field("gstin"):
			# Set on the party as well as its address. Without it, India
			# Compliance reads a registered party as unregistered and resets
			# the category it was given.
			doc.gstin = party.gstin
		if party.pan and doc.meta.has_field("pan"):
			doc.pan = party.pan
		email = validate_email_address(party.email or "")
		if email:
			doc.email_id = email.split(",")[0].strip()
		if party.phone:
			doc.mobile_no = party.phone[:140]
		doc.flags.ignore_permissions = True
		doc.flags.ignore_mandatory = True
		doc.insert()
		made[party.kind] += 1
		mapping[party.name] = doc.name
		if created is not None:
			created.append((party.kind, doc.name))
		if with_addresses:
			try:
				address = _address_for(party.kind, doc.name, party, company)
				if address and created is not None:
					created.append(("Address", address))
			except Exception:
				# An address nobody can parse is not a reason to lose the party.
				frappe.log_error(frappe.get_traceback(), "Tally ERPNext Connector: party address")
		if commit_every and seen % commit_every == 0:
			frappe.db.commit()  # nosemgrep: frappe-manual-commit - a long import commits in batches

	return made, mapping


def _gst_category(party):
	"""The GST category a party is imported with.

	Registered only with a GSTIN that is one: India Compliance refuses a
	registered party without it, and a GSTIN the plan left off for being wrong
	leaves a party that is, as far as anybody can show, unregistered.
	"""
	if not party.gstin:
		abroad = party.country and party.country.strip().casefold() != "india"
		return "Overseas" if abroad else "Unregistered"
	named = GST_CATEGORY.get((party.registration or "").strip().lower())
	# A GSTIN that checks out outranks a registration type that says there is
	# none: the number is what the GST network issued.
	return named if named and named != "Unregistered" else "Registered Regular"


def _party_account(company, kind):
	field = "default_receivable_account" if kind == "Customer" else "default_payable_account"
	account = frappe.db.get_value("Company", company, field)
	if account:
		return account
	want = "Receivable" if kind == "Customer" else "Payable"
	return frappe.db.get_value("Account", {"company": company, "account_type": want, "is_group": 0}, "name")


def _equity_account(company, accounts, plan):
	"""Where the period's profit or loss lands."""
	if PROFIT_AND_LOSS in accounts:
		return accounts[PROFIT_AND_LOSS]
	roots = _roots(company)
	existing = frappe.db.get_value("Account", {"company": company, "account_name": PROFIT_AND_LOSS}, "name")
	if existing:
		return existing
	doc = frappe.new_doc("Account")
	doc.account_name = PROFIT_AND_LOSS
	doc.company = company
	doc.parent_account = roots.get("Equity") or roots.get("Liability")
	doc.root_type = "Equity"
	doc.flags.ignore_permissions = True
	doc.insert()
	return doc.name


def _temporary_account(company):
	return frappe.db.get_value(
		"Account", {"company": company, "account_type": "Temporary", "is_group": 0}, "name"
	)


def opening_rows(company, plan, accounts, parties=None):
	"""The opening posting for every balance, ERPNext's debits and credits.

	Tally's sign is kept until here and converted once: negative is a debit.
	Income and expense do not appear; their net is one row of its own.
	"""
	rows, profit_and_loss = [], Decimal("0")
	parties = parties or {}
	root_of = {a.name: a.root_type for a in plan.accounts}

	for name, balance in sorted(plan.closing().items()):
		kind = plan.party_kind.get(name)
		if kind:
			account = _party_account(company, kind)
			rows.append(
				{
					"account": account,
					"party_type": kind,
					"party": parties.get(name, name.strip()),
					"amount": balance,
				}
			)
			continue
		if root_of.get(name) in ("Income", "Expense"):
			profit_and_loss += balance
			continue
		account = accounts.get(name)
		if not account:
			continue
		rows.append({"account": account, "amount": balance})

	if profit_and_loss:
		rows.append(
			{
				"account": _equity_account(company, accounts, plan),
				"amount": profit_and_loss,
				"profit_and_loss": True,
			}
		)
	return rows


def load_opening(company, plan, as_on, accounts, parties=None, tick=None, commit=True):
	"""The balances, as submitted opening Journal Entries.

	Split into entries of `OPENING_CHUNK` rows, each balanced through Temporary
	Opening. Across all of them those balancing rows total nought when the
	company's own trial balance does, so Temporary Opening is left at nil and
	every other account holds exactly what Tally said. When Tally's opening
	balances disagree, which it allows, the difference is what Temporary
	Opening is left holding, and `residual` says how much.
	"""
	rows = opening_rows(company, plan, accounts, parties)
	temporary = _temporary_account(company)
	if not temporary:
		frappe.throw(
			_(
				"This company has no Temporary Opening account, which is "
				"where each batch of opening balances is balanced through."
			)
		)

	made, profit = [], Decimal("0")
	for start in range(0, len(rows), OPENING_CHUNK):
		chunk = rows[start : start + OPENING_CHUNK]
		entry = frappe.new_doc("Journal Entry")
		entry.voucher_type = "Opening Entry"
		entry.is_opening = "Yes"
		entry.company = company
		entry.posting_date = as_on
		entry.user_remark = (
			f"Opening balances from Tally, {start // OPENING_CHUNK + 1} of "
			f"{(len(rows) - 1) // OPENING_CHUNK + 1}"
		)
		# What the rows actually carry once rounded to the currency, rather
		# than the exact sum: the balancing row has to offset what was posted,
		# and a hundredth lost on each of ninety-nine rows is a hundredth
		# ERPNext will refuse the whole entry over.
		posted = Decimal("0")
		for row in chunk:
			amount = Decimal(str(row["amount"]))
			if row.get("profit_and_loss"):
				profit = amount
			value = Decimal(str(flt(abs(amount), 2)))
			line = {"account": row["account"]}
			if amount < 0:
				line["debit_in_account_currency"] = float(value)
				posted -= value
			else:
				line["credit_in_account_currency"] = float(value)
				posted += value
			if row.get("party"):
				line["party_type"] = row["party_type"]
				line["party"] = row["party"]
			entry.append("accounts", line)
			if tick:
				tick()
		if posted:
			# The rows net to a credit, so the row that balances them is a
			# debit, and the other way about.
			entry.append(
				"accounts",
				{
					"account": temporary,
					"debit_in_account_currency": float(posted) if posted > 0 else 0,
					"credit_in_account_currency": float(-posted) if posted < 0 else 0,
				},
			)
		entry.flags.ignore_permissions = True
		entry.insert()
		entry.submit()
		if entry.docstatus != 1:
			# ERPNext queued it rather than posting it, so the balances are not
			# in the ledgers whatever this function would otherwise report.
			# Better to stop here than to hand back a count that means nothing.
			frappe.throw(
				_(
					"Opening entry {0} was queued for a background worker "
					"rather than posted, so its {1} balances are not in "
					"the ledgers. That happens above a hundred rows an entry."
				).format(entry.name, len(chunk))
			)
		made.append(entry.name)
		if commit:
			frappe.db.commit()  # nosemgrep: frappe-manual-commit - a long import commits in batches

	from frappe.query_builder.functions import Sum

	gl = frappe.qb.DocType("GL Entry")
	residual = (
		frappe.qb.from_(gl)
		.select(Sum(gl.credit) - Sum(gl.debit))
		.where((gl.company == company) & (gl.account == temporary) & (gl.is_cancelled == 0))
	).run()[0][0]
	return {
		"entries": made,
		"rows": len(rows),
		"profit_and_loss": profit,
		"temporary": temporary,
		"residual": Decimal(str(residual or 0)),
	}


def reconcile(company, plan, as_on, accounts, parties=None, profit_and_loss=Decimal("0")):
	"""ERPNext's balances against Tally's, one ledger at a time.

	The proof the import worked, rather than the claim. Party balances are
	compared per party, because that is where ERPNext keeps them.

	One account is expected to differ and it is not a fault. Tally keeps the
	result brought forward in `Profit & Loss A/c` and works the current
	period's out live from the income and expense ledgers; ERPNext has been
	given the net as a posting, so that account holds both figures. So what is
	checked there is Tally's own balance plus the net that was posted.
	"""
	wanted, mismatches = plan.closing(), []
	parties = parties or {}
	if profit_and_loss:
		equity = _equity_account(company, accounts, plan)
		for name, mapped in accounts.items():
			if mapped == equity:
				wanted[name] = wanted.get(name, Decimal("0")) + profit_and_loss
				break
		else:
			wanted[equity] = profit_and_loss
	from frappe.query_builder.functions import Sum

	gl = frappe.qb.DocType("GL Entry")
	rows = (
		frappe.qb.from_(gl)
		.select(gl.account, gl.party_type, gl.party, (Sum(gl.credit) - Sum(gl.debit)).as_("balance"))
		.where((gl.company == company) & (gl.is_cancelled == 0) & (gl.posting_date <= as_on))
		.groupby(gl.account, gl.party_type, gl.party)
	).run(as_dict=True)

	got = {}
	for row in rows:
		key = row.party if row.party else row.account
		got[key] = got.get(key, Decimal("0")) + Decimal(str(row.balance or 0))

	root_of = {a.name: a.root_type for a in plan.accounts}

	for name, balance in wanted.items():
		if root_of.get(name) in ("Income", "Expense"):
			# Netted into reserves at a cutover, so there is no ledger of its
			# own to compare; the net is checked separately below.
			continue
		if plan.party_kind.get(name):
			found = got.get(parties.get(name, name.strip()))
		else:
			found = got.get(accounts.get(name, name))
		found = Decimal(str(found if found is not None else 0))
		if abs(found - balance) > Decimal("0.01"):
			mismatches.append(
				{
					"ledger": name,
					"tally": str(balance),
					"erpnext": str(found),
					"difference": str(found - balance),
				}
			)
	return mismatches
