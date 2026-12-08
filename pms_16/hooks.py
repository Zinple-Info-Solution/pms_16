app_name = "pms_16"
app_title = "Pms 16"
app_publisher = "akshay"
app_description = "APP FOR Property Management System"
app_email = "akshayr@zinplemail.com"
app_license = "mit"

# A new site gets these too (patches are skipped on install)
after_install = [
    "pms_16.patches.v16_2.create_work_order_workflow.execute",
    "pms_16.patches.v16_2.create_default_amenities.execute",
    "pms_16.pms_16.workspace_sync.reset_pms_workspace",
]

# Every migrate resets the PMS workspace + sidebar to the version in git,
# so all sites look the same even if someone edited them in the UI.
after_migrate = ["pms_16.pms_16.workspace_sync.reset_pms_workspace"]

# Apps screen (Frappe v16 desk)
add_to_apps_screen = [
	{
		"name": "pms_16",
		"logo": "/assets/frappe/images/frappe-framework-logo.svg",
		"title": "PMS",
		"route": "/app/pms",
	},
]


# ------------------------------------------------------------------
# The financial dashboard now lives inside the desk as a standard Page
# (pms/pms/page/pms_dashboard  ->  /app/pms-dashboard).
# The old portal page at /pms_dashboard is gone; keep old bookmarks working.
# ------------------------------------------------------------------
website_redirects = [
    {"source": "/pms_dashboard", "target": "/app/pms-dashboard"},
    {"source": "/pms-dashboard", "target": "/app/pms-dashboard"},
]

standard_portal_menu_items = [
    {"title": "My Lease", "route": "/my-lease", "reference_doctype": "Lease Agreement", "role": "Tenant"},
    {"title": "My Properties", "route": "/my-property", "reference_doctype": "Owner Statement", "role": "Owner"},
    {"title": "My Work Orders", "route": "/my-work-orders", "reference_doctype": "Work Order", "role": "Vendor"},
]

# ------------------------------------------------------------------
# Document Events — keep Rent Schedule in sync with invoice payments
# ------------------------------------------------------------------
doc_events = {
    "Sales Invoice": {
        "on_submit": "pms_16.pms_16.billing.on_invoice_change",
        "on_update_after_submit": "pms_16.pms_16.billing.on_invoice_change",
        "on_cancel": "pms_16.pms_16.billing.on_invoice_change",
        "on_trash": "pms_16.pms_16.billing.on_invoice_trash",
    },
    "Payment Entry": {
        "on_submit": "pms_16.pms_16.billing.on_payment_entry",
        "on_cancel": "pms_16.pms_16.billing.on_payment_entry",
    },
    "Move Out": {
        "on_submit": "pms_16.pms_16.billing.on_move_out",
    },
}

# ------------------------------------------------------------------
# Scheduled Tasks
# ------------------------------------------------------------------
scheduler_events = {
    "hourly": [
        "pms_16.pms_16.maintenance.escalate_overdue_work_orders",
    ],
    "daily": [
        "pms_16.pms_16.tasks.check_lease_expiry",
        "pms_16.pms_16.tasks.send_lease_expiry_reminders",
        "pms_16.pms_16.tasks.send_signature_reminders",
        "pms_16.pms_16.tasks.send_renewal_offers",
        "pms_16.pms_16.tasks.apply_rent_escalations",
        "pms_16.pms_16.billing.generate_due_invoices",
        "pms_16.pms_16.billing.apply_late_fees",
        "pms_16.pms_16.tasks.send_overdue_rent_reminders",
        "pms_16.pms_16.maintenance.generate_preventive_work_orders",
    ],
    "monthly": [
        "pms_16.pms_16.owner_accounting.generate_monthly_owner_statements",
    ],
}

# Used by the PMS print formats
jinja = {
    "methods": [
        "pms_16.pms_16.print_lease.get_lease_print_data",
        "pms_16.pms_16.print_billing.get_invoice_print_data",
        "pms_16.pms_16.print_billing.get_payment_print_data",
    ],
}

# ------------------------------------------------------------------
# Fixtures  (export custom fields on Asset / Sales Invoice Item etc.)
# Run:  bench --site <site> export-fixtures
# ------------------------------------------------------------------
fixtures = [
    {
        "dt": "Custom Field",
        "filters": [
            [
                "dt",
                "in",
                ["Asset", "Sales Invoice Item", "Maintenance Schedule Item"],
            ]
        ],
    },
]

# ------------------------------------------------------------------
# Ship the PMS Financial dashboard with the app.
#
# Frappe already imports "Dashboard Chart Source" records from module
# folders on migrate. Declaring the three below tells `bench migrate`
# to also import our standard Dashboard, Dashboard Chart and Number Card
# records from  pms_16/pms_16/{dashboard,dashboard_chart,number_card}/<name>/.
# ------------------------------------------------------------------
importable_doctypes = [
    "Dashboard Chart",
    "Number Card",
    "Dashboard",
]
