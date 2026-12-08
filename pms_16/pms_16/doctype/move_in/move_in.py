# Copyright (c) 2026, admin and contributors
import frappe
from frappe.model.document import Document
from pms_16.pms_16.doctype.unit.unit import sync_unit_listing


class MoveIn(Document):

    def validate(self):
        validate_units(self)
        self.validate_not_moved_in_already()
        fill_checklist_from_template(self)
        validate_unit_rows(self)
        validate_checklist_attachments(self)

    def before_update_after_submit(self):
        validate_unit_rows(self, tables=("attachments",))
        validate_checklist_attachments(self)

    def validate_not_moved_in_already(self):
        taken = get_units_on_docs("Move In", [self.lease], docstatus=(1,), exclude=self.name)
        for unit in get_unit_ids(self):
            if unit in taken:
                frappe.throw(f"Unit <b>{unit}</b> already moved in on <b>{taken[unit]}</b>.")

    def on_submit(self):
        from pms_16.pms_16.doctype.lease_agreement.lease_agreement import log_occupancy_event
        from pms_16.pms_16.portal import invite_tenant_to_portal

        for unit in get_unit_ids(self):
            frappe.db.set_value("Unit", unit, "status", "Occupied")
            sync_unit_listing(unit, "Occupied")
            log_occupancy_event(unit, "Occupied", lease=self.lease)

        if self.tenant:
            invite_tenant_to_portal(self.tenant)

    def on_cancel(self):
        for unit in get_unit_ids(self):
            if frappe.db.get_value("Unit", unit, "status") == "Occupied":
                frappe.db.set_value("Unit", unit, "status", "Reserved")
                sync_unit_listing(unit, "Reserved")


# ----------------------------------------------------------------------
# Shared by Move In and Move Out
# ----------------------------------------------------------------------
# Tables whose rows say which of the document's units they are about.
UNIT_TABLES = (
    ("condition_checklist", "Condition Checklist"),
    ("meter_readings", "Meter Readings"),
    ("attachments", "Attachments"),
)


def get_unit_ids(doc):
    return [row.unit for row in doc.get("units") or [] if row.unit]


def validate_units(doc):
    """At least one unit, no unit twice, every unit on the lease."""
    units = get_unit_ids(doc)
    if not units:
        frappe.throw("Add at least one unit.")
    repeated = sorted({u for u in units if units.count(u) > 1})
    if repeated:
        frappe.throw(f"Unit <b>{', '.join(repeated)}</b> is listed more than once.")
    if doc.lease:
        lease_units = set(frappe.get_all(
            "Lease Agreement Unit",
            filters={"parent": doc.lease, "parenttype": "Lease Agreement"},
            pluck="unit_id",
        ))
        missing = [u for u in units if u not in lease_units]
        if missing:
            frappe.throw(
                f"Unit <b>{', '.join(missing)}</b> is not part of Lease Agreement <b>{doc.lease}</b>."
            )
    doc.unit_list = ", ".join(units)


def validate_unit_rows(doc, tables=None):
    """Checklist, meter and attachment rows name their unit. With a single
    unit it's filled in; with several it has to be picked."""
    units = get_unit_ids(doc)
    for table, label in UNIT_TABLES:
        if (tables and table not in tables) or not doc.meta.has_field(table):
            continue
        for row in doc.get(table) or []:
            if not row.unit and len(units) == 1:
                row.unit = units[0]
            if not row.unit:
                frappe.throw(f"{label} row #{row.idx}: pick the Unit.")
            if row.unit not in units:
                frappe.throw(
                    f"{label} row #{row.idx}: Unit <b>{row.unit}</b> is not one of this document's units."
                )


def validate_checklist_attachments(doc):
    """Every Attachments row must point at an item on the checklist of the
    same unit."""
    items = {(row.unit, row.item) for row in doc.condition_checklist or []}
    for row in doc.attachments or []:
        if (row.unit, row.item) not in items:
            frappe.throw(
                f"Attachments row #{row.idx}: <b>{row.item}</b> is not on the condition "
                f"checklist of unit <b>{row.unit}</b>."
            )


def get_units_on_docs(doctype, leases, docstatus=(1,), exclude=None):
    """{unit: document} for the units on Move In / Move Out documents of
    these leases."""
    leases = [lease for lease in leases if lease]
    if not leases:
        return {}
    rows = frappe.db.sql(
        f"""
        SELECT mu.unit, d.name
        FROM `tab{doctype}` d
        INNER JOIN `tabMove Unit` mu
                ON mu.parent = d.name AND mu.parenttype = %(doctype)s AND mu.parentfield = 'units'
        WHERE d.lease IN %(leases)s
          AND d.docstatus IN %(docstatus)s
          AND d.name != %(exclude)s
        ORDER BY d.creation
        """,
        {"doctype": doctype, "leases": leases, "docstatus": docstatus, "exclude": exclude or ""},
    )
    return {unit: name for unit, name in rows}


DEFAULT_CHECKLIST_TEMPLATE = "Standard Move-In Checklist"


def get_default_checklist_template():
    """The standard template if it exists, else the only template there is."""
    if frappe.db.exists("Inspection Template", DEFAULT_CHECKLIST_TEMPLATE):
        return DEFAULT_CHECKLIST_TEMPLATE
    templates = frappe.get_all("Inspection Template", pluck="name", limit=2)
    return templates[0] if len(templates) == 1 else None


def fill_checklist_from_template(doc):
    """An empty checklist with a template picked gets the template's items
    for every unit, condition Good."""
    if not doc.get("checklist_template") or doc.condition_checklist:
        return
    items = frappe.get_all(
        "Inspection Template Item",
        filters={"parent": doc.checklist_template, "parenttype": "Inspection Template"},
        pluck="item_name",
        order_by="idx",
    )
    for unit in get_unit_ids(doc) or [None]:
        for item in items:
            doc.append("condition_checklist", {"unit": unit, "item": item, "condition": "Good"})
