"""
Moving a company's books from Tally into an empty ERPNext company.

Two files from Tally go in: its masters export, which holds the groups, the
ledgers and their opening balances, and optionally its day book for the period
since. What comes out is the chart of accounts, a Customer or Supplier for
every party ledger, and the balances as on a date, posted as opening entries
and then checked against Tally's own figures one ledger at a time.

The work is the plan in `tally/plan.py` and the importer in `utils/importer.py`.
This is the door onto them: **preview** builds the plan and says everything
wrong with it and with the company it is going into, writing nothing; **start**
builds it again, refuses if anything blocks it, and hands it to a worker. The
preview somebody approved and the import that runs are the same object made by
the same code, so the one cannot promise what the other will not do.
"""

from __future__ import annotations

import hashlib
import zipfile
from collections import Counter
from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import cint, getdate, now_datetime

from tally_erpnext_connector.api.export import ADMIN_ROLES, _require, _require_sync_enabled, _resolve_company
from tally_erpnext_connector.api.import_data import _file_bytes
from tally_erpnext_connector.api.jobs import MOVE, MOVE_STAGES, TERMINAL, JobReporter

# How many examples of one kind of finding the preview shows. The count is the
# true total either way.
EXAMPLES = 5


class _Files:
	"""The two exports, read once into a plan."""

	def __init__(self, masters_url, vouchers_url=None):
		from tally_erpnext_connector.tally.books import iter_vouchers, read_groups_and_ledgers, source_company
		from tally_erpnext_connector.tally.plan import build_plan
		from tally_erpnext_connector.tally.stream import UnsafeExport

		try:
			self.masters_doc, masters = _file_bytes(masters_url)
			groups, ledgers, removed = read_groups_and_ledgers(masters)
			self.source = {"masters": source_company(masters)}
			vouchers = []
			if vouchers_url:
				self.vouchers_doc, day_book = _file_bytes(vouchers_url)
				vouchers = list(iter_vouchers(day_book))
				self.source["vouchers"] = source_company(day_book)
			else:
				self.vouchers_doc = None
		except (UnsafeExport, zipfile.BadZipFile) as e:
			frappe.throw(str(e))
		except frappe.ValidationError:
			raise
		except Exception as e:
			# lxml's own words, which name the line and column.
			frappe.throw(_("This is not an export Tally would have written: {0}").format(str(e)))

		self.groups, self.ledgers = groups, ledgers
		self.plan = build_plan(groups, ledgers, vouchers)
		self.removed = dict(removed)


def _grouped(findings):
	"""One row per kind of finding, most serious first, with a few examples."""
	rank = {"blocking": 0, "warning": 1, "note": 2}
	groups = {}
	for f in findings:
		row = groups.setdefault(
			(f.severity, f.check),
			{"severity": f.severity, "check": f.check, "count": 0, "examples": []},
		)
		row["count"] += 1
		if len(row["examples"]) < EXAMPLES:
			row["examples"].append({"subject": f.subject, "detail": f.detail})
	return sorted(groups.values(), key=lambda r: (rank.get(r["severity"], 9), -r["count"], r["check"]))


def _summary(files, company, as_on, findings):
	from tally_erpnext_connector.tally.books import EXPENSE, INCOME

	plan = files.plan
	closing = plan.closing()
	root_of = {a.name: a.root_type for a in plan.accounts}
	kinds = Counter(p.kind for p in plan.parties)
	result = sum((v for k, v in closing.items() if root_of.get(k) in (INCOME, EXPENSE)), Decimal("0"))
	return {
		"company": company,
		"as_on": str(as_on) if as_on else None,
		"source": files.source,
		"files": {
			"masters": files.masters_doc.file_name,
			"vouchers": files.vouchers_doc.file_name if files.vouchers_doc else None,
		},
		"counts": {
			"groups": sum(1 for a in plan.accounts if a.is_group),
			"ledgers": sum(1 for a in plan.accounts if not a.is_group),
			"customers": kinds.get("Customer", 0),
			"suppliers": kinds.get("Supplier", 0),
			"vouchers": plan.vouchers,
			"postings": plan.postings,
			"skipped_vouchers": plan.unposted,
			"balances": len(closing),
		},
		"period": {
			"from": str(plan.first_date) if plan.first_date else None,
			"to": str(plan.last_date) if plan.last_date else None,
		},
		"trial_balance": str(plan.trial_balance()),
		"profit_and_loss": str(result),
		"top_groups": [
			{"name": a.name, "root_type": a.root_type, "account_type": a.account_type}
			for a in plan.accounts
			if a.is_group and not a.parent
		],
		"removed": files.removed,
		"findings": _grouped(findings),
		"blocking": sum(1 for f in findings if f.severity == "blocking"),
		"can_import": not any(f.severity == "blocking" for f in findings),
	}


def _check(files, company, as_on):
	from tally_erpnext_connector.utils.importer import readiness

	return list(files.plan.findings) + readiness(company, as_on, files.plan)


@frappe.whitelist(methods=["POST"])
def preview(masters_url: str, company: str, as_on: str | None = None, vouchers_url: str | None = None):
	"""What moving these files into this company would do, and everything in the way. Writes nothing."""
	_require(ADMIN_ROLES)
	company = _resolve_company(company)
	files = _Files(masters_url, vouchers_url)
	as_on = as_on or _suggested_date(files.plan)
	return {"success": True, **_summary(files, company, as_on, _check(files, company, as_on))}


def _suggested_date(plan):
	"""The day the day book ends on, which is the date its balances are as on."""
	return str(plan.last_date) if plan.last_date else None


def _active(company):
	"""A move into this company that is still running, if there is one."""
	from tally_erpnext_connector.api.jobs import _stalled

	for row in frappe.get_all(
		"Tally Import Log",
		filters={"import_type": MOVE, "company": company, "status": ("not in", TERMINAL)},
		fields=["name", "status", "modified", "started_at"],
	):
		if not _stalled(row):
			return row.name
	return None


@frappe.whitelist(methods=["POST"])
def start(
	masters_url: str,
	company: str,
	as_on: str,
	vouchers_url: str | None = None,
	with_addresses: int | str = 1,
):
	"""Check again, then hand the move to a worker and answer with a log to watch.

	Checked again here rather than trusting the preview, because the company
	may have changed since somebody looked at it, and because a caller does
	not have to have looked at all.
	"""
	_require(ADMIN_ROLES)
	_require_sync_enabled()
	company = _resolve_company(company)
	if not as_on:
		frappe.throw(_("Choose the date the balances are as on."))
	files = _Files(masters_url, vouchers_url)
	findings = _check(files, company, as_on)
	blocking = [f for f in findings if f.severity == "blocking"]
	if blocking:
		shown = "; ".join(f"{f.subject}: {f.detail}" for f in blocking[:5])
		if len(blocking) > 5:
			shown = _("{0}; and {1} more").format(shown, len(blocking) - 5)
		frappe.throw(_("This cannot be moved yet. {0}.").format(shown), title=_("Not ready"))
	running = _active(company)
	if running:
		frappe.throw(_("A move into {0} is already running: {1}.").format(company, running))

	log = frappe.new_doc("Tally Import Log")
	log.import_type = MOVE
	log.status = "Pending"
	log.stage = "Queued"
	log.company = company
	log.file_name = ", ".join(
		n for n in (files.masters_doc.file_name, files.vouchers_doc and files.vouchers_doc.file_name) if n
	)[:140]
	log.file_attachment = masters_url
	log.imported_at = log.started_at = now_datetime()
	log.validation_summary = frappe.as_json(_grouped(findings))
	log.insert(ignore_permissions=True)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit - the queued job reads this row

	job = frappe.enqueue(
		"tally_erpnext_connector.api.move.run",
		queue="long",
		timeout=6 * 3600,
		log_name=log.name,
		masters_url=masters_url,
		vouchers_url=vouchers_url,
		company=company,
		as_on=str(getdate(as_on)),
		with_addresses=cint(with_addresses),
	)
	frappe.db.set_value(
		"Tally Import Log", log.name, {"job_id": getattr(job, "id", None)}, update_modified=False
	)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit - the queued job reads this row
	return {"success": True, "log": log.name, "kind": "import", "queued": True}


def _lock_name(company):
	return "tally_move_" + hashlib.sha256(company.encode()).hexdigest()[:16]


def run(log_name, masters_url, company, as_on, vouchers_url=None, with_addresses=1):
	"""The worker: the chart, the parties, the balances, and the proof.

	Commits as it goes, because a chart of several hundred accounts and a few
	thousand parties is more than one transaction should hold. So a run that
	fails part way leaves what it made in place, and the log lists every
	record it made, in the order it made them, for whoever has to decide what
	to do about it.
	"""
	from frappe.utils.file_lock import LockTimeoutError
	from frappe.utils.synchronization import filelock

	from tally_erpnext_connector.utils import importer

	reporter = JobReporter("Tally Import Log", log_name, MOVE_STAGES)
	created = []
	outcome = {"created": created}
	try:
		with filelock(_lock_name(company), timeout=5):
			reporter.start()
			reporter.at("Reading Files")
			files = _Files(masters_url, vouchers_url)
			plan = files.plan

			reporter.at("Checking")
			findings = _check(files, company, as_on)
			blocking = [f for f in findings if f.severity == "blocking"]
			if blocking:
				raise frappe.ValidationError("; ".join(f"{f.subject}: {f.detail}" for f in blocking[:5]))
			warnings = [f for f in findings if f.severity == "warning"]
			reporter.warn(len(warnings))
			# One tick per account, per party and per balance posted, so the bar
			# moves with the work. The balances are counted from the plan: the
			# rows themselves are not built until the accounts exist.
			total = len(plan.accounts) + len(plan.parties) + len(plan.closing())
			reporter.at("Making Accounts", processed=0, total=total)

			accounts, made_accounts = importer.ensure_chart(
				company, plan, tick=reporter.tick, created=created
			)
			frappe.db.commit()  # nosemgrep: frappe-manual-commit - a long import commits in batches

			reporter.at("Making Parties")
			made, parties = importer.ensure_parties(
				plan, company, with_addresses=bool(cint(with_addresses)), tick=reporter.tick, created=created
			)
			frappe.db.commit()  # nosemgrep: frappe-manual-commit - a long import commits in batches

			reporter.at("Posting Balances")
			opening = importer.load_opening(company, plan, as_on, accounts, parties, tick=reporter.tick)
			created.extend(("Journal Entry", name) for name in opening["entries"])

			reporter.at("Reconciling")
			differ = importer.reconcile(company, plan, as_on, accounts, parties, opening["profit_and_loss"])

			outcome.update(
				{
					"accounts": made_accounts,
					"customers": made["Customer"],
					"suppliers": made["Supplier"],
					"entries": opening["entries"],
					"balances": opening["rows"],
					"profit_and_loss": str(opening["profit_and_loss"]),
					"temporary_opening": opening["temporary"],
					"left_in_temporary_opening": str(opening["residual"]),
					"differences": differ,
				}
			)
			_save(log_name, outcome)
			status = "Partial" if differ else "Success"
			error = (
				_(
					"{0} ledgers hold a different balance in ERPNext from Tally's. They are listed in the result."
				).format(len(differ))
				if differ
				else None
			)
			reporter.finish(status, error=error, records=len(created))
			return {"success": not differ, "log": log_name, **outcome}
	except LockTimeoutError:
		reporter.finish("Failed", error=_("Another move into {0} is running.").format(company))
		return {"success": False, "log": log_name}
	except Exception as e:
		frappe.db.rollback()
		frappe.log_error(frappe.get_traceback(), "Tally ERPNext Connector: move from Tally")
		outcome["error"] = str(e)
		_save(log_name, outcome)
		reporter.finish("Failed", error=e, records=len(created))
		return {"success": False, "log": log_name, "error": str(e)}


def _save(log_name, outcome):
	try:
		frappe.db.set_value(
			"Tally Import Log", log_name, "summary", frappe.as_json(outcome), update_modified=False
		)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit - the result outlives a failed run
	except Exception:
		frappe.log_error(frappe.get_traceback(), "Tally ERPNext Connector: move result")
