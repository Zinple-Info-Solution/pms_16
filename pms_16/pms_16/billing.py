# Copyright (c) 2026, admin and contributors
# Central rent-invoicing engine:
#  - make_rent_invoice()  -> called by the Lease form button AND the daily scheduler
#  - on_invoice_change()  -> Sales Invoice doc_events keep the Rent Schedule in sync

import frappe
from frappe.utils import flt, today, add_days, getdate

from pms_16.pms_16.integrations.whatsapp import send_whatsapp
from pms_16.pms_16.integrations.razorpay_gateway import create_payment_link
from pms_16.pms_16.tasks import _notify_property_managers


CHARGE_ITEM = "PMS Additional Charges"
FACILITY_ITEM_PREFIX = "Facility-"


def ensure_item(item_code, item_group="Services"):
    """Create a simple non-stock service Item if it doesn't exist. Every
    item this returns goes straight onto a Sales Invoice line with no
    Asset attached, so also clears a stale is_fixed_asset flag on an
    existing item — several "Building Unit-<type>" items were created
    back when units were themselves ERPNext Assets (pre the Sep-25
    Unit/Property rewrite) and still have it set, which blocks invoicing
    with "You must select an Asset" as soon as that item is reused."""
    if frappe.db.exists("Item", item_code):
        if frappe.db.get_value("Item", item_code, "is_fixed_asset"):
            frappe.db.set_value("Item", item_code, "is_fixed_asset", 0)
        return item_code

    if not frappe.db.exists("Item Group", item_group):
        item_group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")

    frappe.get_doc({
        "doctype": "Item",
        "item_code": item_code,
        "item_name": item_code,
        "item_group": item_group,
        "is_stock_item": 0,
        "is_sales_item": 1,
        "stock_uom": "Nos",
    }).insert(ignore_permissions=True)
    return item_code


DEPOSIT_ITEM = "Security Deposit"


def make_deposit_invoice(lease_name):
    """Invoice the security deposit once, right after lease submission.
    Returns None (not an error) if there's nothing to invoice or it was
    already invoiced — safe to call more than once."""
    lease = frappe.get_doc("Lease Agreement", lease_name)
    if not flt(lease.security_deposit):
        return None
    if frappe.db.exists("Sales Invoice Item", {
        "custom_lease_agreement": lease.name, "item_code": ensure_item(DEPOSIT_ITEM),
    }):
        return None

    cost_center = frappe.db.get_value("Property", lease.building, "cost_center")
    si = frappe.get_doc({
        "doctype": "Sales Invoice",
        "customer": lease.customer,
        "posting_date": today(),
        "due_date": today(),
        "ignore_pricing_rule": 1,
        "items": [{
            "item_code": ensure_item(DEPOSIT_ITEM),
            "qty": 1,
            "uom": "Nos",
            "rate": flt(lease.security_deposit),
            "cost_center": cost_center,
            "custom_lease_agreement": lease.name,
            "description": f"Security deposit — Lease {lease.name}",
        }],
        "remarks": f"Security deposit for Lease Agreement {lease.name}",
    })
    si.insert(ignore_permissions=True)
    return si.name


def email_invoice_to_tenant(invoice_name):
    """Email (and, if configured, WhatsApp) the tenant a copy of the
    invoice with a link to pay it — a Razorpay payment link when that's
    configured, the tenant portal otherwise. Best-effort — a missing email
    address just skips silently rather than blocking lease/invoice
    creation."""
    if not invoice_name:
        return
    si = frappe.get_doc("Sales Invoice", invoice_name)
    email = frappe.db.get_value("Customer", si.customer, "email_id") or frappe.db.get_value(
        "Tenant", {"customer": si.customer}, "email"
    )
    amount = frappe.format_value(si.grand_total, {"fieldtype": "Currency"})
    razorpay_link = create_payment_link(si)
    pay_url = razorpay_link or frappe.utils.get_url("/my-lease")
    pay_label = "Pay now" if razorpay_link else "View and pay on your tenant portal"

    if email:
        try:
            frappe.sendmail(
                recipients=[email],
                subject=f"Invoice {si.name} — {amount} due {si.due_date}",
                message=(
                    f"<p>An invoice of <b>{amount}</b> has been raised, due on <b>{si.due_date}</b>.</p>"
                    f"<p><a href='{pay_url}'>{pay_label}</a></p>"
                ),
                delayed=True,
            )
        except Exception:
            frappe.log_error(frappe.get_traceback(), f"email_invoice_to_tenant failed: {invoice_name}")

    phone = frappe.db.get_value("Tenant", {"customer": si.customer}, "mobile_no")
    if phone:
        send_whatsapp(
            phone,
            f"Invoice {si.name}: {amount} due {si.due_date}. Pay here: {pay_url}",
        )


def send_payment_receipt(payment_entry_name):
    """Best-effort receipt email to the payer when a Payment Entry against
    a rent-linked Sales Invoice is submitted."""
    pe = frappe.get_doc("Payment Entry", payment_entry_name)
    if pe.party_type != "Customer" or not pe.party:
        return
    email = frappe.db.get_value("Customer", pe.party, "email_id") or frappe.db.get_value(
        "Tenant", {"customer": pe.party}, "email"
    )
    if not email:
        return
    try:
        frappe.sendmail(
            recipients=[email],
            subject=f"Payment received — {frappe.format_value(pe.paid_amount, {'fieldtype': 'Currency'})}",
            message=(
                f"<p>We've received your payment of "
                f"<b>{frappe.format_value(pe.paid_amount, {'fieldtype': 'Currency'})}</b>. Thank you.</p>"
            ),
            delayed=True,
        )
    except Exception:
        frappe.log_error(frappe.get_traceback(), f"send_payment_receipt failed: {payment_entry_name}")


@frappe.whitelist()
def create_rent_invoice(lease_name, schedule_row=None):
    """Lease form's "Create > Rent Invoice" button. Whitelisted, so any
    logged-in user (portal tenants included) can call it: check that the
    caller may read the lease and create Sales Invoices."""
    frappe.has_permission("Sales Invoice", "create", throw=True)
    frappe.get_doc("Lease Agreement", lease_name).check_permission("read")
    return make_rent_invoice(lease_name, schedule_row)


def period_months(lease, due_date):
    """Whole months billed by the schedule row starting on `due_date`,
    worked out exactly as generate_rent_schedule() does."""
    from frappe.utils import add_months, month_diff
    from pms_16.pms_16.doctype.lease_agreement.lease_agreement import FREQUENCY_MONTHS

    cycle = FREQUENCY_MONTHS.get(lease.billing_frequency or "Monthly", 1)
    start = getdate(due_date)
    end = min(add_days(add_months(start, cycle), -1), getdate(lease.end_date))
    return max(1, min(month_diff(end, start), cycle))


def make_rent_invoice(lease_name, schedule_row=None):
    """Create a draft Sales Invoice for the next Pending row of a lease's
    rent schedule (or a specific row). Returns the invoice name."""
    lease = frappe.get_doc("Lease Agreement", lease_name)

    if lease.docstatus != 1:
        frappe.throw("Lease Agreement must be submitted first.")
    if not lease.customer:
        frappe.throw(
            f"Lease <b>{lease.name}</b> has no linked Customer. "
            f"Open the Tenant <b>{lease.tenant}</b> and save it once to "
            f"auto-create the Customer, then reload the lease."
        )

    # Pick the schedule row
    row = None
    if schedule_row:
        row = next((r for r in lease.rent_schedule if r.name == schedule_row), None)
    else:
        row = next((r for r in lease.rent_schedule if r.status == "Pending"), None)

    if not row:
        frappe.throw("No pending row found in the Rent Collection Schedule.")
    if row.status != "Pending":
        frappe.throw(f"Schedule row for {row.billing_period} is already {row.status}.")

    # The schedule row is the source of truth for this cycle's rent: it
    # carries rent escalations and a negotiated Rent Amount, which the
    # units' own monthly rents don't. Quantities stay whole months, since
    # the "Nos" UOM rejects fractions.
    months = period_months(lease, row.due_date)
    monthly_rent = flt(row.rent_amount) / months
    cost_center = frappe.db.get_value("Property", lease.building, "cost_center")

    # --- Build items ---
    items = []

    if getattr(lease, "billing_based_on", None) == "Building Wise":
        # One consolidated line for the whole building
        unit_list = ", ".join(
            filter(None, [u.unit_id for u in lease.units])
        )
        items.append({
            "item_code": ensure_item(f"Building-{lease.building}"),
            "qty": months,
            "uom": "Nos",
            "rate": monthly_rent,
            "description": " | ".join(filter(None, [
                f"Building rent {row.billing_period}",
                f"Building: {lease.building}",
                f"Units: {unit_list}" if unit_list else "",
                f"{len(lease.units)} unit(s)",
            ])),
            "custom_lease_agreement": lease.name,
            "cost_center": cost_center,
        })
        return_items_built = True
    else:
        return_items_built = False

    # Split this cycle's rent across the units in proportion to their own
    # monthly rents, so the lines add up to the schedule row.
    rent_units = [] if return_items_built else list(lease.units)
    unit_total = sum(flt(u.monthly_rent) for u in rent_units)
    for unit in rent_units:
        if unit_total:
            rate = monthly_rent * flt(unit.monthly_rent) / unit_total
        else:
            rate = monthly_rent / len(rent_units)
        items.append({
            "item_code": ensure_item(f"Building Unit-{unit.unit_type or 'Apartment'}"),
            "qty": months,
            "uom": "Nos",
            "rate": rate,
            "description": " | ".join(filter(None, [
                f"Rent {row.billing_period}",
                f"Unit: {unit.unit_id}" if unit.unit_id else "",
                f"Type: {unit.unit_type}" if unit.unit_type else "",
                f"Floor: {unit.floor_no}" if unit.floor_no else "",
                f"Area: {unit.area_sqft} sq.ft" if unit.area_sqft else "",
            ])),
            "custom_lease_agreement": lease.name,
            "custom_unit_type": unit.unit_type or "",
            "custom_floor_no": unit.floor_no or 0,
            "custom_unit": unit.unit_id or "",
            "custom_area_sqft": unit.area_sqft or 0,
            "cost_center": cost_center,
        })

    # --- Facility charges: one line per facility -------------------------
    # One-time facilities are billed only on the very first cycle, exactly the
    # way generate_rent_schedule() built the numbers.
    is_first_cycle = (row.idx == 1)
    facility_total = 0

    for fac in (getattr(lease, "facilities", None) or []):
        if not fac.apply or not flt(fac.amount):
            continue

        if fac.charge_type == "One Time":
            if not is_first_cycle:
                continue
            qty, rate, kind = 1, flt(fac.amount), "one time"
        else:
            qty, rate, kind = months, flt(fac.amount), "per month"

        line_total = flt(rate) * flt(qty)
        facility_total += line_total

        items.append({
            "item_code": ensure_item(f"{FACILITY_ITEM_PREFIX}{fac.facility}"),
            "qty": qty,
            "uom": "Nos",
            "rate": rate,
            "custom_unit": fac.unit or "",
            "description": " | ".join(filter(None, [
                f"Facility: {fac.facility} ({kind})",
                f"Unit: {fac.unit}" if fac.unit else "",
                f"Period: {row.billing_period}",
                fac.remarks or "",
            ])),
            "custom_lease_agreement": lease.name,
            "cost_center": cost_center,
        })

    # --- Metered utilities not yet billed: one line per reading ----------
    readings = get_pending_utility_readings(lease_name=lease.name)
    items.extend(utility_invoice_item(r, cost_center) for r in readings)

    # --- Remaining additional charges as one line ------------------------
    other_charges = flt(row.charges_amount) - flt(facility_total)

    if other_charges > 0.005:
        charge_names = ", ".join(
            c.charge_name for c in (lease.additional_charges or []) if c.charge_name
        ) or "Additional charges"
        items.append({
            "item_code": ensure_item(CHARGE_ITEM),
            "qty": 1,
            "uom": "Nos",
            "rate": other_charges,
            "description": f"{charge_names} — {row.billing_period}",
            "custom_lease_agreement": lease.name,
            "cost_center": cost_center,
        })

    si = frappe.get_doc({
        "doctype": "Sales Invoice",
        "customer": lease.customer,
        "posting_date": today(),
        "due_date": max(str(row.due_date), today()),
        "ignore_pricing_rule": 1,
        "items": items,
        "apply_discount_on": "Net Total",
        "discount_amount": flt(row.discount_amount),
        "remarks": "\n".join(filter(None, [
            f"Lease Agreement : {lease.name}",
            f"Tenant          : {lease.tenant}",
            f"Billing Period  : {row.billing_period}",
            f"Building        : {lease.building}" if lease.building else "",
        ])),
    })
    si.insert(ignore_permissions=True)

    # Mark the schedule row
    frappe.db.set_value("Rent Schedule", row.name, {
        "status": "Invoiced",
        "sales_invoice": si.name,
    })
    mark_utility_readings_invoiced(readings, si.name)

    return si.name


UTILITY_READING_FIELDS = [
    "name", "lease", "unit", "utility_type", "reading_date", "previous_reading",
    "current_reading", "consumption", "rate_per_unit", "fixed_charge", "amount",
]


def get_pending_utility_readings(lease_name=None, names=None):
    filters = {"status": "Pending"}
    if lease_name:
        filters["lease"] = lease_name
    if names:
        filters["name"] = ["in", names]
    return frappe.get_all(
        "Utility Reading", filters=filters, fields=UTILITY_READING_FIELDS,
        order_by="reading_date, creation",
    )


def utility_invoice_item(reading, cost_center):
    return {
        "item_code": ensure_item(f"Utility - {reading.utility_type}"),
        "qty": 1,
        "uom": "Nos",
        "rate": flt(reading.amount),
        "custom_unit": reading.unit,
        "description": " | ".join(filter(None, [
            f"{reading.utility_type}: {flt(reading.consumption):g} units "
            f"({flt(reading.previous_reading):g} → {flt(reading.current_reading):g}) "
            f"× {flt(reading.rate_per_unit):g}",
            f"Fixed charge: {flt(reading.fixed_charge):g}" if flt(reading.fixed_charge) else "",
            f"Unit: {reading.unit}",
            f"Read on {frappe.utils.formatdate(reading.reading_date)}",
        ])),
        "custom_lease_agreement": reading.lease,
        "cost_center": cost_center,
    }


def mark_utility_readings_invoiced(readings, invoice):
    for r in readings:
        frappe.db.set_value("Utility Reading", r.name, {
            "status": "Invoiced",
            "sales_invoice": invoice,
        })


def make_utility_invoice(reading_names):
    """Invoice Pending Utility Readings of one lease on their own, outside
    the rent cycle (e.g. the final reading at move-out)."""
    readings = get_pending_utility_readings(names=reading_names)
    if not readings:
        frappe.throw("No pending utility readings to invoice.")
    if len({r.lease for r in readings}) > 1:
        frappe.throw("Utility readings from different leases can't share one invoice.")

    lease = frappe.get_doc("Lease Agreement", readings[0].lease)
    if not lease.customer:
        frappe.throw(f"Lease <b>{lease.name}</b> has no linked Customer.")
    cost_center = frappe.db.get_value("Property", lease.building, "cost_center")

    si = frappe.get_doc({
        "doctype": "Sales Invoice",
        "customer": lease.customer,
        "posting_date": today(),
        "due_date": today(),
        "ignore_pricing_rule": 1,
        "items": [utility_invoice_item(r, cost_center) for r in readings],
        "remarks": "\n".join(filter(None, [
            f"Lease Agreement : {lease.name}",
            f"Tenant          : {lease.tenant}",
            "Utility charges",
        ])),
    })
    si.insert(ignore_permissions=True)
    mark_utility_readings_invoiced(readings, si.name)

    frappe.msgprint(f"Utility invoice <b>{si.name}</b> created.", indicator="green", alert=True)
    return si.name


def generate_due_invoices():
    """Called by the daily scheduler: auto-create invoices for every
    Pending schedule row that is due within the next 5 days, and email
    each one to the tenant with a link to pay it on the portal."""
    rows = frappe.db.sql("""
        SELECT rs.name AS row_name, rs.parent AS lease
        FROM `tabRent Schedule` rs
        INNER JOIN `tabLease Agreement` la ON la.name = rs.parent
        WHERE rs.status = 'Pending'
          AND rs.due_date <= %s
          AND la.docstatus = 1
          AND la.status IN ('Active', 'Notice Given')
        ORDER BY rs.due_date
    """, add_days(today(), 5), as_dict=True)

    for r in rows:
        try:
            invoice = make_rent_invoice(r.lease, r.row_name)
            email_invoice_to_tenant(invoice)
            _notify_property_managers(
                subject=f"Rent invoice {invoice} created for lease {r.lease}",
                document_type="Sales Invoice",
                document_name=invoice,
            )
        except Exception:
            frappe.log_error(
                frappe.get_traceback(),
                f"Auto rent invoice failed: lease {r.lease}",
            )


LATE_FEE_ITEM = "Late Fee"


def apply_late_fees():
    """Runs daily: charge the late fee once per overdue Rent Schedule row,
    on Active / Notice Given leases, once the rule's grace period is over.

    Rows are normally invoiced a few days before they fall due
    (generate_due_invoices), so an overdue row is usually Invoiced but
    unpaid: the fee then goes on its own invoice. A row still Pending gets
    the fee added to its charges, which flow into its rent invoice.
    late_fee_applied stops the fee being charged again on later runs."""
    rows = frappe.db.sql("""
        SELECT rs.name, rs.parent AS lease, rs.due_date, rs.billing_period, rs.status,
               rs.sales_invoice, rs.charges_amount, rs.total_amount,
               la.building AS property, la.rent_amount, la.customer
        FROM `tabRent Schedule` rs
        INNER JOIN `tabLease Agreement` la ON la.name = rs.parent
        WHERE rs.status IN ('Pending', 'Invoiced')
          AND rs.late_fee_applied = 0
          AND rs.due_date < %s
          AND la.docstatus = 1
          AND la.status IN ('Active', 'Notice Given')
    """, today(), as_dict=True)

    for r in rows:
        try:
            rule = get_late_fee_rule(r.property)
            if not rule:
                continue

            overdue_days = (getdate(today()) - getdate(r.due_date)).days
            if overdue_days < rule.grace_period_days:
                continue

            if rule.fee_type == "Flat":
                fee = flt(rule.fee_amount)
            else:
                fee = flt(r.rent_amount) * flt(rule.fee_percent) / 100

            if fee <= 0:
                continue

            if r.status == "Pending":
                frappe.db.set_value("Rent Schedule", r.name, {
                    "charges_amount": flt(r.charges_amount) + fee,
                    "total_amount": flt(r.total_amount) + fee,
                    "late_fee_amount": fee,
                    "late_fee_applied": 1,
                })
                continue

            invoice = _make_late_fee_invoice(r, fee)
            frappe.db.set_value("Rent Schedule", r.name, {
                "total_amount": flt(r.total_amount) + fee,
                "late_fee_amount": fee,
                "late_fee_applied": 1,
            })
            email_invoice_to_tenant(invoice)
        except Exception:
            frappe.log_error(
                frappe.get_traceback(),
                f"Late fee application failed: {r.lease} / {r.name}",
            )


def _make_late_fee_invoice(row, fee):
    cost_center = frappe.db.get_value("Property", row.property, "cost_center")
    si = frappe.get_doc({
        "doctype": "Sales Invoice",
        "customer": row.customer,
        "posting_date": today(),
        "due_date": today(),
        "ignore_pricing_rule": 1,
        "items": [{
            "item_code": ensure_item(LATE_FEE_ITEM),
            "qty": 1,
            "uom": "Nos",
            "rate": fee,
            "cost_center": cost_center,
            "custom_lease_agreement": row.lease,
            "description": f"Late fee — rent for {row.billing_period} was due on {row.due_date}"
                           + (f" (invoice {row.sales_invoice})" if row.sales_invoice else ""),
        }],
        "remarks": f"Late fee for Lease Agreement {row.lease}, period {row.billing_period}",
    })
    si.insert(ignore_permissions=True)
    return si.name


def get_late_fee_rule(property_name):
    """Property-specific rule takes priority over a blank (applies-to-all) one."""
    rule_name = frappe.db.get_value(
        "Late Fee Rule", {"property": property_name, "is_active": 1}, "name"
    ) or frappe.db.sql(
        """
        SELECT name FROM `tabLate Fee Rule`
        WHERE (property IS NULL OR property = '') AND is_active = 1
        LIMIT 1
        """
    )
    if isinstance(rule_name, list):
        rule_name = rule_name[0][0] if rule_name else None
    return frappe.get_doc("Late Fee Rule", rule_name) if rule_name else None


def on_invoice_change(doc, method=None):
    """Sales Invoice doc_events hook — keeps Rent Schedule status in sync.
    Submitted & fully paid -> Paid.  Cancelled -> back to Pending.
    Utility Readings on a cancelled invoice go back to Pending too, so the
    next invoice picks them up again."""
    if doc.docstatus == 2:
        for name in frappe.get_all("Utility Reading", filters={"sales_invoice": doc.name}, pluck="name"):
            frappe.db.set_value("Utility Reading", name, {"status": "Pending", "sales_invoice": None})

    rows = frappe.get_all(
        "Rent Schedule",
        filters={"sales_invoice": doc.name},
        pluck="name",
    )
    if not rows:
        return

    for row_name in rows:
        if doc.docstatus == 2:
            frappe.db.set_value("Rent Schedule", row_name, {
                "status": "Pending",
                "sales_invoice": None,
            })
        elif doc.docstatus == 1 and flt(doc.outstanding_amount) <= 0:
            frappe.db.set_value("Rent Schedule", row_name, "status", "Paid")
        elif doc.docstatus == 1:
            frappe.db.set_value("Rent Schedule", row_name, "status", "Invoiced")


def on_invoice_trash(doc, method=None):
    """Sales Invoice on_trash: deleting a draft invoice frees the Rent
    Schedule row and Utility Readings it billed, so the next invoice picks
    them up again (and the links don't block the delete)."""
    for row_name in frappe.get_all("Rent Schedule", filters={"sales_invoice": doc.name}, pluck="name"):
        frappe.db.set_value("Rent Schedule", row_name, {"status": "Pending", "sales_invoice": None})
    for name in frappe.get_all("Utility Reading", filters={"sales_invoice": doc.name}, pluck="name"):
        frappe.db.set_value("Utility Reading", name, {"status": "Pending", "sales_invoice": None})


DEPOSIT_LIABILITY_ACCOUNT_NAME = "Tenant Security Deposits"


def on_move_out(doc, method=None):
    """Move Out doc_event (on_submit): put each unit into make-ready with
    its own cleaning/repair work order. The deposit belongs to the whole
    lease, so its Security Deposit Settlement is drafted only once the last
    unit of the lease has moved out, pre-filled by comparing every Move Out
    checklist of the lease against the original Move In."""
    from pms_16.pms_16.doctype.move_in.move_in import get_unit_ids
    from pms_16.pms_16.doctype.move_out.move_out import get_units_still_on_lease

    for row in doc.units or []:
        frappe.db.set_value("Unit", row.unit, "status", "Under Maintenance")
        row.db_set("work_order", _create_make_ready_work_order(doc, row.unit))

    remaining = get_units_still_on_lease(doc.lease)
    if remaining:
        frappe.msgprint(
            f"Units <b>{', '.join(get_unit_ids(doc))}</b> moved out. "
            f"<b>{', '.join(remaining)}</b> still on the lease, so the deposit is settled "
            f"when the last unit moves out. The lease still bills its full rent; amend it "
            f"if the rent should drop.",
            indicator="blue",
        )
        return

    if doc.settlement:
        return
    existing = frappe.db.get_value(
        "Security Deposit Settlement", {"lease": doc.lease, "docstatus": ["<", 2]}, "name"
    )
    if existing:
        doc.db_set("settlement", existing)
        return

    move_outs = [
        frappe.get_doc("Move Out", name)
        for name in frappe.get_all(
            "Move Out", filters={"lease": doc.lease, "docstatus": 1}, pluck="name", order_by="creation"
        )
    ]
    settlement = frappe.get_doc({
        "doctype": "Security Deposit Settlement",
        "lease": doc.lease,
        "move_out": doc.name,
        "deductions": _suggest_deductions_from_inspection_diff(move_outs),
    })
    settlement.insert(ignore_permissions=True)
    doc.db_set("settlement", settlement.name)

    frappe.msgprint(
        f"Security Deposit Settlement <b>{settlement.name}</b> drafted.",
        indicator="blue", alert=True,
    )


def _create_make_ready_work_order(move_out, unit):
    property_name = frappe.db.get_value("Unit", unit, "property")
    work_order = frappe.get_doc({
        "doctype": "Work Order",
        "property": property_name,
        "unit": unit,
        "priority": "Medium",
        "description": f"Make-ready cleaning/repairs of {unit} after move-out ({move_out.name})",
        "is_make_ready": 1,
    }).insert(ignore_permissions=True)
    return work_order.name


def _suggest_deductions_from_inspection_diff(move_outs):
    """Compare the Move Out checklists against the Move In of the same unit
    (on this lease or the one it renewed) and suggest a deduction row
    (amount left at 0, for staff to fill in) for every item whose condition
    got worse. Never auto-approved — the Settlement stays a draft the
    Property Manager reviews and edits before submitting."""
    from pms_16.pms_16.doctype.lease_agreement.lease_agreement import get_lease_chain

    if not move_outs:
        return []
    move_ins = frappe.get_all(
        "Move In",
        filters={"lease": ["in", get_lease_chain(move_outs[0].lease)], "docstatus": 1},
        order_by="creation asc",
        pluck="name",
    )
    # (unit, item) -> condition at move-in; a later Move In wins
    before = {}
    if move_ins:
        for row in frappe.get_all(
            "Move In Checklist Item",
            filters={"parent": ["in", move_ins], "parenttype": "Move In"},
            fields=["parent", "unit", "item", "condition"],
        ):
            before.setdefault(row.parent, {})[(row.unit, row.item)] = row.condition
    move_in_condition = {}
    for name in move_ins:
        move_in_condition.update(before.get(name, {}))

    condition_rank = {"Good": 0, "Fair": 1, "Damaged": 2, "Missing": 3}
    suggestions = []
    for move_out in move_outs:
        for row in move_out.condition_checklist or []:
            was = move_in_condition.get((row.unit, row.item))
            if not was:
                continue
            if condition_rank.get(row.condition, 0) > condition_rank.get(was, 0):
                suggestions.append({
                    "reason": f"{row.unit} · {row.item}: {was} at move-in -> {row.condition} at move-out",
                    "deduction_type": "Damage",
                    "amount": 0,
                })
    return suggestions


def get_deposit_liability_account(company=None):
    """The deposit liability account of `company`, created under its
    Current Liabilities group if the company doesn't have one yet."""
    company = company or frappe.db.get_single_value("Global Defaults", "default_company")
    account_name = f"{DEPOSIT_LIABILITY_ACCOUNT_NAME} - {frappe.get_cached_value('Company', company, 'abbr')}"
    if frappe.db.exists("Account", account_name):
        return account_name

    parent = frappe.db.get_value(
        "Account",
        {"company": company, "account_name": "Current Liabilities", "is_group": 1},
        "name",
    ) or frappe.db.get_value(
        "Account", {"company": company, "root_type": "Liability", "is_group": 1}, "name", order_by="lft"
    )
    if not parent:
        frappe.throw(
            f"Account <b>{account_name}</b> not found, and company <b>{company}</b> has no "
            f"liability group account to create it under."
        )
    frappe.get_doc({
        "doctype": "Account",
        "account_name": DEPOSIT_LIABILITY_ACCOUNT_NAME,
        "company": company,
        "parent_account": parent,
        # "Receivable" so rows can carry party_type="Customer" (see the
        # create_deposit_liability_account patch)
        "account_type": "Receivable",
        "root_type": "Liability",
        "is_group": 0,
    }).insert(ignore_permissions=True)
    return account_name


def get_lease_company(lease):
    """The company a lease is billed under: that of the tenant's latest
    invoice, else the user's default company, else the site default."""
    return (
        frappe.db.get_value(
            "Sales Invoice",
            {"customer": lease.customer, "docstatus": ["!=", 2]},
            "company",
            order_by="creation desc",
        )
        or frappe.defaults.get_user_default("Company")
        or frappe.db.get_single_value("Global Defaults", "default_company")
    )


def get_company_cost_center(cost_center, company):
    """`cost_center` if it belongs to `company`, else None."""
    if cost_center and frappe.db.get_value("Cost Center", cost_center, "company") == company:
        return cost_center
    return None


def settle_security_deposit(settlement):
    """Called from Security Deposit Settlement.on_submit(). Books the
    deduction portion (if any) via a Journal Entry against the deposit
    liability account, and pays out the refund portion (if positive) via
    a Payment Entry to the tenant's Customer. If deductions exceed the
    deposit, no auto-payment is made — the shortfall is left for manual
    follow-up (billing/collections), which is out of scope here.

    Every entry is booked under the lease's company (get_lease_company),
    so all accounts in it belong to the same company."""
    lease = frappe.get_doc("Lease Agreement", settlement.lease)
    company = get_lease_company(lease)
    deposit_account = get_deposit_liability_account(company)

    # only the part of the deductions the deposit covers comes out of it;
    # anything beyond the deposit goes on the shortfall invoice below
    deducted_from_deposit = min(flt(settlement.total_deductions), flt(settlement.deposit_amount))
    if deducted_from_deposit > 0:
        default_income_account = frappe.get_cached_value("Company", company, "default_income_account")
        if not default_income_account:
            frappe.throw(f"Set a Default Income Account on company <b>{company}</b> first.")
        je = frappe.get_doc({
            "doctype": "Journal Entry",
            "voucher_type": "Journal Entry",
            "company": company,
            "posting_date": frappe.utils.today(),
            "user_remark": f"Security deposit deductions for lease {lease.name} ({settlement.name})",
            "accounts": [
                {
                    "account": deposit_account,
                    "debit_in_account_currency": deducted_from_deposit,
                    "party_type": "Customer",
                    "party": lease.customer,
                },
                {
                    "account": default_income_account,
                    "credit_in_account_currency": deducted_from_deposit,
                },
            ],
        })
        je.insert(ignore_permissions=True)
        je.submit()
        settlement.db_set("journal_entry", je.name)

    if flt(settlement.refund_amount) > 0:
        bank_or_cash = (
            frappe.get_cached_value("Company", company, "default_bank_account")
            or frappe.get_cached_value("Company", company, "default_cash_account")
        )
        if not bank_or_cash:
            frappe.throw(
                f"Set a Default Bank Account or Default Cash Account on company "
                f"<b>{company}</b> to pay out the deposit refund."
            )
        # payment_type "Pay": paid_from = the source of funds (bank/cash),
        # paid_to = the party's account (here, the deposit liability being
        # drawn down) — matches erpnext.accounts.doctype.payment_entry
        # .payment_entry.get_payment_entry()'s own from/to convention.
        pe = frappe.get_doc({
            "doctype": "Payment Entry",
            "payment_type": "Pay",
            "company": company,
            "party_type": "Customer",
            "party": lease.customer,
            "paid_from": bank_or_cash,
            "paid_to": deposit_account,
            "paid_amount": flt(settlement.refund_amount),
            "received_amount": flt(settlement.refund_amount),
            "reference_no": settlement.name,
            "reference_date": frappe.utils.today(),
            "remarks": f"Security deposit refund for lease {lease.name} ({settlement.name})",
        })
        pe.insert(ignore_permissions=True)
        pe.submit()
        settlement.db_set("payment_entry", pe.name)
    elif flt(settlement.refund_amount) < 0:
        shortfall = -flt(settlement.refund_amount)
        cost_center = get_company_cost_center(
            frappe.db.get_value("Property", lease.building, "cost_center"), company
        )
        si = frappe.get_doc({
            "doctype": "Sales Invoice",
            "company": company,
            "customer": lease.customer,
            "posting_date": frappe.utils.today(),
            "due_date": frappe.utils.today(),
            "ignore_pricing_rule": 1,
            "items": [{
                "item_code": ensure_item(DEPOSIT_ITEM),
                "qty": 1,
                "uom": "Nos",
                "rate": shortfall,
                "cost_center": cost_center,
                "description": f"Deposit shortfall — Lease {lease.name} ({settlement.name})",
            }],
            "remarks": f"Deposit deductions exceeded the deposit held for Lease {lease.name}.",
        })
        si.insert(ignore_permissions=True)
        settlement.db_set("shortfall_invoice", si.name)
        email_invoice_to_tenant(si.name)
        frappe.msgprint(
            f"Deductions exceed the deposit by {frappe.format_value(shortfall, {'fieldtype': 'Currency'})}. "
            f"Shortfall invoice <b>{si.name}</b> raised against the tenant.",
            indicator="orange", alert=True,
        )

    frappe.db.set_value("Lease Agreement", lease.name, "status", "Terminated")


def create_vendor_bill(work_order):
    """Create a Purchase Invoice against a Work Order's vendor once it's
    Completed with an actual cost recorded. Cost-centered to the Property
    so Phase 6's Owner Statements can pick it up correctly."""
    item_code = ensure_item("Maintenance Service", item_group="Services")
    cost_center = frappe.db.get_value("Property", work_order.property, "cost_center")

    pi = frappe.get_doc({
        "doctype": "Purchase Invoice",
        "supplier": work_order.vendor,
        "posting_date": frappe.utils.today(),
        "due_date": frappe.utils.today(),
        "items": [{
            "item_code": item_code,
            "qty": 1,
            "uom": "Nos",
            "rate": flt(work_order.actual_cost),
            "cost_center": cost_center,
            "description": (
                f"Maintenance work order {work_order.name} — "
                f"{work_order.description or work_order.priority + ' priority'}"
            ),
        }],
        "remarks": f"Work Order: {work_order.name}\nProperty: {work_order.property}",
    })
    pi.insert(ignore_permissions=True)
    work_order.db_set("purchase_invoice", pi.name)

    frappe.msgprint(
        f"Vendor bill <b>{pi.name}</b> created for Work Order <b>{work_order.name}</b>.",
        indicator="green", alert=True,
    )
    return pi.name


def get_active_customer_for_unit(unit):
    """Return the Customer on the currently Active (or Notice Given)
    submitted Lease Agreement covering this unit, or None."""
    row = frappe.db.sql("""
        SELECT la.customer
        FROM `tabLease Agreement` la
        INNER JOIN `tabLease Agreement Unit` lau ON lau.parent = la.name
        WHERE lau.unit_id = %s AND la.docstatus = 1 AND la.status IN ('Active', 'Notice Given')
        LIMIT 1
    """, unit)
    return row[0][0] if row and row[0][0] else None


def create_tenant_recharge_invoice(work_order):
    """Bill the current tenant of a Work Order's unit directly (e.g.
    tenant-caused damage) instead of charging the owner."""
    customer = get_active_customer_for_unit(work_order.unit)
    if not customer:
        frappe.throw(
            f"No active tenant found for unit <b>{work_order.unit}</b> to recharge."
        )

    cost_center = frappe.db.get_value("Property", work_order.property, "cost_center")
    si = frappe.get_doc({
        "doctype": "Sales Invoice",
        "customer": customer,
        "posting_date": frappe.utils.today(),
        "due_date": frappe.utils.today(),
        "ignore_pricing_rule": 1,
        "items": [{
            "item_code": ensure_item("Maintenance Recharge", item_group="Services"),
            "qty": 1,
            "uom": "Nos",
            "rate": flt(work_order.actual_cost),
            "cost_center": cost_center,
            "description": f"Maintenance recharge — Work Order {work_order.name}: {work_order.description or ''}",
        }],
        "remarks": f"Tenant recharge for Work Order: {work_order.name}",
    })
    si.insert(ignore_permissions=True)
    work_order.db_set("sales_invoice", si.name)
    email_invoice_to_tenant(si.name)

    frappe.msgprint(
        f"Tenant recharge invoice <b>{si.name}</b> created for Work Order <b>{work_order.name}</b>.",
        indicator="orange", alert=True,
    )
    return si.name


def on_payment_entry(doc, method=None):
    """Payment Entry hook — when rent invoices get paid (or payment is
    cancelled), refresh the linked Rent Schedule rows."""
    for ref in doc.references or []:
        if ref.reference_doctype != "Sales Invoice":
            continue

        rows = frappe.get_all(
            "Rent Schedule",
            filters={"sales_invoice": ref.reference_name},
            pluck="name",
        )
        if not rows:
            continue

        outstanding = flt(frappe.db.get_value(
            "Sales Invoice", ref.reference_name, "outstanding_amount"
        ))
        status = "Paid" if outstanding <= 0 else "Invoiced"
        for row_name in rows:
            frappe.db.set_value("Rent Schedule", row_name, "status", status)

        if doc.docstatus == 1 and status == "Paid":
            send_payment_receipt(doc.name)
