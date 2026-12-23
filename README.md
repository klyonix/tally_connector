# Tally Connector

Send ERPNext accounting data to Tally Prime as XML, and bring Tally masters and
bank clearance dates back.

A Frappe app with its own dashboard. It reads the books, builds the two files
Tally imports, and checks them against Tally's rules **before** you find out from
Tally's event log - which aborts an import at the first line it cannot parse and
reports only that line.

**Website: [klyonix.com/tally](https://klyonix.com/tally/)** - how it works, how to install it, Tally's
rules, the known limits and [answers to common questions](https://klyonix.com/tally/#faq), on one page.

> The company name in the screenshots is ours. **Every figure in them is
> invented** - the counts, dates, amounts and document numbers are a demo
> dataset, not anybody's books.

![Overview](docs/screenshots/overview.png)

---

## Contents

- [Install](#install)
- [Set it up](#set-it-up)
- [Export to Tally](#export-to-tally)
- [Check it before Tally does](#check-it-before-tally-does)
- [Check it after Tally has it](#check-it-after-tally-has-it)
- [Long exports run in the background](#long-exports-run-in-the-background)
- [Import from Tally](#import-from-tally)
- [Move a company from Tally](#move-a-company-from-tally)
- [Vouchers keyed in Tally](#vouchers-keyed-in-tally)
- [Sync history](#sync-history)
- [Settings](#settings)
- [Who can do what](#who-can-do-what)
- [Things worth knowing](#things-worth-knowing)
- [Known limits](#known-limits)
- [Development](#development)

---

## Install

```bash
bench get-app https://github.com/klyonix/tally_connector
bench --site your-site.local install-app tally_erpnext_connector
bench --site your-site.local migrate
```

Requires Frappe **v15 or v16** and ERPNext. `india_compliance` is optional - with
it, GST ledgers are classified from ERPNext's own GST account settings; without
it they are exported unclassified and the validator says so.

Then open **`/tally-connector`**, or press **Open Tally Connector** on the Tally
Connector workspace in the Desk.

### Upgrading from 1.2 or earlier

Until 1.2 the app was installed as `tally_connector`. It is now
`tally_erpnext_connector`, a name of its own on the Frappe Cloud Marketplace;
the repository, the page at `/tally-connector` and everything on the site keep
their names. Your settings, sync records and review list are kept, because the
DocTypes and their module do not change.

```bash
# take the old app off each site that has it; its data stays
bench --site your-site.local remove-from-installed-apps tally_connector
# take the old folder off the bench
bench remove-app tally_connector
# get the app again; bench names its folder tally_erpnext_connector
bench get-app https://github.com/klyonix/tally_connector
bench --site your-site.local install-app tally_erpnext_connector
bench --site your-site.local migrate
```

Installing moves the module's record and the site's list of apps to the new
name itself. Back the site up first, as with any upgrade, and try it on a copy
before a site people use.

**One thing to get right on a server:** exports above 2,000 vouchers are handed
to a background worker, so a worker must be running on the `long` queue. Without
one the job sits at *Queued* and never starts - the dashboard will say so rather
than pretend, but nothing will happen.

---

## Set it up

**Settings → Tally connection.** Three fields matter:

| Field | What it is |
|---|---|
| **Tally host / port** | Where Tally Prime's XML server is listening. Default `localhost:9000`. |
| **Company name in Tally** | The company name **exactly as Tally spells it**. This goes into every file's `SVCURRENTCOMPANY`, and it is what decides which company in Tally receives the data. |

Press **Test connection** - it answers in about five seconds either way, so a
Tally that is switched off tells you quickly.

**Tally and Frappe both default to port 9000.** Frappe's realtime server, the one
`bench start` runs for live updates, listens on 9000, and so does Tally's XML
server. If Tally and a bench run on the same machine, whichever starts second
cannot have the port, and **Test connection** may reach Frappe instead of Tally.
Move one of them:

- **Tally:** in TallyPrime, *Help (F1) > Settings > Connectivity > Client/Server
  configuration*, set the port to something free such as `9002`, restart Tally,
  and enter the same port here.
- **Frappe:** set `socketio_port` in `sites/common_site_config.json` to another
  port and restart the bench.

If ERPNext is in the cloud and Tally is on an office LAN, a direct push will not
work. Use **Download XML** and import the files by hand; everything else works
the same.

---

## Export to Tally

![Export to Tally](docs/screenshots/export.png)

The page is a map, not a wizard - most days you re-run one step rather than walk
all five.

1. **Company and range.** The company comes from the switcher at the top of the
   sidebar. The range applies to invoices, payments, journals and bank lines;
   **masters are not dated**, so a narrow range still exports the whole chart.
2. **Validate.** Generates the export, checks it, throws the files away. Writes
   nothing and touches nothing.
3. **Export masters.** Units, stock items, chart of accounts, parties.
4. **Export transactions.** The vouchers for the range.
5. **Complete.**

**Download XML** and **Download Excel** each give you one compressed package to
carry to the PC that runs Tally:

```
tally_package_<company>.zip
  README.txt                  the import order, for whoever does the import
  manifest.json               every file, its record count and its SHA-256
  01_masters.xml              import this into Tally first
  02_vouchers_2026-04.xml     then the vouchers, one file per month,
  03_vouchers_2026-05.xml     in date order
```

A year of XML travels as a fraction of its size. A month with more than 5,000
vouchers is split into parts, so no single file is large enough to trouble
Tally. Each voucher is moved into its month's file as written, never
re-rendered, so the package holds exactly what was validated.

**TallyPrime does not import from a zip.** Extract the package, then import the
files one at a time in the order the README lists, checking Tally's import
summary after each. `manifest.json` lets anybody check a file arrived intact:
on Windows, `certutil -hashfile <file> SHA256` should print the hash the
manifest gives for it. Every package carries its own id, so a second import of
the same package can be told from an import of a newer export.

The two loose files, `01_masters` and `02_vouchers`, stay on the job as well. An
Excel package carries the two workbooks whole, unsplit.

**Which format.** Both are written from the same export, so they cannot disagree
about what the books say. What differs is how Tally reads them.

| | |
|---|---|
| **Tally XML** | Gateway of Tally > Import > Vouchers. The only format **Push to Tally** can send, because the gateway takes XML. |
| **Excel** | Tally's own sample workbooks: *All Accounting Masters* (Ledger, Group, Cost Category, Cost Centre) and *Accounting Vouchers*. Every column header comes from the Read Me sheet of those templates, and the export invents none. Sign is a word here: the amount is the magnitude, and `Dr` or `Cr` sits in the next column. A voucher is a run of rows, the first carrying its own fields and the rest leaving them blank. |

The Excel workbooks carry accounting masters and accounting vouchers. Units,
stock groups and stock items are not in Tally's accounting templates, so an item
a voucher names has to already exist in the company; the XML export creates
them.

**The order is not a preference.** Tally refuses a voucher that names a ledger,
unit or stock item it has not yet seen, and it stops the whole file at the first
line it cannot read. Masters first is the difference between one refused line and
a refused import.

**Push to Tally** does the same thing over the network, masters first, and stops
if the masters fail rather than sending vouchers into a company that has no
ledgers for them. It sends a batch at a time (250 masters, 200 vouchers) and
records every voucher Tally takes, so a second push sends only what is new or
changed.

One push at a time goes into a Tally company. Two at once, the hourly sync and a
person pressing the button, would each decide the same vouchers are new before
either had recorded them, and Tally would take both copies. A second push waits
a few seconds, then stops with *Another push is running* and sends nothing. Once
it does start, it checks the sync record again and leaves out whatever another
push recorded while its file was being built.

A push that could not connect, or that Tally was too busy to serve, is tried
again a few times, because nothing of it can be in Tally. A push Tally received
and never answered is **not** sent again: a large import that outlasts the wait
looks exactly like that, and Tally may still be working through it. The
connector asks Tally which of that batch it now holds, records those as sent,
and leaves the rest marked *Unknown Result* for a person to check, so nothing is
posted twice.

**A result per record (experimental, off by default).** Tally answers an import
with totals and a line of text per refusal that names no record, so a refused
voucher is found by asking Tally afterwards what it holds. *Ask Tally for a
result per record* in Tally Settings sends each push with a small TDL response
report, and Tally then says what became of every master and voucher: created,
altered, or refused with its own words, plus the master id of a voucher it
took. The sync ledger records each voucher's own outcome, and refused masters
are named without being resent one at a time.

The answer is trusted only when it names every record that was sent. Anything
less, including a Tally that ignores the report, is read exactly as it is read
with the setting off. The report has not yet been run against a live TallyPrime
by this project, so try it on a test company first.

Each row has its own **XML** and **Push** buttons if you only need one area.

---

## Check it before Tally does

![Validation and errors](docs/screenshots/validation.png)

**Validation & Errors** generates the export, reads it back and holds it against
Tally's rules. Nothing is written to Tally and nothing is attached to a log.

Findings come in three severities, grouped by check - 465 party lines missing a
bill reference is one problem to fix, not 465 rows to read:

| Severity | Means |
|---|---|
| **Stops the import** | Tally aborts at this line and everything after it is lost. |
| **Line refused** | Tally accepts the file and refuses this line. |
| **Books wrong** | It imports cleanly and the books are wrong - a GST ledger outside *Duties & Taxes* is missing from GSTR-1, and nothing anywhere reports it. |

Where the subject is an ERPNext document, it is a link straight to the record.

**GSTINs are checked too**, because Tally takes a party's GSTIN as given: a
mistyped character, a PAN in the GSTIN field, lower case, or a number registered
in a state other than the address's all import cleanly and surface later as an
invoice the buyer cannot claim. Each is a *Books wrong* finding on the ledger or
voucher that carries it. The check digit and state codes are the GST network's
own; whether the number is registered is a question only the GST portal answers.

**Ask Tally** is separate and optional: it asks the destination company what
voucher types it has and when its books begin. The two checks that need it are
skipped rather than guessed when Tally is not switched on.

A full export also validates itself. If the file it just wrote would be refused,
the job finishes as **Partial** with the reason on it - rather than reporting
success and letting you discover it in Tally's event log an hour later.

---

## Check it after Tally has it

**Reconcile with Tally** reads what Tally holds for the period and holds it
against what ERPNext sends. It writes nothing on either side, and Tally has to
be open with the company loaded.

| Section | Answers |
|---|---|
| **Ledger balances** | For every ledger the export touches, did it move in Tally by what the vouchers say? A difference is a voucher missing, posted to another ledger, rounded differently, or keyed in Tally by hand. |
| **Missing from Tally** | Which documents in the period have no voucher of their number in Tally's Day Book. |
| **Withdrawn, still in Tally** | Which documents ERPNext has cancelled or amended since Tally received them, for a person to settle in Tally. |
| **Stock** | Does each stock item hold the same quantity in Tally as in ERPNext on the To date? |

Ledgers are compared by **movement**, not balance: the closing balance at the
end of the period less the closing balance the day before it begins, or less
the opening balance when there is no From date. A ledger's opening position
depends on everything before the export began; its movement over the period
depends only on the vouchers in it, which are the vouchers this connector
sends. Anything under a paisa is not a difference; a paisa is.

**Stock** holds each stock item's quantity at the end of the To date in Tally
against ERPNext's, across every warehouse, matched the way Tally matches names. A
difference is a movement Tally has not been sent, or stock moved in Tally by hand.
Values are held to a paisa by size, because the sign Tally gives a closing stock
value has not been measured.

A ledger kept in a foreign currency is compared in the company's currency.
Tally writes both figures for it, `-$8500.00 @ ₹ 83/$ = -₹ 705500.00`, and the
one after the `=` is the one ERPNext's books are in.

---

## Long exports run in the background

Above 2,000 vouchers the work goes to a worker and the page stops waiting.

![Job details](docs/screenshots/job-details.png)

The progress is real. Each voucher the export builds ticks the count, and the
denominator is the number of rows the export will actually read. A stage with
nothing to count says so and leaves the number where it was, rather than easing a
bar over work with no rows in it.

- The header shows **`1 Sync Running · 64%`** on every page. Click it to reopen
  the details.
- Leaving the page, reloading, or opening the app in another tab does not lose
  the job - the log is the record and the browser reads it back.
- A stage that never ran is **not** ticked. A download-only export shows
  *Sending to Tally* as unreached, because it was.
- A job that stops reporting for ten minutes is shown as **stalled**, not
  running, and can be cancelled. That is what a worker that died looks like.

When it finishes you get the successful and failed counts, warnings, duration and
both files.

---

## Import from Tally

![Import from Tally](docs/screenshots/import.png)

Drop a Tally XML file, or choose one.

1. **Validate file** - does it parse, and what is in it? Answered before
   anything is written, because the alternative is finding out after half the
   customers in it have been created.
2. **Start import** - runs in the background with the same progress.

It creates customers, suppliers, items and UOMs, and writes bank clearance dates
back onto submitted Payment and Journal Entries.

New customers and suppliers go in the group ERPNext's Selling and Buying
Settings name, or the first one that is not a group: ERPNext refuses a party in
a group that has children, such as `All Customer Groups`.

The file can be what Tally writes, UTF-16 with or without its byte order mark,
or UTF-8, or a zip holding one export. A zip with two exports in it is refused
rather than guessed between, and the folders a Mac adds to a zip are passed
over. A file that declares its own entities is refused before it is read: no
Tally export has one, and it is how a file is built to exhaust a parser.

---

## Move a company from Tally

**Move from Tally** brings a company's books out of Tally into an ERPNext
company that has nothing in its ledger yet: the chart of accounts, a Customer or
Supplier for every party, and the balances as on a date, posted as opening
entries.

Two files from Tally go in. The **masters export** holds the groups, the ledgers
and their opening balances. The **day book** is optional: with it, the balances
are carried forward to its last day, which becomes the date they are as on.
Either can be UTF-16 or UTF-8, or a zip holding it.

1. **Preview** reads both files and the company they are going into, and writes
   nothing. It says what will be made, where Tally's primary groups land, and
   everything in the way, each kind of problem once with examples.
2. **Move the books** checks everything again, refuses if anything still stops
   it, and runs in the background.
3. When it finishes, every ledger's balance in ERPNext is held against Tally's,
   and any that differ are listed.

What it reads the way Tally means it, not the way it is spelt:

- **A group is what it is, whatever it is called.** Sundry Debtors renamed
  *Customers* is still where the parties are, and Duties & Taxes renamed *GST
  Dues* is still a tax group. Tally keeps the original name on the group, and
  that is what is read. A group's place in ERPNext comes from its own nature in
  Tally, so a group a company invented lands as correctly as one Tally made.
- **An item invoice balances.** Its sales or purchase ledger is posted inside the
  stock line, not beside the party and the taxes.
- **The latest details win.** Tally keeps a party's GST registration and address
  as dated revisions; the one in force is the one read. A master Tally wrote
  twice is read once, keeping what either copy filled in.
- **Cancelled and optional vouchers are left out**, because Tally's own trial
  balance leaves them out.

What it tidies, saying so in the preview each time:

- A PAN that is not one, such as a TAN in Tally's income tax number field, is
  left off the party.
- A GSTIN that fails its check digit is left off, and the party is imported as
  unregistered. A GSTIN that checks out sets the state on the address, because it
  is the state the GST network has the party registered in.
- A state is spelt the way the GST network spells it, and a phone number loses
  the invisible marks and the leading apostrophe a spreadsheet adds.

What it decides, and why:

- **Only an empty company.** These balances added to somebody else's would be
  wrong in a way nothing reports.
- **The year's income and expense become one figure.** A move carries the balance
  sheet; the result for the period is posted once, to *Profit & Loss A/c*, and
  the reconciliation checks it there.
- **A party is a party, not an account.** A ledger under Sundry Debtors becomes a
  Customer, and its balance a posting to the receivable account with the
  Customer named, so ERPNext's ageing and statements work.
- **A difference in Tally's own opening balances is carried, not refused.**
  Tally allows one and shows it on its balance sheet. It stays in Temporary
  Opening, and the result says how much, for somebody to clear.

Before it starts, it checks the company: a fiscal year covering the date, the
date after any freeze on the accounts and no earlier than the day book's last
day, a Temporary Opening account, receivable and payable accounts, and a customer
and supplier group that is not a group of groups. One move runs into a company
at a time.

There is no undo button. The log lists every record the move made, in the
order it made them, so taking it out again is a list rather than a search.

---

## Vouchers keyed in Tally

ERPNext is the book of record and Tally receives it, but somebody still keys
vouchers straight into Tally: a receipt taken at the counter, a journal the
auditor asked for. **From Tally** brings those back into a list where a person
decides what each becomes. Nothing reaches ERPNext's ledger unseen.

1. **Read from Tally.** The first time, choose the date to bring vouchers back
   from; vouchers before it are left alone. After that each read asks Tally's
   change counter first, and reads only the vouchers changed since the last one,
   which Tally filters itself. A quiet day costs one small request.
2. **Decide.** Each voucher shows its lines as Tally holds them and what each
   ledger is in ERPNext. **Make a draft** creates the draft for you to check and
   submit; **Reject** records why.

| In Tally | Becomes |
|---|---|
| A Journal, Payment, Receipt or Contra | a draft Journal Entry, a Bank or Cash Entry where a bank or cash ledger is on it |
| A Sales voucher with stock items | a draft Sales Invoice |
| A Purchase voucher with stock items | a draft Purchase Invoice, with the supplier's bill number and date from Tally's reference |
| A Credit Note with stock items | a draft Sales Invoice return |
| A Debit Note with stock items | a draft Purchase Invoice return |

**An invoice from Tally** carries its stock items with their quantities, unit
and the rate that makes Tally's amount, so a discount keyed in Tally is kept, and
each item goes to the income or expense account of the ledger Tally put it on.
What is left of the voucher's ledgers becomes its taxes and charges: a tax
account by its rate on the net total, which is how ERPNext and India Compliance
expect GST, anything else, such as freight, by its amount, and the company's
round-off account as the rounding. ERPNext then works the invoice out itself,
and **the draft is kept only if its total is Tally's to the paisa**; otherwise
nothing is made and the two totals are shown, which usually means an item's tax
template disagrees with the rate Tally charged. The invoice does not move stock:
it books the sale or purchase as Tally did, and the goods move in ERPNext the
way they always do there.

**A credit or debit note from Tally** is made the same way, as a return: its
quantities are negative and so is its total, as ERPNext keeps them. Where the
customer's or supplier's line in Tally settles a bill (*Agst Ref*) that names an
invoice ERPNext has, submitted and for the same party, the return is made
against that invoice and lowers what is outstanding on it. A bill this
connector sent is named after the ERPNext invoice; a bill opened by an invoice
keyed in Tally and approved here is found by Tally's number. A note against a
bill ERPNext does not know stands on its own, and can be matched to an invoice
later with Payment Reconciliation.

What it tells apart:

- **What this connector sent** is known by its number, its GUID or Tally's id
  for it, from the sync record. Where Tally renumbered it, a voucher of the same
  date and value as one sent is taken as that one. These are listed as *Sent
  from ERPNext*, so an edit made to them in Tally shows.
- **A ledger or stock item ERPNext does not have** stops that voucher, named,
  until the account, party or Item exists in ERPNext. So does a unit that is not
  a UOM there, or one the item has no conversion for. An invoice for cash, with
  no customer or supplier on it, and a line going the wrong way for its
  voucher, such as a return keyed on a sales voucher, are stopped the same way,
  to be entered in ERPNext by hand.
- **Not supported**, to be entered in ERPNext by hand: a sales, purchase,
  credit note or debit note voucher with no stock items, stock vouchers, and
  any other voucher type.
  The Sales, Purchase, Credit Note and Debit Note types are the ones named in
  Settings. A bill reference
  on a payment or receipt to an invoice this connector sent becomes a reference
  to that invoice on the draft.
- **Changed or cancelled in Tally** after a voucher was approved or sent is
  flagged for somebody to settle in ERPNext.

**Ledgers and stock items made in Tally come back the same way.** The same read
asks Tally's master change counter and brings back every ledger and stock item
created or changed since, and lists each one ERPNext has not got under *Ledgers
and items*, with what approving makes of it:

| In Tally | Becomes |
|---|---|
| A ledger under Sundry Debtors | a Customer, with its GSTIN, PAN, address and contact tidied as on a move |
| A ledger under Sundry Creditors | a Supplier, the same way |
| Any other ledger | an Account, under the account of its group's name, or the nearest group above it that ERPNext has |
| A stock item | an Item, in the item group of its stock group's name, with its unit and HSN code |

Where a ledger belongs is read from Tally's tree of groups by what each group is,
so a renamed Sundry Debtors still holds the customers. An item whose unit is not
a UOM in ERPNext, or whose HSN code India Compliance would refuse, is stopped
with the reason. Approving makes the record with the approver's own permission,
and every voucher waiting is mapped again straight after, so one stopped for
want of that ledger is ready without another read. **Check again** does the same
after something is made in ERPNext by hand.

**An approved voucher does not go back to Tally.** Its draft is put on the sync
record as already in Tally, the outcome nothing is ever sent for.

A voucher **deleted** in Tally leaves no change to see and is not noticed here.
Reading takes the roles that run an export; deciding takes the roles that change
settings, and the draft is made with the approver's own permission on Journal
Entry, Sales Invoice or Purchase Invoice.

---

## Sync history

![Sync history](docs/screenshots/history.png)

Every export and import, in one list, newest first - company, range, status,
record counts, failures, duration. **Details** reopens the full panel with the
stages and the files.

Nothing is deleted. A cancelled job keeps saying it was cancelled and by whom.

---

## Settings

![Settings](docs/screenshots/settings.png)

- **Tally connection**: host, port, the company name as Tally spells it, and the
  master **Sync** switch.
- **Export options**: format, and what happens when Tally already holds what you
  are sending.
- **What a full export includes**: untick an area to leave it out of the
  complete export. The per-area buttons still work.
- **Voucher mappings**: what each ERPNext document becomes in Tally. These must
  match voucher types your company actually has.
- **Ledger mappings**: where amounts land when ERPNext names no account.
- **Scheduled sync**: automatic pushes, and which side wins on bank
  reconciliation.

**The sync switch is at the top of every page.** Off, the server refuses every
export and import - a scheduled run and a stray API call hit the same rule the
buttons do. It is there so whoever is watching a sync go wrong can stop it
without finding a settings page.

---

## Who can do what

| | Roles |
|---|---|
| Run an export, download XML, view history | System Manager, Accounts Manager, **Accounts User** |
| Change settings, import from Tally | System Manager, Accounts Manager |

Running an export is clerical. Changing which ledger the books land in, and
writing into the ledger from a file, are not.

Every endpoint checks the role, and the company is checked against the caller's
own permissions rather than defaulted from whatever the database returns first.

---

## Things worth knowing

These are Tally's rules, learned the hard way. They explain most of what the app
does that looks fussy. The website keeps
[the same rules in plain language](https://klyonix.com/tally/#rules).

**Tally has no upsert.** Importing the same file twice with `Create` adds a
second voucher; `Alter` fails on a voucher Tally has never seen. Neither is right
for both, so it is a setting somebody chooses. The voucher number is the ERPNext
document name, which is what an `Alter` addresses a voucher by and what ties a
Tally voucher back to its source.

**A masters file is finished only when Tally.imp says `Errors: 0`.** Tally stops
a masters file at the first line it refuses and reports `Created: 17` for the
records before it, which reads like success. Every voucher after that fails on
a ledger that was never created, and nothing on the voucher side is wrong.
Import masters, read the summary, and only then import vouchers.

**Tally identifies a stock item by its name.** Two ERPNext items sharing an
`item_name` would be one item in Tally holding both their stock. Where that
happens, both fall back to their **item code**, which is the only thing ERPNext
holds that tells them apart.

**Tally holds one ledger per name.** It compares names without case or
punctuation, so a customer and a supplier both called *Acme Industries*, two
customers called *Acme Industries* and *ACME-Industries*, or a party named like
an account, would be one ledger in Tally carrying both. Each gets its own. The
first keeps the name, customers before suppliers before employees and the
oldest record first, so a ledger already in Tally keeps its history. A party of
another kind is told apart by its kind, `Acme Industries (Supplier)`, and a
second of the same kind by its id. **Validation** lists every party whose
ledger is not called what the party is.
**A company that integrates accounts with inventory takes no line on a stock
ledger.** It values stock from its items and refuses any voucher line on a
ledger under Stock-in-Hand, which is what the journals built for Stock Entries,
Purchase Receipts and other stock documents post to. **Ask Tally** reads whether
the company is integrated, and Validation names every such ledger before Tally
refuses it. Either switch the integration off in that company, or keep those
documents out of the export.

**A Journal excludes cash and bank ledgers** unless *Allow Cash Accounts in
Journals* is on. So money moving between cash and bank is a **Contra**, money in
is a **Receipt**, money out is a **Payment**, and only what touches neither is a
Journal.

**`/` is Tally's compound-unit separator.** A UOM called `Meter/Second` is read
as a compound unit and refused, taking the file with it. Unit symbols are
sanitised, and the same function names the unit on the master, on the stock item
and in every quantity - so the three cannot disagree.

**GST is read from ERPNext's own GST accounts**, placed under *Duties & Taxes*
with a duty head. That is the only place Tally reads them from when it builds a
return; a GST ledger anywhere else imports perfectly and is missing from GSTR-1.

**Every document that posts reaches Tally.** Sales and purchase invoices,
payments and journals have readers of their own. Everything else that posts to
ERPNext's general ledger goes as a Journal built from the entries it made there:
Expense Claims, Stock Entries, Purchase Receipts, Delivery Notes and Stock
Reconciliations under perpetual inventory, Landed Cost Vouchers, and whatever
ERPNext adds that posts. The only document left out is the Period Closing
Voucher, because Tally closes its own year. The export is checked against that
ledger, not against what was sent, which is what catches a document type nothing
reads.

**Stock moves in Tally as it moves in ERPNext** with *Send stock movements* on
in Tally Settings. Off by default. Stock Entries and Stock Reconciliations go as
**Stock Journals**: what left each warehouse on the out side, what arrived on
the in side, and a count as the difference it made against the books. A Stock
Journal posts to no ledger, so the money of these documents still travels on the
journals above and every ledger stays exact. It is the one inventory voucher
whose shape has been measured on a live TallyPrime.

With the same setting, each stock item carries its **opening stock**: what it
held the day before the export's first voucher, the same date the ledgers'
opening balances are taken at, by warehouse when godowns are on. An export with
no From date sends no openings, because every movement since the books began is
in it.

Purchase Receipts and Delivery Notes are not sent as notes. Their stock moves in
Tally with the invoice that bills them, which carries its items; sending the note
too would move it twice unless Tally ties the invoice to the note by a tracking
number, and that import has not been tried on a live Tally. A receipt or a
delivery not yet invoiced is therefore not in Tally's stock yet.

With godowns off every warehouse is Tally's one location, so a transfer between
two warehouses moves nothing and is not sent. Batches are not sent yet. An
accounting-only company, with *Send item detail on vouchers* off, gets no Stock
Journals at all. The Excel package leaves them out, because Tally's accounting
voucher template has no columns for them.

**Rounding follows ERPNext.** Where rounding is on, the party is posted the
*rounded* total and the difference goes to Round Off - the same entry ERPNext
made, so a receipt clears the bill exactly.

---

## Known limits

- **TDS is booked net.** ERPNext credits the supplier gross and debits the
  deduction back on the same account; this posts the net once. Same ledger, same
  net, same outstanding - a presentation difference, not an accounting one.
- **Memory grows with the vouchers validated.** The export is written, read back
  and split a record at a time, but the validator holds a model of every voucher
  it checks: 26,000 vouchers peak at about 360 MB, 52,000 at about 550 MB. Export
  a very large company a year at a time if its worker has less.
- **Cancelled documents are never exported**, and no submitted document is
  silently dropped - both are asserted against ERPNext's own general ledger.

The website lists [the limits that matter to someone choosing it](https://klyonix.com/tally/#limits).

---

## Development

```bash
# the whole suite
bench --site your-site.local run-tests --app tally_erpnext_connector

# the offline half needs no site at all
python -m unittest tally_erpnext_connector.tests.test_render \
                   tally_erpnext_connector.tests.test_validate \
                   tally_erpnext_connector.tests.test_reimport \
                   tally_erpnext_connector.tests.test_excel

# golden files: the rendered XML of 12 scenarios, byte for byte
python -m tally_erpnext_connector.tally.golden --check
python -m tally_erpnext_connector.tally.golden --write   # after a deliberate change

# the dashboard
cd frontend && yarn && yarn dev     # or yarn build
```

The layered part is the point:

```
                                   ┌──▶ render ──▶ XML
ERPNext ──▶ extract ──▶ model ──────┼──▶ excel  ──▶ XLSX
                          │         │
                          └────▶ validate ──▶ report
```

`tally/extract/` is the only package that imports `frappe`: one module for
reading ERPNext's tables, one for the names Tally knows things by, one for the
masters, and one each for invoices, payments and journals. Everything
downstream - the model, the validator, the renderer - is pure, so a scenario runs
against a JSON fixture in milliseconds with no site and no Tally. `tally/read.py`
reads XML back into the model, which is what lets the validator check a file that
has already been written.

Tally-specific facts discovered along the way are recorded in
`tally/render.py::ASSUMPTIONS` rather than left for the next person to rediscover.

## Contributing

Changes reach `develop` through pull requests, one feature or fix each, with
conventional commit titles. See [CONTRIBUTING](.github/CONTRIBUTING.md), and
[SECURITY](SECURITY.md) for reporting a vulnerability privately. The website's
[Contribute section](https://klyonix.com/tally/#contribute) is the short version.

---

[AGPL-3.0](LICENSE) · [Website](https://klyonix.com/tally/) · [KlyONIX Tech](https://klyonix.com)
