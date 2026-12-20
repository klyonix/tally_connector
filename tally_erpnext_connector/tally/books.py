"""
A Tally company's books, read out of its own export.

The other direction from `extract`: this reads what Tally wrote rather than
writing what Tally reads. It produces plain records and nothing else - no
frappe, no ERPNext vocabulary - so the mapping in `plan.py` can be argued with
and tested against a fixture with no site at all.

Two things here come from a real export rather than from documentation.

**A group says its own nature**, in `ISREVENUE` and `ISDEEMEDPOSITIVE`. Revenue
and deemed-positive is an expense, revenue and not is an income, and on the
balance sheet deemed-positive is an asset and not is a liability. Every one of
the fifteen primary groups in a real company agrees, so a group somebody
invented is classified as correctly as a reserved one and nothing is guessed.

**A voucher can be in the file and not in the books.** Tally exports cancelled
and optional vouchers with everything else, and neither posts. Importing them
would put entries in ERPNext that the company's own trial balance does not have.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field, fields
from decimal import Decimal, InvalidOperation

from tally_erpnext_connector.tally.amounts import base_amount
from tally_erpnext_connector.tally.extract_rules import tally_key
from tally_erpnext_connector.tally.stream import iter_elements, open_export

ASSET, LIABILITY, EQUITY, INCOME, EXPENSE = ("Asset", "Liability", "Equity", "Income", "Expense")

# Tally keeps capital on the liabilities side; ERPNext gives it a root of its
# own. The only primary group whose nature its own flags do not express.
EQUITY_GROUPS = frozenset({"capital account"})

# What Tally writes as the parent of a primary group. It is not a group of its
# own, and reading it as one put every primary group under a parent "not in
# the file".
TOP = tally_key("Primary")

# The inventory lists a voucher can carry its stock lines in. Invoices write
# the first; a stock journal writes the last two, one for each side.
INVENTORY_LISTS = (
	"ALLINVENTORYENTRIES.LIST",
	"INVENTORYENTRIES.LIST",
	"INVENTORYENTRIESIN.LIST",
	"INVENTORYENTRIESOUT.LIST",
)


def _text(el, tag, default=""):
	value = el.findtext(tag)
	return (value or default).strip()


def _yes(el, tag):
	return _text(el, tag).lower() == "yes"


def _amount(raw) -> Decimal:
	"""A Tally amount in the company's currency. Negative is a debit, which is Tally's own convention.

	A ledger kept in a foreign currency writes both figures, `-$8500.00 @ ₹ 83/$
	= -₹ 705500.00`, and the one after the `=` is the one its books carry. That
	used to be read as nothing at all, so the opening balance of every foreign
	currency ledger was lost without a word.
	"""
	value = base_amount(raw)
	return Decimal("0") if value is None else value


def _int(raw) -> int:
	try:
		return int((raw or "0").strip() or 0)
	except ValueError:
		return 0


def _date(raw):
	raw = (raw or "").strip()
	try:
		return datetime.date(int(raw[0:4]), int(raw[4:6]), int(raw[6:8]))
	except (ValueError, IndexError):
		return None


@dataclass
class TallyGroup:
	name: str
	parent: str = ""
	revenue: bool = False
	deemed_positive: bool = False
	# The name Tally gave the group, kept when somebody renames it: `Duties &
	# Taxes` renamed `GST Dues` still says `Duties & Taxes` here.
	reserved: str = ""

	@property
	def identity(self) -> str:
		"""What the group is, which survives a rename; its name when Tally does not say."""
		return self.reserved or self.name

	@property
	def nature(self) -> str:
		if self.identity.strip().lower() in EQUITY_GROUPS:
			return EQUITY
		if self.revenue:
			return EXPENSE if self.deemed_positive else INCOME
		return ASSET if self.deemed_positive else LIABILITY


@dataclass
class TallyLedger:
	name: str
	parent: str = ""
	opening: Decimal = Decimal("0")
	bill_wise: bool = False
	gstin: str = ""
	registration: str = ""
	state: str = ""
	country: str = ""
	pincode: str = ""
	address: list[str] = field(default_factory=list)
	mailing_name: str = ""
	pan: str = ""
	email: str = ""
	phone: str = ""
	tax_type: str = ""
	duty_head: str = ""
	guid: str = ""
	master_id: str = ""
	alter_id: int = 0


@dataclass
class BillRef:
	name: str
	kind: str
	amount: Decimal


@dataclass
class TallyPosting:
	ledger: str
	amount: Decimal
	is_party: bool = False
	bills: list[BillRef] = field(default_factory=list)
	cost_centres: list[tuple[str, Decimal]] = field(default_factory=list)
	cleared_on: datetime.date | None = None
	instrument: str = ""

	@property
	def is_debit(self) -> bool:
		return self.amount < 0


@dataclass
class TallyItemLine:
	item: str
	quantity: Decimal
	unit: str
	rate: Decimal
	amount: Decimal
	ledger: str = ""
	godown: str = ""
	hsn: str = ""


@dataclass
class TallyVoucher:
	guid: str
	kind: str
	date: datetime.date | None
	number: str = ""
	reference: str = ""
	reference_date: datetime.date | None = None
	narration: str = ""
	party: str = ""
	is_invoice: bool = False
	postings: list[TallyPosting] = field(default_factory=list)
	items: list[TallyItemLine] = field(default_factory=list)
	# Tally's own identity for the voucher: the master id never changes, the
	# alter id moves on every change, and the remote id is whatever the
	# voucher was imported with.
	master_id: str = ""
	alter_id: int = 0
	remote_id: str = ""
	cancelled: bool = False
	optional: bool = False
	# Stock lines anywhere on it, in whichever list Tally put them.
	has_stock: bool = False

	def total(self) -> Decimal:
		return sum((p.amount for p in self.postings), Decimal("0"))

	def balances(self) -> bool:
		return self.total() == 0


def _latest(el, tag):
	"""The newest entry of one of Tally's dated lists, or None.

	Tally keeps a party's GST registration and mailing details as a list of
	dated revisions and writes them oldest first, so the last is the one in
	force. Reading the first is reading the address the party moved from.
	"""
	found = el.findall(tag)
	return found[-1] if found else None


def _address_lines(el, mailing):
	"""A party's address, one line each.

	TallyPrime writes it inside the mailing details and older releases on the
	ledger itself. Reading every `ADDRESS` under the ledger ran the addresses
	of every revision and every extra address together.
	"""
	for holder in (mailing, el):
		if holder is None:
			continue
		lines = [
			a.text.strip()
			for listed in holder.findall("ADDRESS.LIST")
			for a in listed.findall("ADDRESS")
			if (a.text or "").strip()
		]
		if lines:
			return lines
	return [a.text.strip() for a in el.iter("ADDRESS") if (a.text or "").strip()]


def _merge(kept, more):
	"""One record from two copies of a master, preferring what is filled in.

	Tally writes a master again wherever another one refers to it, and a later
	copy can be thinner than the first. Letting the last copy win lost the
	GSTIN or the address the first one carried.
	"""
	for f in fields(kept):
		if not getattr(kept, f.name) and getattr(more, f.name):
			setattr(kept, f.name, getattr(more, f.name))
	return kept


def read_groups_and_ledgers(source):
	"""Every group and ledger in a masters export, in the order Tally wrote."""
	groups: dict[str, TallyGroup] = {}
	ledgers: dict[str, TallyLedger] = {}
	stream = open_export(source)
	for el in iter_elements(stream, ("GROUP", "LEDGER")):
		name = (el.get("NAME") or _text(el, "NAME")).strip()
		if not name:
			continue
		parent = _text(el, "PARENT")
		if tally_key(parent) == TOP:
			parent = ""
		if el.tag == "GROUP":
			group = TallyGroup(
				name=name,
				parent=parent,
				revenue=_yes(el, "ISREVENUE"),
				deemed_positive=_yes(el, "ISDEEMEDPOSITIVE"),
				# An attribute in a masters export, an element in a collection.
				reserved=(el.get("RESERVEDNAME") or _text(el, "RESERVEDNAME")).strip(),
			)
			groups[name] = _merge(groups[name], group) if name in groups else group
			continue
		gst = _latest(el, "LEDGSTREGDETAILS.LIST")
		mailing = _latest(el, "LEDMAILINGDETAILS.LIST")
		ledger = TallyLedger(
			name=name,
			parent=parent,
			opening=_amount(el.findtext("OPENINGBALANCE")),
			bill_wise=_yes(el, "ISBILLWISEON"),
			gstin=(_text(gst, "GSTIN") if gst is not None else "") or _text(el, "PARTYGSTIN"),
			registration=(_text(gst, "GSTREGISTRATIONTYPE") if gst is not None else "")
			or _text(el, "GSTREGISTRATIONTYPE"),
			state=(_text(mailing, "STATE") if mailing is not None else "")
			or (_text(gst, "PLACEOFSUPPLY") if gst is not None else "")
			or _text(el, "LEDSTATENAME")
			or _text(el, "PRIORSTATENAME"),
			country=(_text(mailing, "COUNTRY") if mailing is not None else "")
			or _text(el, "COUNTRYOFRESIDENCE"),
			pincode=(_text(mailing, "PINCODE") if mailing is not None else "") or _text(el, "PINCODE"),
			address=_address_lines(el, mailing),
			mailing_name=(_text(mailing, "MAILINGNAME") if mailing is not None else "")
			or _text(el, "MAILINGNAME"),
			pan=_text(el, "INCOMETAXNUMBER"),
			email=_text(el, "EMAIL"),
			phone=_text(el, "LEDGERMOBILE") or _text(el, "LEDGERPHONE"),
			tax_type=_text(el, "TAXTYPE"),
			duty_head=_text(el, "GSTDUTYHEAD"),
			guid=_text(el, "GUID"),
			master_id=_text(el, "MASTERID"),
			alter_id=_int(_text(el, "ALTERID")),
		)
		ledgers[name] = _merge(ledgers[name], ledger) if name in ledgers else ledger
	return groups, ledgers, stream.removed


@dataclass
class TallyStockItem:
	name: str
	parent: str = ""
	unit: str = ""
	description: str = ""
	hsn: str = ""
	guid: str = ""
	master_id: str = ""
	alter_id: int = 0


def read_stock_items(source):
	"""Every stock item in an export or a collection, by name."""
	items = {}
	stream = open_export(source)
	for el in iter_elements(stream, ("STOCKITEM",)):
		name = (el.get("NAME") or _text(el, "NAME")).strip()
		if not name:
			continue
		parent = _text(el, "PARENT")
		items[name] = TallyStockItem(
			name=name,
			parent="" if tally_key(parent) == TOP else parent,
			unit=_text(el, "BASEUNITS"),
			description=_text(el, "DESCRIPTION"),
			# TallyPrime keeps it in its own dated list, Tally.ERP 9 among the
			# GST details, and either may be written flat on the item.
			hsn=_text(_latest(el, "HSNDETAILS.LIST"), "HSNCODE")
			if el.find("HSNDETAILS.LIST") is not None
			else (
				_text(_latest(el, "GSTDETAILS.LIST"), "HSNCODE")
				if el.find("GSTDETAILS.LIST") is not None
				else ""
			)
			or _text(el, "HSNCODE"),
			guid=_text(el, "GUID"),
			master_id=_text(el, "MASTERID"),
			alter_id=_int(_text(el, "ALTERID")),
		)
	return items


def source_company(source) -> str:
	"""The Tally company an export was taken from, as Tally names it; blank when it does not say.

	A masters export names it in its company block, a day book in the request
	it answers. Shown before an import so a file from the wrong company is
	seen for what it is before anything is written.
	"""
	stream = open_export(source)
	for el in iter_elements(stream, ("REMOTECMPNAME", "SVCURRENTCOMPANY")):
		name = (el.text or "").strip()
		if name:
			return name
	return ""


def _postings(voucher):
	"""Every ledger posting on a voucher, from either list Tally uses.

	An invoice writes `LEDGERENTRIES.LIST` and an accounting voucher
	`ALLLEDGERENTRIES.LIST`; a stock line's own allocation is a posting too.
	On an item invoice the sales or purchase ledger is posted **only** there,
	inside the stock line, and reading the two lists alone left every such
	invoice out of balance by its whole value.
	"""
	ledgers, allocations = [], []
	for el in voucher.iter("LEDGERENTRIES.LIST", "ALLLEDGERENTRIES.LIST", "ACCOUNTINGALLOCATIONS.LIST"):
		ledger = _text(el, "LEDGERNAME")
		if not ledger:
			continue
		into = allocations if el.tag == "ACCOUNTINGALLOCATIONS.LIST" else ledgers
		bills = [
			BillRef(name=_text(b, "NAME"), kind=_text(b, "BILLTYPE"), amount=_amount(b.findtext("AMOUNT")))
			for b in el.findall("BILLALLOCATIONS.LIST")
			if _text(b, "NAME")
		]
		centres = [
			(_text(c, "NAME"), _amount(c.findtext("AMOUNT")))
			for c in el.findall("COSTCENTREALLOCATIONS.LIST")
			if _text(c, "NAME")
		]
		bank = el.find("BANKALLOCATIONS.LIST")
		into.append(
			TallyPosting(
				ledger=ledger,
				amount=_amount(el.findtext("AMOUNT")),
				is_party=_yes(el, "ISPARTYLEDGER"),
				bills=bills,
				cost_centres=centres,
				cleared_on=_date(bank.findtext("BANKERSDATE")) if bank is not None else None,
				instrument=_text(bank, "TRANSACTIONTYPE") if bank is not None else "",
			)
		)
	# A collection read can carry the sales ledger twice: once in the ledger
	# list and again inside the stock line. Where the ledger lines balance on
	# their own and the allocations would unbalance them, the allocations are
	# that copy and are left out.
	if allocations and sum(p.amount for p in ledgers) == 0:
		return ledgers
	return ledgers + allocations


def _split_quantity(raw):
	parts = (raw or "").strip().split()
	if not parts:
		return Decimal("0"), ""
	return _amount(parts[0]), " ".join(parts[1:])


def _split_rate(raw):
	raw = (raw or "").strip()
	if "/" in raw:
		value, unit = raw.split("/", 1)
		return _amount(value), unit.strip()
	return _amount(raw), ""


def _item_line(el, ledger):
	quantity, unit = _split_quantity(el.findtext("BILLEDQTY") or el.findtext("ACTUALQTY"))
	rate, rate_unit = _split_rate(el.findtext("RATE"))
	batch = el.find("BATCHALLOCATIONS.LIST")
	hsn = el.find("HSNDETAILS.LIST")
	return TallyItemLine(
		item=_text(el, "STOCKITEMNAME"),
		quantity=quantity,
		unit=unit or rate_unit,
		rate=rate,
		amount=_amount(el.findtext("AMOUNT")),
		ledger=ledger,
		godown=_text(batch, "GODOWNNAME") if batch is not None else "",
		hsn=(_text(hsn, "HSNCODE") if hsn is not None else "") or _text(el, "HSNCODE"),
	)


def _items(voucher):
	"""The stock lines of a voucher, from whichever of Tally's two shapes it has.

	An export writes each stock line in an inventory list with its sales or
	purchase ledger inside it. A voucher read back through a collection can
	instead carry them inside that ledger's own line, as its inventory
	allocations. A voucher with the first shape is read from it alone, so a
	line in both is not counted twice.
	"""
	out = []
	for el in voucher.iter(*INVENTORY_LISTS):
		if not _text(el, "STOCKITEMNAME"):
			continue
		allocation = el.find("ACCOUNTINGALLOCATIONS.LIST")
		out.append(_item_line(el, _text(allocation, "LEDGERNAME") if allocation is not None else ""))
	if out:
		return out
	for entry in voucher.iter("LEDGERENTRIES.LIST", "ALLLEDGERENTRIES.LIST"):
		for el in entry.findall("INVENTORYALLOCATIONS.LIST"):
			if _text(el, "STOCKITEMNAME"):
				out.append(_item_line(el, _text(entry, "LEDGERNAME")))
	return out


def iter_vouchers(source, skip_unposted=True):
	"""Each voucher in a transactions export.

	Cancelled, optional and deleted vouchers are dropped by default: Tally
	exports them and posts none of them, so importing them would put entries in
	ERPNext that Tally's own trial balance does not have.
	"""
	stream = open_export(source)
	for el in iter_elements(stream, ("VOUCHER",)):
		if skip_unposted and (_yes(el, "ISCANCELLED") or _yes(el, "ISOPTIONAL") or _yes(el, "ISDELETED")):
			continue
		items = _items(el)
		yield TallyVoucher(
			guid=_text(el, "GUID") or (el.get("REMOTEID") or ""),
			kind=(el.get("VCHTYPE") or _text(el, "VOUCHERTYPENAME")).strip(),
			date=_date(el.findtext("DATE")),
			number=_text(el, "VOUCHERNUMBER"),
			reference=_text(el, "REFERENCE"),
			reference_date=_date(el.findtext("REFERENCEDATE")),
			narration=_text(el, "NARRATION"),
			party=_text(el, "PARTYLEDGERNAME") or _text(el, "PARTYNAME"),
			is_invoice=_yes(el, "ISINVOICE"),
			postings=_postings(el),
			items=items,
			master_id=_text(el, "MASTERID"),
			alter_id=_int(_text(el, "ALTERID")),
			remote_id=(el.get("REMOTEID") or _text(el, "REMOTEID")),
			cancelled=_yes(el, "ISCANCELLED"),
			optional=_yes(el, "ISOPTIONAL"),
			has_stock=bool(items),
		)
	# The caller may want to know what was cleaned out of the file it just read.
	iter_vouchers.last_removed = stream.removed
