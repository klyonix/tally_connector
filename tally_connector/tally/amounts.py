"""
An amount as Tally writes it, read in the company's own currency.

Tally writes a figure in the company's currency as a signed number, negative
for a debit: `-41300.00`. It may carry thousands separators, and a balance may
say its side in words instead of with a sign: `15000.00 Dr`.

A ledger, a line or a balance in a **foreign currency** carries both figures in
one string - the foreign amount, the rate it was taken at, and after the `=`
the same amount in the company's currency:

    -$8500.00 @ ₹ 83/$ = -₹ 705500.00
    10.00$ = 800.00

Everything this app holds a Tally figure against, ERPNext's books included, is
in the company's currency, so the figure after the `=` is the one read. The
foreign half is never mistaken for it: reading `-$8500.00` as the balance is a
ledger out by a factor of eighty-three that looks like a typing error.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

_SIDE = re.compile(r"\s*\b(Dr|Cr)\b\.?\s*$", re.IGNORECASE)
_FIGURE = re.compile(r"\d[\d,]*(?:\.\d+)?")
# A currency symbol or name in front of a figure: `₹`, `$`, `Rs.`, `USD`. No
# digits, signs or separators, which are the figure's own.
_SYMBOL = re.compile(r"^[^\d\s.,+-]*\.?$")


def base_amount(raw) -> Decimal | None:
	"""The amount in the company's currency, in Tally's sign; None when it is not one.

	Blank is nought, as a ledger with no balance has nothing to say. Anything
	that is not one figure with at most a sign, a currency symbol and a side
	is None rather than a guess, so the caller can say so: `--1234.50`, two
	figures where one belongs, or words.
	"""
	text = (raw or "").strip()
	if not text:
		return Decimal("0")
	if "=" in text:
		text = text.rsplit("=", 1)[1].strip()

	side = _SIDE.search(text)
	if side:
		text = text[: side.start()].strip()

	figures = _FIGURE.findall(text)
	if len(figures) != 1 or text.count("-") > 1:
		return None
	before, _sep, after = text.partition(figures[0])
	negative = "-" in before
	if after.strip() and not _SYMBOL.match(after.strip()):
		return None
	if not _SYMBOL.match(before.replace("-", "").replace("+", "").strip()):
		return None

	try:
		value = Decimal(figures[0].replace(",", ""))
	except InvalidOperation:
		return None
	if negative or (side and side.group(1).lower() == "dr"):
		value = -value
	return value
