# Copyright (c) 2026, admin and contributors
# ---------------------------------------------------------------------------
# Shared data helpers for the PMS Financial dashboard.
#
# Everything here is derived only from PMS's own data flow:
#   Rent Schedule -> Sales Invoice -> Payment Entry   (rent + collections)
#   Unit                                               (units + occupancy)
#
# These helpers are consumed by:
#   * Number Cards  (Custom type -> methods below)
#   * Dashboard Chart Sources (pms_monthly_collected_rent, pms_rent_year_comparison)
# ---------------------------------------------------------------------------

import frappe
from frappe.utils import (
    add_days, add_months, date_diff, flt, formatdate, get_first_day, get_last_day, getdate, nowdate,
)

# Sub-query: every Sales Invoice that was raised from a rent schedule row.
# This is what makes "rent" distinct from any other invoice on the site.
RENT_INVOICES = """
    SELECT sales_invoice FROM `tabRent Schedule`
    WHERE sales_invoice IS NOT NULL AND sales_invoice != ''
"""


# --------------------------------------------------------------------------
# Collections (real cash received, by Payment Entry posting date)
# --------------------------------------------------------------------------
def collected_between(start, end):
    """Total rent actually collected (allocated) between two dates."""
    val = frappe.db.sql(
        f"""
        SELECT COALESCE(SUM(per.allocated_amount), 0)
        FROM `tabPayment Entry Reference` per
        INNER JOIN `tabPayment Entry` pe
                ON pe.name = per.parent AND pe.docstatus = 1
        WHERE per.reference_doctype = 'Sales Invoice'
          AND per.reference_name IN ({RENT_INVOICES})
          AND pe.posting_date BETWEEN %(start)s AND %(end)s
        """,
        {"start": start, "end": end},
    )
    return flt(val[0][0]) if val else 0.0


def collected_by_month(start, end):
    """{'YYYY-MM': amount} of rent collected per month in the range."""
    rows = frappe.db.sql(
        f"""
        SELECT DATE_FORMAT(pe.posting_date, '%%Y-%%m') AS ym,
               COALESCE(SUM(per.allocated_amount), 0)  AS amt
        FROM `tabPayment Entry Reference` per
        INNER JOIN `tabPayment Entry` pe
                ON pe.name = per.parent AND pe.docstatus = 1
        WHERE per.reference_doctype = 'Sales Invoice'
          AND per.reference_name IN ({RENT_INVOICES})
          AND pe.posting_date BETWEEN %(start)s AND %(end)s
        GROUP BY ym
        """,
        {"start": start, "end": end},
        as_dict=True,
    )
    return {r.ym: flt(r.amt) for r in rows}


# --------------------------------------------------------------------------
# Receivables (invoiced but not yet paid)
# --------------------------------------------------------------------------
def outstanding_total():
    val = frappe.db.sql(
        f"""
        SELECT COALESCE(SUM(si.outstanding_amount), 0)
        FROM `tabSales Invoice` si
        WHERE si.docstatus = 1
          AND si.name IN ({RENT_INVOICES})
        """
    )
    return flt(val[0][0]) if val else 0.0


# --------------------------------------------------------------------------
# Occupancy (from Unit records)
# --------------------------------------------------------------------------
def occupancy():
    """Return (occupied, total, rate_percent)."""
    total = frappe.db.count("Unit")
    occupied = frappe.db.count("Unit", {"status": "Occupied"})
    rate = (occupied / total * 100) if total else 0.0
    return occupied, total, rate


# --------------------------------------------------------------------------
# Number Card methods  (Custom type -> return {"value": .., "fieldtype": ..})
# --------------------------------------------------------------------------
def _check_dashboard_access():
    """Number-card methods are whitelisted, so any logged-in user (portal
    tenants and owners too) can call them: same check as financial_overview."""
    if not (
        frappe.has_permission("Lease Agreement", "read")
        or frappe.has_permission("Sales Invoice", "read")
    ):
        frappe.throw(frappe._("Not permitted"), frappe.PermissionError)


@frappe.whitelist()
def rent_collected_mtd(filters=None):
    _check_dashboard_access()
    today = getdate(nowdate())
    start = get_first_day(today)
    end = get_last_day(today)
    return {"value": collected_between(start, end), "fieldtype": "Currency"}


@frappe.whitelist()
def rent_outstanding(filters=None):
    _check_dashboard_access()
    return {"value": outstanding_total(), "fieldtype": "Currency"}


@frappe.whitelist()
def occupancy_rate(filters=None):
    _check_dashboard_access()
    occupied, total, rate = occupancy()
    return {"value": flt(rate, 1), "fieldtype": "Percent"}



# ===========================================================================
# Desk dashboard  ·  /app/pms-dashboard
# ---------------------------------------------------------------------------
# One endpoint that feeds the whole "Financial" page in a single round trip.
# Every block is guarded so a missing doctype or an empty site returns zeros
# instead of a traceback.
# ===========================================================================

MONTH_LABELS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

EXPENSE_DT = "Purchase Invoice"


def _has_dt(doctype):
    try:
        return bool(frappe.db.exists("DocType", doctype))
    except Exception:
        return False


# --------------------------------------------------------------------------
# Expenses (Purchase Invoices — what the portfolio actually spends)
# --------------------------------------------------------------------------
def expense_between(start, end):
    if not _has_dt(EXPENSE_DT):
        return 0.0
    val = frappe.db.sql(
        """
        SELECT COALESCE(SUM(pi.base_grand_total), 0)
        FROM `tabPurchase Invoice` pi
        WHERE pi.docstatus = 1
          AND pi.posting_date BETWEEN %(start)s AND %(end)s
        """,
        {"start": start, "end": end},
    )
    return flt(val[0][0]) if val else 0.0


def expense_by_month(start, end):
    if not _has_dt(EXPENSE_DT):
        return {}
    rows = frappe.db.sql(
        """
        SELECT DATE_FORMAT(pi.posting_date, '%%Y-%%m') AS ym,
               COALESCE(SUM(pi.base_grand_total), 0)   AS amt
        FROM `tabPurchase Invoice` pi
        WHERE pi.docstatus = 1
          AND pi.posting_date BETWEEN %(start)s AND %(end)s
        GROUP BY ym
        """,
        {"start": start, "end": end},
        as_dict=True,
    )
    return {r.ym: flt(r.amt) for r in rows}


def expense_breakdown(start, end, limit=5):
    """Top spend categories (by Item Group) for the donut."""
    if not _has_dt(EXPENSE_DT):
        return []
    rows = frappe.db.sql(
        """
        SELECT COALESCE(NULLIF(pii.item_group, ''), 'Uncategorised') AS label,
               COALESCE(SUM(pii.base_net_amount), 0)                 AS amount
        FROM `tabPurchase Invoice Item` pii
        INNER JOIN `tabPurchase Invoice` pi
                ON pi.name = pii.parent AND pi.docstatus = 1
        WHERE pi.posting_date BETWEEN %(start)s AND %(end)s
        GROUP BY label
        HAVING amount > 0
        ORDER BY amount DESC
        """,
        {"start": start, "end": end},
        as_dict=True,
    )
    top = [{"label": r.label, "amount": flt(r.amount)} for r in rows[:limit]]
    rest = sum(flt(r.amount) for r in rows[limit:])
    if rest > 0:
        top.append({"label": "Others", "amount": rest})
    return top


# --------------------------------------------------------------------------
# Unit mix (how the portfolio splits across Unit Types)
# --------------------------------------------------------------------------
def units_by_type(limit=6):
    """Unit count per Unit Type, split into occupied / vacant.

    Reads Unit records directly, so the totals here always add up to
    `portfolio.total_units`. Anything past `limit` is folded into a single
    'Others' row so the panel never scrolls forever.
    """
    try:
        rows = frappe.db.sql(
            """
            SELECT COALESCE(NULLIF(u.unit_type, ''), 'Unassigned') AS label,
                   COUNT(u.name)                                   AS total,
                   COALESCE(SUM(CASE WHEN u.status = 'Occupied'
                                     THEN 1 ELSE 0 END), 0)        AS occupied
            FROM `tabUnit` u
            GROUP BY label
            ORDER BY total DESC, label ASC
            """,
            as_dict=True,
        )
    except Exception:
        # missing Unit doctype on a fresh bench shouldn't break the page
        return []

    def _row(label, total, occupied, linkable=True):
        total = int(total or 0)
        occupied = int(occupied or 0)
        return {
            "label": label,
            "total": total,
            "occupied": occupied,
            "vacant": max(0, total - occupied),
            "linkable": 1 if linkable else 0,
        }

    top = [_row(r.label, r.total, r.occupied, r.label != "Unassigned") for r in rows[:limit]]

    rest = rows[limit:]
    if rest:
        top.append(
            _row(
                "Others",
                sum(int(r.total or 0) for r in rest),
                sum(int(r.occupied or 0) for r in rest),
                linkable=False,
            )
        )
    return top


# --------------------------------------------------------------------------
# Receivables detail
# --------------------------------------------------------------------------
def overdue_summary():
    """(overdue_amount, overdue_invoice_count) on rent invoices past due date."""
    row = frappe.db.sql(
        f"""
        SELECT COALESCE(SUM(si.outstanding_amount), 0), COUNT(si.name)
        FROM `tabSales Invoice` si
        WHERE si.docstatus = 1
          AND si.outstanding_amount > 0
          AND si.due_date < %(today)s
          AND si.name IN ({RENT_INVOICES})
        """,
        {"today": nowdate()},
    )
    if not row:
        return 0.0, 0
    return flt(row[0][0]), int(row[0][1] or 0)


# --------------------------------------------------------------------------
# Lease renewals (leases ending in the next 90 days, and how many get renewed)
# --------------------------------------------------------------------------
RENEWAL_WINDOW = 90  # days ahead
RENEWAL_LIST_LIMIT = 8


def _renewal_stage(lease, renewal_docstatus):
    if renewal_docstatus == 1:
        return "Renewed"
    if renewal_docstatus == 0:
        return "Offer Drafted"
    if lease.status == "Notice Given":
        return "Moving Out"
    return "Not Started"


def lease_renewals():
    """Leases ending within RENEWAL_WINDOW days, where each one stands, and
    the share of leases that ended in the last 12 months that were renewed.
    A renewal is a Lease Agreement whose renewed_from is the old lease."""
    empty = {
        "window": RENEWAL_WINDOW,
        "due_30": 0, "due_60": 0, "due_90": 0,
        "stages": {"Renewed": 0, "Offer Drafted": 0, "Moving Out": 0, "Not Started": 0},
        "rent_at_risk": 0.0,
        "rate": None, "ended_12m": 0, "renewed_12m": 0,
        "upcoming": [],
    }
    if not _has_dt("Lease Agreement"):
        return empty

    today = getdate(nowdate())
    leases = frappe.get_all(
        "Lease Agreement",
        filters={
            "docstatus": 1,
            "status": ["in", ["Active", "Notice Given"]],
            "end_date": ["between", [today, add_days(today, RENEWAL_WINDOW)]],
        },
        fields=["name", "tenant", "status", "end_date", "rent_amount", "total_rent"],
        order_by="end_date asc, name asc",
    )

    # the latest non-cancelled renewal of each lease (submitted wins over draft)
    renewal_of = {}
    if leases:
        for r in frappe.get_all(
            "Lease Agreement",
            filters={"renewed_from": ["in", [l.name for l in leases]], "docstatus": ["<", 2]},
            fields=["name", "renewed_from", "docstatus"],
        ):
            if renewal_of.get(r.renewed_from, {}).get("docstatus") != 1:
                renewal_of[r.renewed_from] = r

    units = {}
    if leases:
        for u in frappe.get_all(
            "Lease Agreement Unit",
            filters={"parenttype": "Lease Agreement", "parent": ["in", [l.name for l in leases]]},
            fields=["parent", "unit_id"],
            order_by="idx asc",
        ):
            if u.unit_id:
                units.setdefault(u.parent, []).append(u.unit_id)

    tenant_names = {}
    tenants = list({l.tenant for l in leases if l.tenant})
    if tenants:
        tenant_names = dict(frappe.get_all(
            "Tenant", filters={"name": ["in", tenants]}, fields=["name", "full_name"], as_list=True
        ))

    out = empty
    rows = []
    for lease in leases:
        days_left = date_diff(lease.end_date, today)
        if days_left <= 30:
            out["due_30"] += 1
        elif days_left <= 60:
            out["due_60"] += 1
        else:
            out["due_90"] += 1

        renewal = renewal_of.get(lease.name)
        stage = _renewal_stage(lease, renewal.docstatus if renewal else None)
        out["stages"][stage] += 1
        rent = flt(lease.rent_amount) or flt(lease.total_rent)
        if stage in ("Not Started", "Moving Out"):
            out["rent_at_risk"] += rent

        rows.append({
            "lease": lease.name,
            "tenant": tenant_names.get(lease.tenant) or lease.tenant,
            "units": ", ".join(units.get(lease.name, [])),
            "end_date": formatdate(lease.end_date, "d MMM yyyy"),
            "days_left": days_left,
            "rent": rent,
            "stage": stage,
            "renewal": renewal.name if renewal else None,
        })

    # leases that still need someone to act come first, then by end date
    order = {"Not Started": 0, "Offer Drafted": 1, "Moving Out": 2, "Renewed": 3}
    rows.sort(key=lambda r: (order[r["stage"]], r["days_left"]))
    out["upcoming"] = rows[:RENEWAL_LIST_LIMIT]

    # renewal rate: leases that ended in the last 12 months that were renewed
    ended = frappe.get_all(
        "Lease Agreement",
        filters={"docstatus": 1, "end_date": ["between", [add_months(today, -12), add_days(today, -1)]]},
        pluck="name",
    )
    if ended:
        renewed = set(frappe.get_all(
            "Lease Agreement",
            filters={"renewed_from": ["in", ended], "docstatus": 1},
            pluck="renewed_from",
        ))
        out["ended_12m"] = len(ended)
        out["renewed_12m"] = len(renewed)
        out["rate"] = flt(len(renewed) / len(ended) * 100, 1)
    return out


# --------------------------------------------------------------------------
# Month buckets for the selected period
# --------------------------------------------------------------------------
def _buckets(period):
    """Return a list of (first_day_date, short_label) for the period."""
    today = getdate(nowdate())
    if period == "last_6":
        months = [add_months(get_first_day(today), -i) for i in range(5, -1, -1)]
    elif period == "last_12":
        months = [add_months(get_first_day(today), -i) for i in range(11, -1, -1)]
    else:  # this_year — Jan..Dec of the current calendar year
        months = [getdate(f"{today.year}-{m:02d}-01") for m in range(1, 13)]
    return [(m, formatdate(m, "MMM")) for m in months]


def _series(bucket_map, months):
    return [flt(bucket_map.get(m.strftime("%Y-%m"), 0)) for m in months]


def _pct_change(current, previous):
    if not previous:
        return None
    return flt(((current - previous) / previous) * 100, 1)


# --------------------------------------------------------------------------
# The endpoint
# --------------------------------------------------------------------------
@frappe.whitelist()
def financial_overview(period="this_year"):
    # whitelisted, so don't rely on the Page's role check alone
    if not (
        frappe.has_permission("Lease Agreement", "read")
        or frappe.has_permission("Sales Invoice", "read")
    ):
        frappe.throw(frappe._("Not permitted"), frappe.PermissionError)

    today = getdate(nowdate())

    # ---- month buckets / series -----------------------------------------
    buckets = _buckets(period)
    months = [b[0] for b in buckets]
    labels = [b[1] for b in buckets]
    range_start = months[0]
    range_end = get_last_day(months[-1])

    income_map = collected_by_month(range_start, range_end)
    expense_map = expense_by_month(range_start, range_end)

    income_series = _series(income_map, months)
    expense_series = _series(expense_map, months)
    net_series = [flt(i - e) for i, e in zip(income_series, expense_series)]

    # ---- this month vs last month ---------------------------------------
    m_start, m_end = get_first_day(today), get_last_day(today)
    p_start = get_first_day(add_months(today, -1))
    p_end = get_last_day(add_months(today, -1))

    income_mtd = collected_between(m_start, m_end)
    income_prev = collected_between(p_start, p_end)
    expense_mtd = expense_between(m_start, m_end)
    expense_prev = expense_between(p_start, p_end)
    net_mtd = income_mtd - expense_mtd
    net_prev = income_prev - expense_prev

    # ---- receivables -----------------------------------------------------
    outstanding = outstanding_total()
    overdue_amount, overdue_count = overdue_summary()

    # ---- portfolio -------------------------------------------------------
    occupied, total_units, occ_rate = occupancy()
    active_leases = frappe.db.count(
        "Lease Agreement", {"status": "Active", "docstatus": 1}
    ) if _has_dt("Lease Agreement") else 0
    open_maintenance = frappe.db.count(
        "Maintenance Request", {"status": ["in", ["Open", "In Progress"]]}
    ) if _has_dt("Maintenance Request") else 0

    # ---- year comparison -------------------------------------------------
    this_year, last_year = today.year, today.year - 1
    ty_map = collected_by_month(f"{this_year}-01-01", f"{this_year}-12-31")
    ly_map = collected_by_month(f"{last_year}-01-01", f"{last_year}-12-31")
    ty_values = [flt(ty_map.get(f"{this_year}-{m:02d}", 0)) for m in range(1, 13)]
    ly_values = [flt(ly_map.get(f"{last_year}-{m:02d}", 0)) for m in range(1, 13)]

    return {
        "currency": frappe.defaults.get_global_default("currency") or "INR",
        "period": period,
        "as_on": formatdate(today, "d MMM yyyy"),
        "cards": {
            "income": {"value": income_mtd, "change": _pct_change(income_mtd, income_prev)},
            "expense": {"value": expense_mtd, "change": _pct_change(expense_mtd, expense_prev)},
            "net": {"value": net_mtd, "change": _pct_change(net_mtd, net_prev)},
            "pending": {
                "value": outstanding,
                "overdue_amount": overdue_amount,
                "overdue_count": overdue_count,
            },
        },
        "cash_flow": {
            "labels": labels,
            "income": income_series,
            "expenses": expense_series,
            "net": net_series,
        },
        "expense_breakdown": {
            "total": sum(expense_series),
            "rows": expense_breakdown(range_start, range_end),
        },
        "collection_split": [
            {"label": "Collected", "amount": sum(income_series)},
            {"label": "Outstanding", "amount": outstanding},
        ],
        "revenue_comparison": {
            "labels": MONTH_LABELS,
            "this_year": {"name": str(this_year), "values": ty_values},
            "last_year": {"name": str(last_year), "values": ly_values},
        },
        "unit_mix": units_by_type(),
        "portfolio": {
            "occupied_units": occupied,
            "total_units": total_units,
            "vacant_units": max(0, total_units - occupied),
            "occupancy_rate": flt(occ_rate, 1),
            "active_leases": active_leases,
            "open_maintenance": open_maintenance,
        },
        "renewals": lease_renewals(),
    }