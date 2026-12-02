"""Mark patches already run by the v15 `pms` app as run for `pms_16`.

The app was renamed from `pms` to `pms_16` when it moved to Frappe v16, so its
patches changed dotted path (pms.patches.X -> pms_16.patches.X). Frappe records
executed patches by that path, so on a site migrated from v15 every patch would
look new and run a second time. This copies the old Patch Log entries across
under the new names. On a fresh install it finds nothing and does nothing.
"""

import frappe


def execute():
	old_patches = frappe.get_all(
		"Patch Log",
		filters={"patch": ("like", "pms.patches.%"), "skipped": 0},
		pluck="patch",
	)
	for old in old_patches:
		new = "pms_16." + old[len("pms.") :]
		if not frappe.db.exists("Patch Log", {"patch": new}):
			frappe.get_doc({"doctype": "Patch Log", "patch": new}).insert(ignore_permissions=True)
