# Copyright (c) 2026, admin and contributors
import frappe
from frappe import _
from frappe.model.document import Document


class PropertyLead(Document):

    def validate(self):
        self.validate_units()
        if self.status == "Accepted" and not self.tenant and not self.phone:
            frappe.throw(_("Add a Phone number before accepting the lead. It becomes the tenant's mobile number."))

    def on_update(self):
        if self.status == "Accepted" and not self.tenant:
            self.create_tenant()

    def create_tenant(self):
        """An accepted lead becomes a Tenant. Reuse an existing tenant with the
        same mobile number (Tenant rejects duplicate mobiles) instead of failing."""
        tenant = frappe.db.get_value("Tenant", {"mobile_no": self.phone}, "name")
        if tenant:
            frappe.msgprint(
                _("Linked existing Tenant {0}, which has the same mobile number.").format(frappe.bold(tenant)),
                alert=True,
            )
        else:
            doc = frappe.get_doc({
                "doctype": "Tenant",
                "full_name": self.lead_name,
                "mobile_no": self.phone,
                "email": self.email,
                "notes": _("Created from Property Lead {0}").format(self.name),
            }).insert()
            tenant = doc.name
            frappe.msgprint(
                _("Tenant {0} created from this lead.").format(frappe.bold(tenant)),
                indicator="green", alert=True,
            )
        self.db_set("tenant", tenant)

    def validate_units(self):
        if self.interested_units and not self.property:
            frappe.throw("Select a Property before choosing units.")

        for row in self.interested_units or []:
            unit_property = frappe.db.get_value("Unit", row.unit, "property")
            if unit_property != self.property:
                frappe.throw(
                    f"Unit <b>{row.unit}</b> belongs to property <b>{unit_property}</b>, "
                    f"not <b>{self.property}</b>."
                )

    def after_insert(self):
        self.send_auto_reply()

    def send_auto_reply(self):
        if not self.email:
            return
        try:
            units = ", ".join(row.unit for row in self.interested_units or [])
            interest = f"{self.property} ({units})" if units else self.property
            frappe.sendmail(
                recipients=[self.email],
                subject="Thanks for your interest!",
                message=(
                    f"<p>Hi {self.lead_name},</p>"
                    f"<p>Thanks for reaching out"
                    f"{' about ' + interest if interest else ''}. "
                    f"One of our leasing agents will contact you shortly to arrange a site visit.</p>"
                ),
                delayed=True,
            )
        except Exception:
            frappe.log_error(frappe.get_traceback(), f"Lead auto-reply failed: {self.name}")
