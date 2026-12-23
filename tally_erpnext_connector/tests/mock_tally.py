"""
A stand-in for TallyPrime's XML server, for tests.

It listens on a local port and answers the requests this connector sends, so a
push can be tested end to end over real HTTP without a Tally: the imports, the
replies, and the reads that come after them. It keeps a small company in
memory and enforces a subset of Tally's own rules, the ones this connector's
history is made of:

- a master whose parent does not exist is refused, and so is a voucher that
  names a ledger, a voucher type or a stock item Tally does not hold;
- a voucher whose lines do not total nought is refused;
- an import stops at the first record it refuses and keeps what came before,
  which is the behaviour the connector's batching is built around;
- a second Create of the same voucher number makes a second voucher, unless
  the company prevents duplicates, as an ordinary Tally import does.

It answers the reads with the shapes a TallyPrime collection export uses: the
company, each master type, voucher types, the Day Book and ledger balances as
at a date.

It is not Tally. The rules it does not enforce are not tested by it, and the
words in its refusals are the connector's understanding of Tally's, which is
why `test_failure_modes` and the live checks on a real company still matter.

Faults can be switched on per test: `lose_reply` imports a batch and then holds
the connection past the client's timeout, which is a delivered request with a
lost answer; `busy` declines the next requests as Tally does under load.
"""

from __future__ import annotations

import datetime
import threading
import time
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from lxml import etree

from tally_erpnext_connector.tally.extract_rules import tally_key

# Tally's own groups, which every company starts with.
PRIMARY_GROUPS = {
	"Bank Accounts": "Current Assets",
	"Bank OD A/c": "Loans (Liability)",
	"Branch / Divisions": "",
	"Capital Account": "",
	"Cash-in-Hand": "Current Assets",
	"Current Assets": "",
	"Current Liabilities": "",
	"Deposits (Asset)": "Current Assets",
	"Direct Expenses": "",
	"Direct Incomes": "",
	"Duties & Taxes": "Current Liabilities",
	"Fixed Assets": "",
	"Indirect Expenses": "",
	"Indirect Incomes": "",
	"Investments": "",
	"Loans & Advances (Asset)": "Current Assets",
	"Loans (Liability)": "",
	"Misc. Expenses (ASSET)": "",
	"Provisions": "Current Liabilities",
	"Purchase Accounts": "",
	"Reserves & Surplus": "Capital Account",
	"Sales Accounts": "",
	"Secured Loans": "Loans (Liability)",
	"Stock-in-Hand": "Current Assets",
	"Sundry Creditors": "Current Liabilities",
	"Sundry Debtors": "Current Assets",
	"Suspense A/c": "",
	"Unsecured Loans": "Loans (Liability)",
}
VOUCHER_TYPES = ("Sales", "Purchase", "Receipt", "Payment", "Journal", "Contra", "Credit Note", "Debit Note")
MASTER_TAGS = ("GROUP", "LEDGER", "UNIT", "STOCKGROUP", "STOCKITEM", "GODOWN", "COSTCENTRE", "CURRENCY")
COLLECTION_ELEMENT = {
	"Group": "GROUP",
	"Ledger": "LEDGER",
	"Unit": "UNIT",
	"StockGroup": "STOCKGROUP",
	"StockItem": "STOCKITEM",
	"Godown": "GODOWN",
	"CostCentre": "COSTCENTRE",
	"Currency": "CURRENCY",
}


class Refused(Exception):
	pass


def _date(text):
	text = (text or "").strip()
	if len(text) == 8 and text.isdigit():
		return datetime.date(int(text[:4]), int(text[4:6]), int(text[6:]))
	return None


def _amount(text):
	return Decimal((text or "0").strip() or "0")


class MockTally:
	def __init__(
		self, company="Mock Tally Test Co", books_from=datetime.date(2000, 4, 1), prevent_duplicates=False
	):
		self.company = company
		self.books_from = books_from
		self.prevent_duplicates = prevent_duplicates
		self.masters = {tag: {} for tag in MASTER_TAGS}
		for name, parent in PRIMARY_GROUPS.items():
			self.masters["GROUP"][tally_key(name)] = {"name": name, "parent": parent, "opening": Decimal("0")}
		self.vouchers = []
		self.imports = 0
		self.lose_reply = 0
		self.lose_for = 2.0
		self.busy = 0
		self.lock = threading.Lock()
		self.server = None

	# ── lifecycle ────────────────────────────────────────────────────────────

	def start(self):
		mock = self

		class Handler(BaseHTTPRequestHandler):
			def do_POST(self):
				body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8")
				answer, hold = mock.answer(body)
				if hold:
					time.sleep(hold)
				data = answer.encode("utf-8")
				try:
					self.send_response(200)
					self.send_header("Content-Type", "text/xml; charset=utf-8")
					self.send_header("Content-Length", str(len(data)))
					self.end_headers()
					self.wfile.write(data)
				except (BrokenPipeError, ConnectionResetError):
					pass

			def log_message(self, *_args):
				pass

		self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
		self.server.daemon_threads = True
		threading.Thread(target=self.server.serve_forever, daemon=True).start()
		return self

	@property
	def port(self):
		return self.server.server_address[1]

	def stop(self):
		if self.server:
			self.server.shutdown()
			self.server.server_close()

	# ── requests ─────────────────────────────────────────────────────────────

	def answer(self, body):
		"""The reply to one request, and how long to hold it before sending."""
		root = etree.fromstring(body.encode("utf-8"))
		request = (root.findtext("HEADER/TALLYREQUEST") or "").strip()
		with self.lock:
			if request in ("Import Data", "Import"):
				if self.busy:
					self.busy -= 1
					return "<RESPONSE>Error 6010: Request cannot be served, please try later</RESPONSE>", 0
				reply = self._import(root)
				if self.lose_reply:
					self.lose_reply -= 1
					return reply, self.lose_for
				return reply, 0
			return self._export(root), 0

	def _import(self, root):
		self.imports += 1
		company = (root.findtext(".//SVCURRENTCOMPANY") or "").strip()
		counts = {"CREATED": 0, "ALTERED": 0, "ERRORS": 0}
		errors = []
		if tally_key(company) != tally_key(self.company):
			# What a real Tally does with a company it has not got open: nothing.
			return self._reply(counts, errors)
		for message in root.iter("TALLYMESSAGE"):
			for record in message:
				try:
					if record.tag == "VOUCHER":
						action = self._voucher(record)
					elif record.tag in MASTER_TAGS:
						action = self._master(record)
					else:
						continue
				except Refused as refusal:
					counts["ERRORS"] += 1
					errors.append(str(refusal))
					return self._reply(counts, errors)
				counts[action] += 1
		return self._reply(counts, errors)

	def _reply(self, counts, errors):
		lines = "".join(f"<LINEERROR>{e}</LINEERROR>" for e in errors)
		return (
			f"<RESPONSE><CREATED>{counts['CREATED']}</CREATED><ALTERED>{counts['ALTERED']}</ALTERED>"
			"<DELETED>0</DELETED><LASTVCHID>0</LASTVCHID><LASTMID>0</LASTMID><COMBINED>0</COMBINED>"
			f"<IGNORED>0</IGNORED><ERRORS>{counts['ERRORS']}</ERRORS><CANCELLED>0</CANCELLED>"
			f"<EXCEPTIONS>0</EXCEPTIONS>{lines}</RESPONSE>"
		)

	def _holds(self, tag, name):
		return tally_key(name) in self.masters[tag]

	def _master(self, el):
		name = (el.get("NAME") or el.findtext("NAME") or "").strip()
		parent = (el.findtext("PARENT") or "").strip()
		if el.tag in ("GROUP", "LEDGER") and parent and not self._holds("GROUP", parent):
			raise Refused(f"Group '{parent}' does not exist!")
		if el.tag == "STOCKITEM":
			unit = (el.findtext("BASEUNITS") or "").strip()
			if unit and not self._holds("UNIT", unit):
				raise Refused(f"Unit '{unit}' does not exist!")
		book = self.masters[el.tag]
		key = tally_key(name)
		existed = key in book
		book[key] = {"name": name, "parent": parent, "opening": _amount(el.findtext("OPENINGBALANCE"))}
		return "ALTERED" if existed else "CREATED"

	def _voucher(self, el):
		kind = (el.get("VCHTYPE") or el.findtext("VOUCHERTYPENAME") or "").strip()
		number = (el.findtext("VOUCHERNUMBER") or "").strip()
		when = _date(el.findtext("DATE"))
		action = (el.get("ACTION") or "Create").strip().lower()
		if kind not in VOUCHER_TYPES:
			raise Refused(f"Voucher Type '{kind}' does not exist")
		if when is None or when < self.books_from:
			raise Refused("The date is out of Range! Can't import!")

		lines = []
		for entry in el.iter("LEDGERENTRIES.LIST", "ALLLEDGERENTRIES.LIST", "ACCOUNTINGALLOCATIONS.LIST"):
			ledger = (entry.findtext("LEDGERNAME") or "").strip()
			if not ledger:
				continue
			if not self._holds("LEDGER", ledger):
				raise Refused(f"Ledger '{ledger}' does not exist!")
			lines.append((ledger, _amount(entry.findtext("AMOUNT"))))
		for entry in el.iter("ALLINVENTORYENTRIES.LIST", "INVENTORYENTRIES.LIST"):
			item = (entry.findtext("STOCKITEMNAME") or "").strip()
			if item and not self._holds("STOCKITEM", item):
				raise Refused(f"Stock Item '{item}' does not exist!")
		total = sum((amount for _ledger, amount in lines), Decimal("0"))
		if total != 0:
			raise Refused(f"Voucher totals do not match! Diff: {total}")

		existing = [v for v in self.vouchers if v["number"] == number and v["kind"] == kind]
		record = {
			"kind": kind,
			"number": number,
			"date": when,
			"guid": (el.findtext("GUID") or "").strip(),
			"lines": lines,
		}
		if action == "alter":
			if not existing:
				raise Refused(f"Voucher '{number}' does not exist to alter")
			existing[0].update(record)
			return "ALTERED"
		if existing and self.prevent_duplicates:
			raise Refused(f"Voucher Number '{number}' already exists")
		self.vouchers.append(record)
		return "CREATED"

	# ── reads ────────────────────────────────────────────────────────────────

	def _export(self, root):
		collection = root.find(".//TDL/TDLMESSAGE/COLLECTION")
		type_name = (collection.findtext("TYPE") if collection is not None else "") or ""
		to_date = _date(root.findtext(".//SVTODATE")) or datetime.date(2099, 12, 31)
		from_date = _date(root.findtext(".//SVFROMDATE")) or datetime.date(1900, 1, 1)
		ident = (root.findtext("HEADER/ID") or "").strip()

		if type_name == "Company":
			body = (
				f'<COMPANY NAME="{self.company}"><BOOKSFROM>{self.books_from:%Y%m%d}</BOOKSFROM>'
				f"<STARTINGFROM>{self.books_from:%Y%m%d}</STARTINGFROM></COMPANY>"
			)
		elif type_name == "VoucherType":
			body = "".join(
				f'<VOUCHERTYPE NAME="{name}"><PREVENTDUPLICATES>{"Yes" if self.prevent_duplicates else "No"}'
				"</PREVENTDUPLICATES></VOUCHERTYPE>"
				for name in VOUCHER_TYPES
			)
		elif type_name == "Voucher":
			body = "".join(
				f'<VOUCHER VCHTYPE="{v["kind"]}"><DATE>{v["date"]:%Y%m%d}</DATE>'
				f"<VOUCHERTYPENAME>{v['kind']}</VOUCHERTYPENAME>"
				f"<VOUCHERNUMBER>{_escape(v['number'])}</VOUCHERNUMBER><GUID>{v['guid']}</GUID></VOUCHER>"
				for v in self.vouchers
				if from_date <= v["date"] <= to_date
			)
		elif type_name == "Ledger" and ident == "KXLedgerBalances":
			body = "".join(
				f'<LEDGER NAME="{_escape(m["name"])}"><OPENINGBALANCE>{m["opening"]:.2f}</OPENINGBALANCE>'
				f"<CLOSINGBALANCE>{self.closing(m['name'], to_date):.2f}</CLOSINGBALANCE></LEDGER>"
				for m in self.masters["LEDGER"].values()
			)
		elif type_name in COLLECTION_ELEMENT:
			tag = COLLECTION_ELEMENT[type_name]
			body = "".join(
				f'<{tag} NAME="{_escape(m["name"])}"><PARENT>{_escape(m["parent"])}</PARENT></{tag}>'
				for m in self.masters[tag].values()
			)
		else:
			body = ""
		return f"<ENVELOPE><BODY><DATA><COLLECTION>{body}</COLLECTION></DATA></BODY></ENVELOPE>"

	def closing(self, ledger, as_of):
		key = tally_key(ledger)
		opening = self.masters["LEDGER"].get(key, {}).get("opening", Decimal("0"))
		moved = sum(
			(
				amount
				for v in self.vouchers
				if v["date"] <= as_of
				for name, amount in v["lines"]
				if tally_key(name) == key
			),
			Decimal("0"),
		)
		return opening + moved

	# ── what the tests look at ───────────────────────────────────────────────

	def numbers(self):
		return [v["number"] for v in self.vouchers]


def _escape(text):
	return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
