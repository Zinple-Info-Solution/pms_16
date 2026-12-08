"""Keep the PMS workspace and sidebar identical on every site.

`bench migrate` skips a JSON file when the site's copy was edited later
(for example with the workspace "Edit" button), so sites slowly drift
apart. After every migrate and install we re-import both files from the
app, so the version in git always wins.
"""

import os

import frappe
from frappe.modules.import_file import import_file_by_path

APP_PATH = frappe.get_app_path("pms_16")

FILES = (
	os.path.join(APP_PATH, "pms_16", "workspace", "pms", "pms.json"),
	os.path.join(APP_PATH, "workspace_sidebar", "pms.json"),
)


def reset_pms_workspace():
	for path in FILES:
		if os.path.exists(path):
			import_file_by_path(path, force=True, ignore_version=True)

	# drop per-user copies of the PMS workspace so nobody sees an old layout
	for name in frappe.get_all(
		"Workspace", filters={"label": "PMS", "for_user": ["is", "set"]}, pluck="name"
	):
		frappe.delete_doc("Workspace", name, force=True, ignore_permissions=True)

	frappe.clear_cache()
