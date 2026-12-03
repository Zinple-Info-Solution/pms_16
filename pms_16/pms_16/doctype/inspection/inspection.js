// Copyright (c) 2026, admin and contributors
// For license information, please see license.txt

frappe.ui.form.on("Inspection", {
    template(frm) {
        if (!frm.doc.template) return;
        const fill = () => fill_findings_from_template(frm);
        if ((frm.doc.findings || []).length) {
            frappe.confirm(
                __("Replace the current findings with the items from {0}?", [frm.doc.template]),
                fill
            );
        } else {
            fill();
        }
    },
});

function fill_findings_from_template(frm) {
    frappe.db.get_doc("Inspection Template", frm.doc.template).then(template => {
        frm.clear_table("findings");
        (template.items || []).forEach(row => {
            frm.add_child("findings", { item_name: row.item_name, condition: "Good" });
        });
        frm.refresh_field("findings");
        if (!(template.items || []).length) {
            frappe.show_alert({ message: __("Template {0} has no items", [frm.doc.template]), indicator: "orange" });
        }
    });
}
