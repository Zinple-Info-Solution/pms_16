# Copyright (c) 2026, admin and contributors
import frappe
from frappe import _
from frappe.model.document import Document


class SiteVisit(Document):

    def validate(self):
        self.validate_units()

    def validate_units(self):
        seen = set()
        for row in self.units or []:
            if row.unit in seen:
                frappe.throw(_("Unit {0} is added more than once.").format(frappe.bold(row.unit)))
            seen.add(row.unit)

            if self.property:
                unit_property = frappe.db.get_value("Unit", row.unit, "property")
                if unit_property != self.property:
                    frappe.throw(
                        _("Unit {0} belongs to property {1}, not {2}.").format(
                            frappe.bold(row.unit), frappe.bold(unit_property), frappe.bold(self.property)
                        )
                    )
