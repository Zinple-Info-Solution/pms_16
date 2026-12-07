# Copyright (c) 2026, admin and contributors
import frappe
from frappe import _
from frappe.model.document import Document


class UnitAmenity(Document):
    pass


def validate_amenity_rows(doc, table="amenities"):
    """One row per amenity (use Qty for several pieces), and Qty at least 1."""
    seen = set()
    for row in doc.get(table) or []:
        if row.amenity in seen:
            frappe.throw(
                _("Amenities row #{0}: {1} is already listed. Use Qty for more than one.").format(
                    row.idx, frappe.bold(row.amenity)
                )
            )
        seen.add(row.amenity)
        if (row.qty or 0) < 1:
            frappe.throw(_("Amenities row #{0}: Qty must be at least 1.").format(row.idx))


def get_amenities(doctype, name):
    """Amenity rows of a Unit or Unit Template, in table order."""
    if not name:
        return []
    return frappe.get_all(
        "Unit Amenity",
        filters={"parent": name, "parenttype": doctype, "parentfield": "amenities"},
        fields=["amenity", "qty", "condition", "remarks"],
        order_by="idx",
    )
