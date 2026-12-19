"""
Ledger movements in Tally held against what ERPNext says they should be.

Pure: no site, no Tally. The balances are written the way Tally's collection
export writes them.
"""

from __future__ import annotations

import unittest
from decimal import Decimal
from typing import ClassVar

from tally_erpnext_connector.tally import golden
from tally_erpnext_connector.tally.reconcile import (
	compare,
	compare_stock,
	movements,
	parse_amount,
	parse_balances,
	parse_quantity,
	parse_stock,
)

D = Decimal


def _ledger(name, opening, closing):
	return (
		f'<LEDGER NAME="{name}"><OPENINGBALANCE>{opening}</OPENINGBALANCE>'
		f"<CLOSINGBALANCE>{closing}</CLOSINGBALANCE></LEDGER>"
	)


def _collection(balances):
	rows = "".join(_ledger(name, opening, closing) for name, (opening, closing) in balances.items())
	return f"<ENVELOPE><BODY><DATA><COLLECTION>{rows}</COLLECTION></DATA></BODY></ENVELOPE>"


class TestMovements(unittest.TestCase):
	def test_every_voucher_moves_its_ledgers_by_nothing_in_total(self):
		vouchers = [
			v
			for name in golden.scenarios()
			if name != "unbalanced_voucher"
			for v in golden.load(name).vouchers
		]
		moved = movements(vouchers)
		self.assertTrue(moved)
		self.assertEqual(sum(moved.values()), D("0.00"), "balanced vouchers move the books by nought")

	def test_an_inventory_line_counts_through_its_ledger_once(self):
		voucher = golden.load("sale_domestic_gst").vouchers[0]
		moved = movements([voucher])
		for inv in voucher.inventory:
			expected = sum(
				(line.amount for line in voucher.lines if line.ledger == inv.ledger), D("0")
			) + sum((i.amount for i in voucher.inventory if i.ledger == inv.ledger), D("0"))
			self.assertEqual(moved[inv.ledger], expected.quantize(D("0.01")))


class TestReadingTallysBalances(unittest.TestCase):
	def test_amounts_in_tallys_spellings(self):
		self.assertEqual(parse_amount("-41300.00"), D("-41300.00"))
		self.assertEqual(parse_amount("1,23,456.50"), D("123456.50"))
		self.assertEqual(parse_amount("500.00 Dr"), D("-500.00"))
		self.assertEqual(parse_amount("500.00 Cr"), D("500.00"))
		self.assertEqual(parse_amount(""), D("0.00"))
		self.assertIsNone(parse_amount("not a number"))

	def test_a_collection_is_read(self):
		balances = parse_balances(_collection({"Acme Industries": ("-100.00", "-2500.00")}))
		self.assertEqual(balances["Acme Industries"], {"opening": D("-100.00"), "closing": D("-2500.00")})

	def test_an_answer_that_is_not_a_collection_is_unknown_not_empty(self):
		self.assertIsNone(
			parse_balances("<ENVELOPE><LINEERROR>Could not find Company</LINEERROR></ENVELOPE>")
		)
		self.assertIsNone(parse_balances("<html>proxy error</html>"))
		self.assertIsNone(parse_balances(""))
		self.assertEqual(parse_balances(_collection({})), {})

	def test_a_balance_that_cannot_be_read_makes_the_whole_answer_unknown(self):
		self.assertIsNone(parse_balances(_collection({"Acme Industries": ("0", "garbled")})))


class TestComparing(unittest.TestCase):
	ERPNEXT: ClassVar[dict] = {
		"Acme Industries": D("-2400.00"),
		"Sales": D("2000.00"),
		"Output IGST": D("400.00"),
	}

	def _after(self, **overrides):
		closing = {"Acme Industries": "-2500.00", "Sales": "2000.00", "Output IGST": "400.00"}
		closing.update(overrides)
		return {name: {"opening": D("0.00"), "closing": D(value)} for name, value in closing.items()}

	def test_movements_that_agree_are_matched(self):
		before = {"Acme Industries": {"opening": D("0"), "closing": D("-100.00")}}
		result = compare(self.ERPNEXT, before, self._after())
		self.assertEqual(result.matched, 3)
		self.assertEqual(result.rows, [])

	def test_a_ledger_that_moved_differently_is_listed_with_the_difference(self):
		before = {"Acme Industries": {"opening": D("0"), "closing": D("-100.00")}}
		result = compare(self.ERPNEXT, before, self._after(Sales="1950.00"))
		self.assertEqual(result.matched, 2)
		(row,) = result.mismatched
		self.assertEqual(
			(row.ledger, row.erpnext, row.tally, row.difference),
			("Sales", D("2000.00"), D("1950.00"), D("-50.00")),
		)

	def test_a_ledger_tally_does_not_have_is_listed_as_missing(self):
		after = self._after()
		del after["Output IGST"]
		result = compare(self.ERPNEXT, {}, after, since_books_began=True)
		self.assertEqual([r.ledger for r in result.missing], ["Output IGST"])

	def test_from_the_books_beginning_the_opening_balance_is_the_start(self):
		after = {
			"Acme Industries": {"opening": D("-100.00"), "closing": D("-2500.00")},
			"Sales": {"opening": D("0"), "closing": D("2000.00")},
			"Output IGST": {"opening": D("0"), "closing": D("400.00")},
		}
		result = compare(self.ERPNEXT, None, after, since_books_began=True)
		self.assertEqual(result.matched, 3)

	def test_names_match_the_way_tally_matches_them(self):
		after = {"ACME INDUSTRIES": {"opening": D("0"), "closing": D("-2400.00")}}
		result = compare({"Acme Industries": D("-2400.00")}, None, after, since_books_began=True)
		self.assertEqual(result.matched, 1)

	def test_less_than_a_paisa_is_not_a_difference_but_a_paisa_is(self):
		"""Tally keeps two decimals, so a paisa off is a real round-off gap."""
		after = {"Sales": {"opening": D("0"), "closing": D("2000.004")}}
		self.assertEqual(compare({"Sales": D("2000.00")}, None, after, since_books_began=True).matched, 1)
		after = {"Sales": {"opening": D("0"), "closing": D("2000.01")}}
		(row,) = compare({"Sales": D("2000.00")}, None, after, since_books_began=True).mismatched
		self.assertEqual(row.difference, D("0.01"))

	def test_missing_ledgers_come_first_then_the_largest_difference(self):
		after = {
			"Sales": {"opening": D("0"), "closing": D("1990.00")},
			"Acme Industries": {"opening": D("0"), "closing": D("-1400.00")},
		}
		result = compare(self.ERPNEXT, None, after, since_books_began=True)
		self.assertEqual([r.ledger for r in result.rows], ["Output IGST", "Acme Industries", "Sales"])

	def test_the_summary_counts_add_up(self):
		summary = compare(self.ERPNEXT, None, self._after(Sales="1950.00"), since_books_began=True).to_dict()
		self.assertEqual(summary["ledgers"], 3)
		self.assertEqual(summary["matched"] + summary["mismatched"] + summary["missing_in_tally"], 3)


if __name__ == "__main__":
	unittest.main()


def _stock_item(name, qty, value):
	return (
		f'<STOCKITEM NAME="{name}"><CLOSINGBALANCE>{qty}</CLOSINGBALANCE>'
		f"<CLOSINGVALUE>{value}</CLOSINGVALUE></STOCKITEM>"
	)


def _stock(items):
	rows = "".join(_stock_item(name, qty, value) for name, (qty, value) in items.items())
	return f"<ENVELOPE><BODY><DATA><COLLECTION>{rows}</COLLECTION></DATA></BODY></ENVELOPE>"


class TestReadingTallysStock(unittest.TestCase):
	def test_quantities_in_tallys_spellings(self):
		self.assertEqual(parse_quantity(" 55.000 Kgs"), D("55.000"))
		self.assertEqual(parse_quantity("-50.000 Kgs"), D("-50.000"))
		self.assertEqual(parse_quantity(" 30 Nos =  3 Box"), D("30"))
		self.assertEqual(parse_quantity(""), D("0"))
		self.assertIsNone(parse_quantity("Kgs"))

	def test_a_collection_is_read(self):
		stock = parse_stock(_stock({"Cotton Yarn": (" 40.000 Kgs", "-1200.00")}))
		self.assertEqual(stock["Cotton Yarn"], {"quantity": D("40.000"), "value": D("-1200.00")})

	def test_an_answer_that_is_not_a_collection_is_unknown_not_empty(self):
		self.assertIsNone(
			parse_stock("<ENVELOPE><LINEERROR>Could not set SVCurrentCompany</LINEERROR></ENVELOPE>")
		)
		self.assertIsNone(parse_stock(""))
		self.assertEqual(parse_stock(_stock({})), {})


class TestComparingStock(unittest.TestCase):
	TALLY: ClassVar[dict] = {"Cotton Yarn": {"quantity": D("40"), "value": D("-1200.00")}}

	def test_the_same_quantity_and_value_by_size_match(self):
		result = compare_stock({"Cotton Yarn": (D("40"), D("1200.00"))}, self.TALLY)
		self.assertEqual((result.matched, result.rows), (1, []))

	def test_names_match_the_way_tally_matches_them(self):
		result = compare_stock({"COTTON-YARN": (D("40"), D("1200.00"))}, self.TALLY)
		self.assertEqual(result.matched, 1)

	def test_a_different_quantity_is_listed_with_the_difference(self):
		result = compare_stock({"Cotton Yarn": (D("42"), D("1260.00"))}, self.TALLY)
		(row,) = result.to_dict()["rows"]
		self.assertEqual(row["quantity_difference"], "-2")

	def test_an_item_tally_has_not_got_is_missing_and_one_held_at_nothing_is_not(self):
		result = compare_stock({"Linen": (D("3"), D("90.00")), "Silk": (D("0"), D("0"))}, self.TALLY)
		self.assertEqual([r.item for r in result.rows], ["Linen"])
		self.assertFalse(result.rows[0].in_tally)
