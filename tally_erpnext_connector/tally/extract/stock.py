"""
Stock movements, as the quantities Tally keeps in its stock items.

The money of these documents already reaches Tally, as a Journal built from
each one's general ledger entries, and stays there: that is what keeps every
ledger exact to the paisa. What did not reach Tally was the stock itself, so
its stock summary moved on invoices alone. A transfer between warehouses, a
manufacture, a receipt or an issue of material, a count: none of them moved a
quantity.

Each now goes as a **Stock Journal**, the one inventory voucher whose import has
been measured against a live TallyPrime: what left each location on its out
side, what arrived on its in side, and no ledger at all. A count goes the same
way, as the difference it made, in or out.

    Stock Entry           what left each warehouse, and what arrived
    Stock Reconciliation  the difference between the count and the books

Purchase Receipts and Delivery Notes are not here. Their stock moves in Tally
with the invoice that bills them, which already carries its items; sending the
note as well would move it twice unless Tally ties the invoice to the note by
a tracking number, and that import has not been tried on a live Tally.

Read from the Stock Ledger, not from the documents, because that is where
ERPNext has already decided what moved: a transfer's two sides, a
manufacture's consumption and production, the valuation each line went in or
out at.
"""

from __future__ import annotations

from collections import OrderedDict
from decimal import Decimal

import frappe
from frappe.utils import flt

from tally_erpnext_connector.tally.extract.naming import stock_item_name, unit_name
from tally_erpnext_connector.tally.extract.source import _date_filter, _settings
from tally_erpnext_connector.tally.model import InventoryLine, Voucher, money
from tally_erpnext_connector.utils.ledgers import ledger_name

# The ERPNext documents whose stock goes to Tally as a Stock Journal.
STOCK_DOCUMENTS = ("Stock Entry", "Stock Reconciliation")

# What a stock voucher's remote id ends with. The same document also goes as a
# Journal carrying its money, under its own name, and Tally and the sync
# ledger both need the two told apart.
STOCK_SUFFIX = "/stock"

# Quantities are compared to this, so a line that rounds to nothing is gone.
NOUGHT = Decimal("0.0001")


def stock_remote_id(name):
	return f"{name}{STOCK_SUFFIX}"


def stock_journal_type(settings=None):
	settings = settings or _settings()
	return (settings.get("stock_journal_voucher_type") or "Stock Journal").strip()


def _rows(company, from_date, to_date, only=None):
	filters = _date_filter(
		{"company": company, "is_cancelled": 0, "voucher_type": ["in", STOCK_DOCUMENTS]},
		"posting_date",
		from_date,
		to_date,
	)
	if only:
		filters["voucher_no"] = only
	return frappe.get_all(
		"Stock Ledger Entry",
		filters=filters,
		fields=[
			"voucher_type",
			"voucher_no",
			"posting_date",
			"posting_datetime",
			"item_code",
			"warehouse",
			"stock_uom",
			"actual_qty",
			"qty_after_transaction",
			"valuation_rate",
			"stock_value_difference",
		],
		order_by="posting_date asc, posting_time asc, voucher_no asc, creation asc",
		limit_page_length=0,
	)


def _before(row):
	"""The quantity of this item in this warehouse just before this document."""
	previous = frappe.get_all(
		"Stock Ledger Entry",
		filters={
			"item_code": row.item_code,
			"warehouse": row.warehouse,
			"is_cancelled": 0,
			"posting_datetime": ["<=", row.posting_datetime],
			"voucher_no": ["!=", row.voucher_no],
		},
		fields=["qty_after_transaction"],
		order_by="posting_datetime desc, creation desc",
		limit=1,
	)
	return Decimal(str(flt(previous[0].qty_after_transaction))) if previous else Decimal("0")


def _change(row):
	"""How much a ledger row moved the quantity.

	A movement says so in `actual_qty`. A count of an item without batches
	says what the quantity became, with `actual_qty` left at nought, so its
	change is the count less what the books held just before it.
	"""
	moved = Decimal(str(flt(row.actual_qty)))
	if row.voucher_type == "Stock Reconciliation" and not moved:
		return Decimal(str(flt(row.qty_after_transaction))) - _before(row)
	return moved


def _line(item, warehouse, uom, quantity, value, company, godowns, inward):
	"""One stock line: what moved, where, and what it was worth.

	Signed the way every amount in this model is: negative is a debit, which
	for stock is goods coming in. The quantity is always positive; the sign of
	the amount says the direction.
	"""
	quantity = abs(Decimal(str(quantity)))
	amount = money(Decimal(str(flt(value, 2))))
	unit = unit_name(uom)
	rate = money(abs(amount) / quantity) if quantity else money(0)
	return InventoryLine(
		item=stock_item_name(item),
		quantity=quantity,
		unit=unit,
		rate=rate,
		amount=amount,
		ledger="",
		godown=ledger_name(warehouse, company) if godowns and warehouse else None,
		inward=inward,
	)


def _movements(rows, company, godowns):
	"""Each (item, warehouse)'s net movement on one document, in the order first seen.

	Netted, because a document can move the same item through the same
	warehouse twice; and with godowns off every warehouse is Tally's one
	location, so a transfer between two of them moves nothing and is dropped.
	"""
	net = OrderedDict()
	for row in rows:
		where = row.warehouse if godowns else ""
		key = (row.item_code, where)
		quantity, value, uom = net.get(key, (Decimal("0"), Decimal("0"), row.stock_uom))
		net[key] = (
			quantity + _change(row),
			value + Decimal(str(flt(row.stock_value_difference, 2))),
			uom,
		)
	out = []
	for (item, warehouse), (quantity, value, uom) in net.items():
		if abs(quantity) < NOUGHT:
			continue
		# Stock in is a debit to stock, which this model writes as negative.
		out.append(_line(item, warehouse, uom, quantity, -value, company, godowns, inward=quantity > 0))
	return out


def _stock_movements(company, from_date, to_date, only=None, tick=None):
	"""One Stock Journal per stock document, carrying quantities and no ledger."""
	settings = _settings()
	godowns = bool(settings.get("include_godowns"))
	kind = stock_journal_type(settings)
	by_document = OrderedDict()
	for row in _rows(company, from_date, to_date, only):
		by_document.setdefault((row.voucher_type, row.voucher_no), []).append(row)

	out = []
	for (doctype, name), rows in by_document.items():
		if tick:
			tick()
		lines = _movements(rows, company, godowns)
		if not lines:
			continue
		out.append(
			Voucher(
				kind=kind,
				number=name,
				date=rows[0].posting_date,
				narration=f"{doctype} {name}",
				inventory=lines,
				remote_id=stock_remote_id(name),
				source_doctype=doctype,
				stock_only=True,
			)
		)
	return out
