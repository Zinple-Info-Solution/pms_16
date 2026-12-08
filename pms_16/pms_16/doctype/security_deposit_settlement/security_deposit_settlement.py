# Copyright (c) 2026, admin and contributors
import frappe
from frappe.model.document import Document
from frappe.utils import flt


class SecurityDepositSettlement(Document):

    def validate(self):
        self.validate_one_per_lease()
        self.calculate_totals()

    def validate_one_per_lease(self):
        """The deposit is held once per lease, so it is settled once."""
        other = frappe.db.get_value(
            "Security Deposit Settlement",
            {"lease": self.lease, "docstatus": ["<", 2], "name": ["!=", self.name or ""]},
            "name",
        )
        if other:
            frappe.throw(
                f"Lease <b>{self.lease}</b> already has Security Deposit Settlement <b>{other}</b>."
            )

    def calculate_totals(self):
        self.total_deductions = sum(flt(d.amount) for d in (self.deductions or []))
        self.refund_amount = flt(self.deposit_amount) - flt(self.total_deductions)

    def on_submit(self):
        from pms_16.pms_16.billing import settle_security_deposit
        settle_security_deposit(self)

    def on_cancel(self):
        """Undo what submitting booked: the refund Payment Entry, the
        deductions Journal Entry and any shortfall invoice. The lease goes
        back to Notice Given (submitting had terminated it)."""
        for doctype, name in (
            ("Payment Entry", self.payment_entry),
            ("Journal Entry", self.journal_entry),
            ("Sales Invoice", self.shortfall_invoice),
        ):
            if not name or not frappe.db.exists(doctype, name):
                continue
            doc = frappe.get_doc(doctype, name)
            if doc.docstatus == 1:
                doc.flags.ignore_permissions = True
                doc.cancel()
            elif doc.docstatus == 0:
                frappe.delete_doc(doctype, name, ignore_permissions=True)

        if frappe.db.get_value("Lease Agreement", self.lease, "status") == "Terminated":
            frappe.db.set_value("Lease Agreement", self.lease, "status", "Notice Given")
