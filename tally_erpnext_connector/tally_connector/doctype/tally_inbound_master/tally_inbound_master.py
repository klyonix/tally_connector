"""A ledger or stock item created in Tally that ERPNext has not got, waiting for a person.

Approving makes the Customer, Supplier, Account or Item, with the approver's
own permission. A voucher stopped for want of it is looked at again straight
after, so it can go through without another read of Tally.
"""

from frappe.model.document import Document


class TallyInboundMaster(Document):
	pass


def on_doctype_update():
	import frappe

	frappe.db.add_index("Tally Inbound Master", ["tally_company", "guid"])
