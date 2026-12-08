"""Move In / Move Out now take several units (a Units table) instead of one
Unit field. Copy each record's old unit into the table and onto its
checklist, meter and attachment rows, and link Move Out units to the
make-ready Work Order created for them. Safe to run again."""

import frappe

CHILD_TABLES = ("Move In Checklist Item", "Move In Meter Reading", "Move Checklist Attachment")


def execute():
    for doctype in ("Move In", "Move Out"):
        if not frappe.db.has_column(doctype, "unit"):
            continue  # a site that never had the old field
        rows = frappe.db.sql(
            f"""
            SELECT d.name, d.unit FROM `tab{doctype}` d
            WHERE IFNULL(d.unit, '') != ''
              AND NOT EXISTS (SELECT 1 FROM `tabMove Unit` mu
                              WHERE mu.parent = d.name AND mu.parenttype = %s)
            """,
            doctype,
            as_dict=True,
        )
        for row in rows:
            work_order = None
            if doctype == "Move Out":
                work_order = frappe.db.get_value(
                    "Work Order",
                    {"is_make_ready": 1, "unit": row.unit, "description": ["like", f"%({row.name})%"]},
                    "name",
                )
            frappe.get_doc({
                "doctype": "Move Unit",
                "parent": row.name,
                "parenttype": doctype,
                "parentfield": "units",
                "idx": 1,
                "unit": row.unit,
                "unit_type": frappe.db.get_value("Unit", row.unit, "unit_type"),
                "work_order": work_order,
            }).db_insert()
            frappe.db.set_value(doctype, row.name, "unit_list", row.unit, update_modified=False)
            for child in CHILD_TABLES:
                frappe.db.sql(
                    f"""UPDATE `tab{child}` SET unit = %s
                        WHERE parent = %s AND parenttype = %s AND IFNULL(unit, '') = ''""",
                    (row.unit, row.name, doctype),
                )
