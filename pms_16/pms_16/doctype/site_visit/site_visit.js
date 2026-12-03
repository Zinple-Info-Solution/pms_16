// Copyright (c) 2026, admin and contributors
// For license information, please see license.txt

frappe.ui.form.on("Site Visit", {
    setup(frm) {
        // Only offer units of the visit's property
        frm.set_query("units", () => ({
            filters: frm.doc.property ? { property: frm.doc.property } : {},
        }));
    },

    lead(frm) {
        if (!frm.doc.lead) return;
        // Start with the units the lead is interested in
        frappe.db.get_doc("Property Lead", frm.doc.lead).then(lead => {
            frm.set_value("property", lead.property || frm.doc.property);
            if (!(frm.doc.units || []).length && (lead.interested_units || []).length) {
                frm.set_value("units", lead.interested_units.map(r => ({ unit: r.unit })));
            }
        });
    },

    property(frm) {
        // Drop units that belong to a different property
        const units = frm.doc.units || [];
        if (!frm.doc.property || !units.length) return;
        frappe.db.get_list("Unit", {
            filters: { name: ["in", units.map(r => r.unit)], property: frm.doc.property },
            fields: ["name"],
        }).then(rows => {
            const valid = rows.map(r => r.name);
            if (valid.length !== units.length) {
                frm.set_value("units", units.filter(r => valid.includes(r.unit)).map(r => ({ unit: r.unit })));
            }
        });
    },
});
