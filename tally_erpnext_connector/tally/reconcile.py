"""
Whether the ledgers in Tally moved by what ERPNext says they should have.

A push that reports every voucher created can still leave the books wrong: a
voucher imported under a different ledger, a line Tally rounded, an entry
somebody keyed in Tally by hand, a batch that half landed. None of that shows
in a count of vouchers. It shows in a ledger's balance.

So for each ledger the export touches, this compares two movements over the
same period:

- **ERPNext's**: the sum of that ledger's postings across the vouchers the
  export would send, in Tally's sign (a debit negative, a credit positive), the
  same figures the voucher file carries.
- **Tally's**: the ledger's closing balance at the end of the period less its
  closing balance the day before the period begins, or less its opening
  balance when the period starts with the books.

A ledger whose two movements differ is listed with the difference, largest
first. Comparing movements rather than balances is deliberate: the opening
position of a ledger depends on everything before the export began, while the
movement over a period depends only on the vouchers in it, which are exactly
the vouchers this connector sends.

Names are matched the way Tally matches them, ignoring case and punctuation.

Pure: no frappe, no network. `connection.py` reads the balances.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from lxml import etree

from tally_erpnext_connector.tally.amounts import base_amount
from tally_erpnext_connector.tally.extract_rules import tally_key

ZERO = Decimal("0.00")
TOLERANCE = Decimal("0.01")


def movements(vouchers) -> dict[str, Decimal]:
	"""Each ledger's movement across these vouchers, keyed by ledger name.

	An inventory line counts through the ledger it allocates to, once, as it
	does when Tally posts it.
	"""
	out: dict[str, Decimal] = {}
	for voucher in vouchers:
		# A stock journal moves quantities and posts to no ledger.
		if getattr(voucher, "stock_only", False):
			continue
		for line in voucher.lines:
			out[line.ledger] = out.get(line.ledger, ZERO) + Decimal(line.amount)
		for inv in voucher.inventory:
			if inv.ledger:
				out[inv.ledger] = out.get(inv.ledger, ZERO) + Decimal(inv.amount)
	return {name: value.quantize(TOLERANCE) for name, value in out.items()}


def parse_amount(raw) -> Decimal | None:
	"""A balance as Tally writes it, in Tally's sign; None when it is not one.

	Read in the company's own currency, which for a ledger kept in a foreign
	one is the figure after the `=`: see `amounts.base_amount`. Blank is
	nought: a ledger with no balance has nothing to say.
	"""
	value = base_amount(raw)
	return None if value is None else value.quantize(TOLERANCE)


def parse_balances(xml: str) -> dict[str, dict] | None:
	"""{ledger name: {"opening", "closing"}} from Tally's ledger collection.

	None when the answer is not a collection of ledgers, which is different
	from a company with no ledgers: unknown is never read as empty.
	"""
	if not xml or "<LINEERROR>" in xml:
		return None
	try:
		root = etree.fromstring(xml.encode("utf-8"), etree.XMLParser(recover=True, huge_tree=True))
	except etree.XMLSyntaxError:
		return None
	if root is None or next(root.iter("COLLECTION"), None) is None:
		return None
	out = {}
	for el in root.iter("LEDGER"):
		name = (el.get("NAME") or el.findtext("NAME") or "").strip()
		if not name:
			continue
		opening = parse_amount(el.findtext("OPENINGBALANCE"))
		closing = parse_amount(el.findtext("CLOSINGBALANCE"))
		if opening is None or closing is None:
			return None
		out[name] = {"opening": opening, "closing": closing}
	return out


@dataclass
class Row:
	ledger: str
	erpnext: Decimal
	tally: Decimal | None
	difference: Decimal | None

	@property
	def in_tally(self) -> bool:
		return self.tally is not None

	def to_dict(self) -> dict:
		return {
			"ledger": self.ledger,
			"erpnext": str(self.erpnext),
			"tally": None if self.tally is None else str(self.tally),
			"difference": None if self.difference is None else str(self.difference),
			"in_tally": self.in_tally,
		}


@dataclass
class Result:
	matched: int = 0
	rows: list[Row] = field(default_factory=list)

	@property
	def mismatched(self) -> list[Row]:
		return [r for r in self.rows if r.in_tally]

	@property
	def missing(self) -> list[Row]:
		return [r for r in self.rows if not r.in_tally]

	def to_dict(self, limit: int = 500) -> dict:
		return {
			"ledgers": self.matched + len(self.rows),
			"matched": self.matched,
			"mismatched": len(self.mismatched),
			"missing_in_tally": len(self.missing),
			"rows": [r.to_dict() for r in self.rows[:limit]],
		}


def compare(
	erpnext: dict[str, Decimal], before: dict[str, dict], after: dict[str, dict], since_books_began=False
):
	"""Each touched ledger's movement in ERPNext against its movement in Tally.

	`after` is Tally's balances at the end of the period. `before` is Tally's
	balances at the day before the period begins; with `since_books_began` the
	period starts with the books and each ledger's opening balance in `after`
	is used instead, since there is no day before.
	"""
	tally_after = {tally_key(name): value for name, value in after.items()}
	tally_before = {tally_key(name): value for name, value in (before or {}).items()}

	result = Result()
	for ledger, moved in sorted(erpnext.items()):
		key = tally_key(ledger)
		end = tally_after.get(key)
		if end is None:
			result.rows.append(Row(ledger, moved, None, None))
			continue
		if since_books_began:
			start = end["opening"]
		else:
			start = tally_before.get(key, {}).get("closing", end["opening"])
		in_tally = (end["closing"] - start).quantize(TOLERANCE)
		difference = (in_tally - moved).quantize(TOLERANCE)
		if abs(difference) < TOLERANCE:
			result.matched += 1
			continue
		result.rows.append(Row(ledger, moved, in_tally, difference))

	result.rows.sort(key=lambda r: (r.in_tally, -abs(r.difference or ZERO), r.ledger))
	return result


# ─────────────────────────────────────────────────────────────────────────────
# Stock
# ─────────────────────────────────────────────────────────────────────────────

_QUANTITY = re.compile(r"^\s*(-?\s*[0-9][0-9,]*(?:\.[0-9]+)?)")
QUANTITY_TOLERANCE = Decimal("0.001")


def parse_quantity(raw) -> Decimal | None:
	"""A quantity as Tally writes it, ` 55.000 Kgs` or `-50.000 Kgs`; the unit is dropped.

	Blank is nought. An item with an alternate unit reads ` 30 Nos =  3 Box`,
	and the first figure is the one in its base unit.
	"""
	text = (raw or "").strip()
	if not text:
		return Decimal("0")
	match = _QUANTITY.match(text)
	if not match:
		return None
	try:
		return Decimal(match.group(1).replace(",", "").replace(" ", ""))
	except InvalidOperation:
		return None


def parse_stock(xml: str) -> dict[str, dict] | None:
	"""{stock item name: {"quantity", "value"}} from Tally's stock item collection.

	None when the answer is not a collection, never read as a company with no
	stock. The value is kept as Tally gives it; its sign on a closing value
	has not been measured, so it is compared by size.
	"""
	if not xml or "<LINEERROR>" in xml:
		return None
	try:
		root = etree.fromstring(xml.encode("utf-8"), etree.XMLParser(recover=True, huge_tree=True))
	except etree.XMLSyntaxError:
		return None
	if root is None or next(root.iter("COLLECTION"), None) is None:
		return None
	out = {}
	for el in root.iter("STOCKITEM"):
		name = (el.get("NAME") or el.findtext("NAME") or "").strip()
		if not name:
			continue
		quantity = parse_quantity(el.findtext("CLOSINGBALANCE"))
		value = parse_amount(el.findtext("CLOSINGVALUE"))
		if quantity is None or value is None:
			return None
		out[name] = {"quantity": quantity, "value": value}
	return out


@dataclass
class StockRow:
	item: str
	erpnext_quantity: Decimal
	tally_quantity: Decimal | None
	erpnext_value: Decimal
	tally_value: Decimal | None

	@property
	def in_tally(self) -> bool:
		return self.tally_quantity is not None

	def to_dict(self) -> dict:
		def text(value):
			return None if value is None else str(value)

		return {
			"item": self.item,
			"erpnext_quantity": text(self.erpnext_quantity),
			"tally_quantity": text(self.tally_quantity),
			"quantity_difference": text(
				None if self.tally_quantity is None else self.tally_quantity - self.erpnext_quantity
			),
			"erpnext_value": text(self.erpnext_value),
			"tally_value": text(self.tally_value),
			"in_tally": self.in_tally,
		}


@dataclass
class StockResult:
	matched: int = 0
	rows: list[StockRow] = field(default_factory=list)

	def to_dict(self) -> dict:
		return {
			"matched": self.matched,
			"differ": sum(1 for r in self.rows if r.in_tally),
			"missing_in_tally": sum(1 for r in self.rows if not r.in_tally),
			"rows": [r.to_dict() for r in self.rows],
		}


def compare_stock(erpnext: dict, tally: dict) -> StockResult:
	"""Each item's quantity on the date, ERPNext against Tally, matched the way Tally matches names.

	An item agrees when its quantity agrees to a thousandth and its value to a
	paisa, by size. One ERPNext holds and Tally has never heard of is missing;
	one both hold at nothing is not listed.
	"""
	by_key = {tally_key(name): figures for name, figures in tally.items()}
	result = StockResult()
	for name, (quantity, value) in sorted(erpnext.items()):
		figures = by_key.get(tally_key(name))
		if figures is None:
			if quantity:
				result.rows.append(StockRow(name, quantity, None, value, None))
			continue
		same_quantity = abs(figures["quantity"] - quantity) < QUANTITY_TOLERANCE
		same_value = abs(abs(figures["value"]) - abs(value)) < TOLERANCE
		if same_quantity and same_value:
			result.matched += 1
			continue
		result.rows.append(StockRow(name, quantity, figures["quantity"], value, figures["value"]))
	result.rows.sort(key=lambda r: (r.in_tally, -abs((r.tally_quantity or 0) - r.erpnext_quantity)))
	return result
