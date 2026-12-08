# Copyright (c) 2026, admin and contributors
import frappe
from frappe.model.document import Document
from pms_16.pms_16.doctype.unit.unit import sync_unit_listing
from pms_16.pms_16.doctype.move_in.move_in import (
    fill_checklist_from_template,
    get_unit_ids,
    get_units_on_docs,
    validate_checklist_attachments,
    validate_unit_rows,
    validate_units,
)


class MoveOut(Document):

    def validate(self):
        validate_units(self)
        self.validate_not_moving_out_already()
        fill_checklist_from_template(self)
        validate_unit_rows(self)
        validate_checklist_attachments(self)

    def before_update_after_submit(self):
        validate_unit_rows(self, tables=("attachments",))
        validate_checklist_attachments(self)

    def validate_not_moving_out_already(self):
        """A unit leaves on one Move Out only (drafts count too)."""
        taken = get_units_on_docs("Move Out", [self.lease], docstatus=(0, 1), exclude=self.name)
        for unit in get_unit_ids(self):
            if unit in taken:
                frappe.throw(f"Unit <b>{unit}</b> is already on Move Out <b>{taken[unit]}</b>.")

    def on_update(self):
        """Notice is given the moment this draft is saved with a notice_date:
        its units go back on the market while the tenant still lives there.
        The lease itself is on notice only once every one of its units is."""
        if self.docstatus == 0 and self.notice_date:
            for unit in get_unit_ids(self):
                if frappe.db.get_value("Unit", unit, "status") == "Occupied":
                    frappe.db.set_value("Unit", unit, "status", "Notice Given")
                    sync_unit_listing(unit, "Notice Given")
            if not get_units_still_on_lease(self.lease, docstatus=(0, 1)):
                frappe.db.set_value("Lease Agreement", self.lease, "status", "Notice Given")

    def on_cancel(self):
        # Submitting put the units into make-ready (billing.on_move_out); the
        # tenant hasn't actually left, so give the units back their state.
        status = "Notice Given" if self.notice_date else "Occupied"
        for unit in get_unit_ids(self):
            if frappe.db.get_value("Unit", unit, "status") == "Under Maintenance":
                frappe.db.set_value("Unit", unit, "status", status)
                sync_unit_listing(unit, status)

        if self.settlement and frappe.db.get_value("Security Deposit Settlement", self.settlement, "docstatus") == 0:
            settlement = self.settlement
            self.db_set("settlement", None)  # unlink first, or the delete is refused
            frappe.delete_doc("Security Deposit Settlement", settlement, ignore_permissions=True)


def get_units_still_on_lease(lease, docstatus=(1,)):
    """Units of the lease that no Move Out (in these docstatuses) covers."""
    lease_units = frappe.get_all(
        "Lease Agreement Unit",
        filters={"parent": lease, "parenttype": "Lease Agreement"},
        pluck="unit_id",
        order_by="idx",
    )
    gone = get_units_on_docs("Move Out", [lease], docstatus=docstatus)
    return [u for u in lease_units if u and u not in gone]
