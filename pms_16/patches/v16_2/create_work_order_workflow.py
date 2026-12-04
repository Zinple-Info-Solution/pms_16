"""Create the Work Order Workflow.

Work Order's Status field is read-only: it only moves through these workflow
buttons (Assign, Start Work, Mark Complete, Close, ...). In v15 the workflow
was made by hand on each site, so a fresh site had no way to change status.
Safe to run again: an existing workflow is left as it is.
"""

import frappe

WORKFLOW = "Work Order Workflow"

ROLES = ("Maintenance Staff", "Property Manager", "Accountant", "Owner")

# state, who may edit a document in that state
STATES = (
    ("Open", "Maintenance Staff", "Warning"),
    ("Assigned", "Maintenance Staff", "Primary"),
    ("Awaiting Owner Approval", "Property Manager", "Warning"),
    ("In Progress", "Maintenance Staff", "Primary"),
    ("Completed", "Maintenance Staff", "Success"),
    ("Closed", "Property Manager", "Success"),
)

# from state, action, to state, role, condition
TRANSITIONS = (
    ("Open", "Assign", "Assigned", "Maintenance Staff", None),
    ("Open", "Assign", "Assigned", "Property Manager", None),
    ("Assigned", "Send for Approval", "Awaiting Owner Approval", "Maintenance Staff", "doc.approval_required == 1"),
    ("Assigned", "Start Work", "In Progress", "Maintenance Staff", "doc.approval_required == 0"),
    ("Awaiting Owner Approval", "Approve", "In Progress", "Property Manager", None),
    ("Awaiting Owner Approval", "Approve", "In Progress", "Accountant", None),
    ("Awaiting Owner Approval", "Approve", "In Progress", "Owner", None),
    ("In Progress", "Mark Complete", "Completed", "Maintenance Staff", None),
    ("Completed", "Close", "Closed", "Property Manager", None),
)


def execute():
    if frappe.db.exists("Workflow", WORKFLOW):
        return
    if frappe.get_all("Workflow", filters={"document_type": "Work Order", "is_active": 1}, limit=1):
        return  # the site already has its own active Work Order workflow

    for role in ROLES:
        if not frappe.db.exists("Role", role):
            frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(
                ignore_permissions=True
            )

    for state, _role, style in STATES:
        if not frappe.db.exists("Workflow State", state):
            frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": state, "style": style}).insert(
                ignore_permissions=True
            )

    for action in {t[1] for t in TRANSITIONS}:
        if not frappe.db.exists("Workflow Action Master", action):
            frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": action}).insert(
                ignore_permissions=True
            )

    frappe.get_doc({
        "doctype": "Workflow",
        "workflow_name": WORKFLOW,
        "document_type": "Work Order",
        "workflow_state_field": "status",
        "is_active": 1,
        "send_email_alert": 0,
        "states": [{"state": s, "doc_status": "0", "allow_edit": r} for s, r, _style in STATES],
        "transitions": [
            {"state": a, "action": act, "next_state": b, "allowed": role, "allow_self_approval": 1,
             "condition": cond}
            for a, act, b, role, cond in TRANSITIONS
        ],
    }).insert(ignore_permissions=True)
