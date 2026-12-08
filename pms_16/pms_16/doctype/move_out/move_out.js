// Copyright (c) 2026, admin and contributors
// For license information, please see license.txt

(() => {
    // One Move Out covers one or more units of the lease. Checklist, meter and
    // attachment rows each say which unit they are about.
    const DOCTYPE = "Move Out";
    const UNIT_TABLES = ["condition_checklist", "meter_readings", "attachments"];
    // Both Move In and Move Out register these child-table events: act on our own form only.
    const own = fn => (frm, cdt, cdn) => frm.doctype === DOCTYPE && fn(frm, cdt, cdn);

    frappe.ui.form.on("Move Out", {
        setup(frm) {
            frm.set_query("unit", "units", () => ({ filters: { name: ["in", frm._lease_units || []] } }));
            UNIT_TABLES.forEach(table => {
                if (frm.fields_dict[table]) {
                    frm.set_query("unit", table, () => ({ filters: { name: ["in", unit_ids(frm)] } }));
                }
            });
        },

        refresh(frm) {
            load_lease_units(frm);
            set_attachment_item_options(frm);
        },

        lease(frm) {
            load_lease_units(frm).then(() => {
                if (frm.doc.lease && !unit_ids(frm).length) {
                    (frm._lease_units || []).forEach(unit => frm.add_child("units", { unit }));
                    frm.refresh_field("units");
                    add_template_rows(frm);
                }
            });
        },

        condition_checklist_remove(frm) { set_attachment_item_options(frm); },

        checklist_template(frm) {
            if (!frm.doc.checklist_template) return;
            const fill = () => {
                frm.clear_table("condition_checklist");
                add_template_rows(frm);
            };
            if ((frm.doc.condition_checklist || []).length) {
                frappe.confirm(
                    __("Replace the current checklist with the items from {0}?", [frm.doc.checklist_template]),
                    fill
                );
            } else {
                fill();
            }
        },
    });

    frappe.ui.form.on("Move Unit", {
        unit: own(frm => add_template_rows(frm)),
        units_remove: own(frm => drop_rows_of_removed_units(frm)),
    });

    frappe.ui.form.on("Move In Checklist Item", {
        item: own(frm => set_attachment_item_options(frm)),
        unit: own(frm => set_attachment_item_options(frm)),
        condition_checklist_add: own((frm, cdt, cdn) => {
            default_unit(frm, cdt, cdn);
            set_attachment_item_options(frm);
        }),
    });

    frappe.ui.form.on("Move Checklist Attachment", {
        attachments_add: own((frm, cdt, cdn) => default_unit(frm, cdt, cdn)),
    });

    frappe.ui.form.on("Move In Meter Reading", {
        meter_readings_add: own((frm, cdt, cdn) => default_unit(frm, cdt, cdn)),
    });

    function unit_ids(frm) {
        return (frm.doc.units || []).map(r => r.unit).filter(Boolean);
    }

    function load_lease_units(frm) {
        if (!frm.doc.lease) {
            frm._lease_units = [];
            return Promise.resolve();
        }
        return frappe.db.get_doc("Lease Agreement", frm.doc.lease).then(lease => {
            frm._lease_units = (lease.units || []).map(r => r.unit_id).filter(Boolean);
        });
    }

    // A new row starts on the only unit, so single-unit documents never ask.
    function default_unit(frm, cdt, cdn) {
        const units = unit_ids(frm);
        if (units.length === 1) frappe.model.set_value(cdt, cdn, "unit", units[0]);
    }

    // The template's items for every unit that has no checklist rows yet.
    function add_template_rows(frm) {
        if (!frm.doc.checklist_template) return;
        const have = new Set((frm.doc.condition_checklist || []).map(r => r.unit));
        const todo = unit_ids(frm).filter(u => !have.has(u));
        if (!todo.length) return;
        frappe.db.get_doc("Inspection Template", frm.doc.checklist_template).then(template => {
            todo.forEach(unit => {
                (template.items || []).forEach(row => {
                    frm.add_child("condition_checklist", { unit, item: row.item_name, condition: "Good" });
                });
            });
            frm.refresh_field("condition_checklist");
            set_attachment_item_options(frm);
        });
    }

    function drop_rows_of_removed_units(frm) {
        const units = new Set(unit_ids(frm));
        UNIT_TABLES.forEach(table => {
            if (!frm.fields_dict[table]) return;
            const keep = (frm.doc[table] || []).filter(r => !r.unit || units.has(r.unit));
            if (keep.length !== (frm.doc[table] || []).length) {
                frm.doc[table] = keep;
                keep.forEach((r, i) => (r.idx = i + 1));
                frm.refresh_field(table);
            }
        });
        set_attachment_item_options(frm);
    }

    // The Attachments table's "Checklist Item" dropdown lists this
    // document's own checklist items.
    function set_attachment_item_options(frm) {
        const items = [...new Set((frm.doc.condition_checklist || []).map(r => r.item).filter(Boolean))];
        frm.fields_dict.attachments.grid.update_docfield_property("item", "options", [""].concat(items));
        frm.set_df_property("attachments", "description", items.length
            ? __("Extra photos, videos or documents per unit and checklist item. Can be added after submission.")
            : __("Add items to the Condition Checklist above (or pick a Checklist Template) to attach files to them."));
        frm.refresh_field("attachments");
    }
})();
