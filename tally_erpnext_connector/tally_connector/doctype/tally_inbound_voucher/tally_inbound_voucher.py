"""A voucher read back from Tally, waiting for a person to decide what it becomes in ERPNext.

Nothing here posts. Approving one makes a draft, which the person who approved
it submits like any other document; rejecting one records why. Rows are kept
whatever is decided, because a row is how the next read knows it has seen the
voucher before and whether Tally has changed it since.
"""

from frappe.model.document import Document


class TallyInboundVoucher(Document):
	pass


def on_doctype_update():
	import frappe

	frappe.db.add_index("Tally Inbound Voucher", ["tally_company", "guid"])
