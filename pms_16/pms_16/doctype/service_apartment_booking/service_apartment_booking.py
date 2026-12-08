# Copyright (c) 2026, admin and contributors
import frappe
from frappe.model.document import Document
from frappe.model.naming import make_autoname
from frappe.utils import flt, getdate, date_diff, today

from pms_16.pms_16.billing import ensure_item
from pms_16.pms_16.doctype.lease_agreement.lease_agreement import log_occupancy_event
from pms_16.pms_16.doctype.unit.unit import sync_unit_listing
from pms_16.pms_16.doctype.unit_amenity.unit_amenity import get_amenities, validate_amenity_rows

AMENITY_ITEM = "Amenity Damage Charges"
CHARGEABLE = ("Needs Repair", "Damaged", "Missing")


class ServiceApartmentBooking(Document):

    def validate(self):
        self.validate_dates()
        self.set_default_rate()
        self.set_amenities()
        validate_amenity_rows(self)
        self.validate_amenities_locked()
        self.calculate_total()
        self.validate_unit_available()

    def on_trash(self):
        if self.status == "Checked In":
            frappe.throw("Cannot delete a booking that is Checked In. Check out first.")

    # ------------------------------------------------------------
    def validate_dates(self):
        if self.check_in and self.check_out:
            if getdate(self.check_out) <= getdate(self.check_in):
                frappe.throw("Check Out must be after Check In.")
            self.no_of_nights = date_diff(
                getdate(self.check_out), getdate(self.check_in)
            )

    def set_default_rate(self):
        if not flt(self.rate_per_night) and self.unit:
            monthly = frappe.db.get_value("Unit", self.unit, "monthly_rent")
            if monthly:
                self.rate_per_night = flt(monthly) / 30

    # ------------------------------------------------------------
    # Amenities
    # ------------------------------------------------------------
    def set_amenities(self):
        """Copy the unit's amenities: on a new booking with an empty table,
        and again whenever the unit of a not-yet-checked-in booking changes.
        A duplicated booking starts with blank check-out results."""
        if self.is_new() and self.status == "Booked":
            for row in self.amenities or []:
                row.check_out_condition = None
                row.charge = 0

        previous = None if self.is_new() else self.get_doc_before_save()
        unit_changed = previous and previous.unit != self.unit
        if not self.unit or self.status != "Booked":
            return
        if self.amenities and not unit_changed:
            return

        self.set("amenities", [])
        for row in get_amenities("Unit", self.unit):
            if row.condition == "Missing":
                continue
            self.append("amenities", {
                "amenity": row.amenity,
                "qty": row.qty,
                "check_in_condition": row.condition,
                "remarks": row.remarks,
            })

    def validate_amenities_locked(self):
        """After check-out the amenity results are final: they were copied to
        the unit and may already be invoiced."""
        if self.is_new():
            return
        previous = self.get_doc_before_save()
        if not previous or previous.status not in ("Checked Out", "Cancelled"):
            return

        def snapshot(doc):
            return [
                (r.amenity, r.qty, r.check_in_condition, r.check_out_condition, flt(r.charge))
                for r in doc.amenities or []
            ]

        if snapshot(previous) != snapshot(self):
            frappe.throw(f"Amenities can't be changed after the booking is {previous.status}.")

    def validate_check_out_amenities(self):
        missing = [str(r.idx) for r in self.amenities or [] if not r.check_out_condition]
        if missing:
            frappe.throw(
                "Fill <b>Check-Out Condition</b> for every amenity before checking out "
                f"(rows {', '.join(missing)})."
            )

    def update_unit_amenities(self):
        """Carry the check-out condition of each amenity back to the Unit, so
        the next guest (and maintenance) sees what is damaged or missing."""
        if not (self.unit and self.amenities):
            return
        unit = frappe.get_doc("Unit", self.unit)
        result = {r.amenity: r for r in self.amenities if r.check_out_condition}
        changed = False
        for row in unit.amenities or []:
            r = result.get(row.amenity)
            if not r or row.condition == r.check_out_condition:
                continue
            row.condition = r.check_out_condition
            if r.check_out_condition != "Good":
                row.remarks = f"{r.check_out_condition} at check-out of {self.name}"
            changed = True
        if changed:
            unit.flags.ignore_permissions = True
            unit.save()

    def amenity_invoice_items(self):
        return [
            {
                "item_code": ensure_item(AMENITY_ITEM),
                "qty": 1,
                "uom": "Nos",
                "rate": flt(r.charge),
                "description": (
                    f"{r.amenity} x {r.qty} — {r.check_out_condition or 'charge'}"
                    + (f" ({r.remarks})" if r.remarks else "")
                    + f" — booking {self.name}"
                ),
            }
            for r in self.amenities or []
            if flt(r.charge) > 0
        ]

    def make_amenity_invoice(self):
        """The stay was invoiced before check-out: bill the amenity charges on
        their own invoice."""
        items = self.amenity_invoice_items()
        if not items or self.amenity_invoice or not self.customer:
            return
        si = frappe.get_doc({
            "doctype": "Sales Invoice",
            "customer": self.customer,
            "posting_date": today(),
            "due_date": today(),
            "ignore_pricing_rule": 1,
            "items": items,
            "remarks": f"Amenity charges — Service Apartment Booking: {self.name}\nGuest: {self.guest}",
        })
        si.insert(ignore_permissions=True)
        self.db_set("amenity_invoice", si.name)
        frappe.msgprint(
            f"Amenity charges invoice <b>{si.name}</b> created (draft).",
            indicator="orange", alert=True,
        )

    # ------------------------------------------------------------
    def calculate_total(self):
        self.amenity_charges = sum(flt(r.charge) for r in self.amenities or [])
        base = flt(self.rate_per_night) * (self.no_of_nights or 0)
        self.total_amount = (
            base + flt(self.extra_charges) + flt(self.amenity_charges) - flt(self.discount_amount)
        )
        if self.total_amount < 0:
            frappe.throw("Discount cannot be more than the booking amount.")

    def validate_unit_available(self):
        """No overlap with other bookings, and unit not under an active lease."""
        if not (self.unit and self.check_in and self.check_out):
            return

        # Overlapping bookings on the same unit
        overlap = frappe.db.sql("""
            SELECT name FROM `tabService Apartment Booking`
            WHERE unit = %s
              AND name != %s
              AND status IN ('Booked', 'Checked In')
              AND check_in < %s
              AND check_out > %s
            LIMIT 1
        """, (self.unit, self.name or "new", self.check_out, self.check_in))
        if overlap:
            frappe.throw(
                f"Unit <b>{self.unit}</b> already has booking "
                f"<b>{overlap[0][0]}</b> overlapping these dates."
            )

        # Unit locked by a long-term lease
        lease = frappe.db.sql("""
            SELECT la.name FROM `tabLease Agreement` la
            INNER JOIN `tabLease Agreement Unit` lau ON lau.parent = la.name
            WHERE lau.unit_id = %s
              AND la.docstatus = 1
              AND la.status = 'Active'
            LIMIT 1
        """, self.unit)
        if lease:
            frappe.throw(
                f"Unit <b>{self.unit}</b> is under active Lease Agreement "
                f"<b>{lease[0][0]}</b> and cannot be booked short-term."
            )

    # ------------------------------------------------------------
    # Status actions (called from JS buttons)
    # ------------------------------------------------------------
    @frappe.whitelist()
    def check_in_guest(self):
        if self.status != "Booked":
            frappe.throw(f"Cannot check in: booking is {self.status}.")
        occ = frappe.db.get_value("Unit", self.unit, "status")
        if occ == "Occupied":
            frappe.throw(f"Unit <b>{self.unit}</b> is currently Occupied.")

        frappe.db.set_value("Unit", self.unit, {
            "status": "Occupied",
            "current_occupant_start_date": getdate(self.check_in),
            "current_occupant_end_date": getdate(self.check_out),
        })
        sync_unit_listing(self.unit, "Occupied")
        log_occupancy_event(self.unit, "Occupied", booking=self.name)
        self.db_set("status", "Checked In")
        frappe.msgprint("Guest checked in. Unit marked Occupied.",
                        indicator="green", alert=True)

    @frappe.whitelist()
    def check_out_guest(self):
        self.reload()  # act on what is saved, not on unsaved edits in the form
        if self.status != "Checked In":
            frappe.throw(f"Cannot check out: booking is {self.status}.")
        self.validate_check_out_amenities()

        self._release_unit()
        self.update_unit_amenities()
        self.db_set("status", "Checked Out")
        if self.sales_invoice:
            self.make_amenity_invoice()
        frappe.msgprint("Guest checked out. Unit released.",
                        indicator="green", alert=True)

    @frappe.whitelist()
    def cancel_booking(self):
        if self.status == "Checked Out":
            frappe.throw("Booking already completed.")
        if self.status == "Checked In":
            self._release_unit()
        self.db_set("status", "Cancelled")
        frappe.msgprint("Booking cancelled.", indicator="orange", alert=True)

    @frappe.whitelist()
    def make_invoice(self):
        if self.sales_invoice:
            frappe.throw(f"Invoice <b>{self.sales_invoice}</b> already exists.")
        self.check_customer()
        return make_sales_invoice(
            self.customer, self.invoice_items(), flt(self.discount_amount),
            f"Service Apartment Booking: {self.name}\nGuest: {self.guest}", [self],
        )

    def check_customer(self):
        if not self.customer:
            frappe.throw(
                f"Guest <b>{self.guest}</b> has no linked Customer. "
                f"Open and save the Tenant once, then reload this booking."
            )

    def invoice_items(self):
        """Stay, amenity charges (once checked out) and extra charges."""
        items = [{
            "item_code": ensure_item("Service Apartment Stay"),
            "qty": self.no_of_nights or 1,
            "uom": "Nos",
            "rate": flt(self.rate_per_night),
            "description": (
                f"Service apartment stay — Unit {self.unit}, "
                f"{self.check_in} to {self.check_out} "
                f"({self.no_of_nights} nights)"
            ),
        }]
        if self.status == "Checked Out":
            # Before check-out the charges aren't final; check-out bills
            # them on a separate invoice instead.
            items += self.amenity_invoice_items()
        if flt(self.extra_charges):
            items.append({
                "item_code": ensure_item("PMS Additional Charges"),
                "qty": 1,
                "uom": "Nos",
                "rate": flt(self.extra_charges),
                "description": f"Extra charges — booking {self.name}",
            })
        return items

    def _release_unit(self):
        if self.unit and frappe.db.exists("Unit", self.unit):
            frappe.db.set_value("Unit", self.unit, {
                "status": "Vacant",
                "current_occupant_start_date": None,
                "current_occupant_end_date": None,
            })
            sync_unit_listing(self.unit, "Vacant")
            log_occupancy_event(self.unit, "Vacated", booking=self.name)


def make_sales_invoice(customer, items, discount, remarks, bookings):
    si = frappe.get_doc({
        "doctype": "Sales Invoice",
        "customer": customer,
        "posting_date": today(),
        "due_date": today(),
        "ignore_pricing_rule": 1,
        "items": items,
        "apply_discount_on": "Net Total",
        "discount_amount": discount,
        "remarks": remarks,
    })
    si.insert(ignore_permissions=True)
    for booking in bookings:
        booking.db_set("sales_invoice", si.name)
    return si.name


# ------------------------------------------------------------
# Group bookings: several units for one guest
# ------------------------------------------------------------
@frappe.whitelist()
def book_multiple_units(guest, building, check_in, check_out, units, rate_per_night=0, notes=None):
    """One booking per unit, all for the same guest and dates, tied together
    by a Group Booking reference. All or nothing: if one unit can't be
    booked (overlap, active lease, ...) none of them is."""
    frappe.has_permission("Service Apartment Booking", "create", throw=True)
    units = frappe.parse_json(units) if isinstance(units, str) else units
    units = list(dict.fromkeys(u for u in units or [] if u))
    if not units:
        frappe.throw("Pick at least one unit.")

    group = make_autoname("SAB-GRP-.YYYY.-.####") if len(units) > 1 else None
    names = []
    for unit in units:
        if frappe.db.get_value("Unit", unit, "property") != building:
            frappe.throw(f"Unit <b>{unit}</b> is not in <b>{building}</b>.")
        booking = frappe.get_doc({
            "doctype": "Service Apartment Booking",
            "guest": guest,
            "building": building,
            "unit": unit,
            "check_in": check_in,
            "check_out": check_out,
            "rate_per_night": flt(rate_per_night),
            "booking_group": group,
            "notes": notes,
        })
        booking.insert()
        names.append(booking.name)
    return {"group": group, "bookings": names}


@frappe.whitelist()
def make_group_invoice(booking_group):
    """One Sales Invoice for every booking of the group that is checked in
    or out and not invoiced yet."""
    if not booking_group:
        frappe.throw("This booking is not part of a group.")
    bookings = [
        frappe.get_doc("Service Apartment Booking", name)
        for name in frappe.get_all(
            "Service Apartment Booking",
            filters={
                "booking_group": booking_group,
                "status": ["in", ["Checked In", "Checked Out"]],
                "sales_invoice": ["is", "not set"],
            },
            pluck="name",
            order_by="unit asc",
        )
    ]
    if not bookings:
        frappe.throw(
            f"Group <b>{booking_group}</b> has no checked-in or checked-out booking left to invoice."
        )
    for booking in bookings:
        booking.check_permission("write")
        booking.check_customer()
    customers = {b.customer for b in bookings}
    if len(customers) > 1:
        frappe.throw("The bookings of this group belong to different customers; invoice them one by one.")

    items = [item for b in bookings for item in b.invoice_items()]
    discount = sum(flt(b.discount_amount) for b in bookings)
    remarks = (
        f"Group booking {booking_group}: {', '.join(b.name for b in bookings)}\n"
        f"Guest: {bookings[0].guest}"
    )
    name = make_sales_invoice(bookings[0].customer, items, discount, remarks, bookings)

    left_out = frappe.get_all(
        "Service Apartment Booking",
        filters={"booking_group": booking_group, "status": "Booked"},
        pluck="name",
    )
    if left_out:
        frappe.msgprint(
            f"Not on this invoice (not checked in yet): <b>{', '.join(left_out)}</b>.",
            indicator="orange",
        )
    return name
