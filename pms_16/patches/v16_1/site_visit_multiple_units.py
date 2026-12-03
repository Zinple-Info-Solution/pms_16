"""Site Visit: the single Unit field became a multi-select Units table.
Copy each visit's old unit into the new table and fill its Property."""

import frappe


def execute():
	if not frappe.db.has_column("Site Visit", "unit"):
		return

	visits = frappe.db.sql(
		"""SELECT name, unit, lead FROM `tabSite Visit`
		WHERE IFNULL(unit, '') != ''""",
		as_dict=True,
	)
	for v in visits:
		if frappe.db.exists("Site Visit Unit", {"parenttype": "Site Visit", "parent": v.name, "unit": v.unit}):
			continue
		doc = frappe.get_doc("Site Visit", v.name)
		doc.append("units", {"unit": v.unit})
		if not doc.property:
			doc.property = frappe.db.get_value("Unit", v.unit, "property")
		doc.flags.ignore_validate = True
		doc.flags.ignore_links = True
		doc.save(ignore_permissions=True)
