// Copyright (c) 2026, admin and contributors
frappe.ui.form.on('Service Apartment Booking', {

    setup(frm) {
        frm.set_query('unit', () => {
            let filters = {};
            if (frm.doc.building) filters.property = frm.doc.building;
            return { filters };
        });
        frm.set_query('amenity', 'amenities', () => ({ filters: { is_active: 1 } }));
    },

    refresh(frm) {
        set_amenity_columns(frm);
        if (frm.is_new()) return;

        const call = (method, then) => frappe.call({
            method: method,
            doc: frm.doc,
            callback(r) {
                frm.reload_doc();
                if (then) then(r);
            }
        });

        if (frm.doc.status === 'Booked') {
            frm.add_custom_button(__('Check In'), () => {
                const go = () => call('check_in_guest');
                frm.is_dirty() ? frm.save().then(go) : go();
            }).addClass('btn-primary');
            frm.add_custom_button(__('Cancel Booking'), () =>
                frappe.confirm(__('Cancel this booking?'), () => call('cancel_booking')));
        }

        if (frm.doc.status === 'Checked In') {
            frm.add_custom_button(__('Check Out'), () => {
                // Check-out reads the saved amenity results, so save first
                const go = () => call('check_out_guest');
                frm.is_dirty() ? frm.save().then(go) : go();
            }).addClass('btn-primary');
        }

        if (['Checked In', 'Checked Out'].includes(frm.doc.status) && !frm.doc.sales_invoice) {
            frm.add_custom_button(__('Sales Invoice'), () =>
                call('make_invoice', (r) => {
                    if (r.message) frappe.set_route('Form', 'Sales Invoice', r.message);
                }), __('Create'));

            if (frm.doc.booking_group) {
                frm.add_custom_button(__('Group Invoice'), () =>
                    frappe.call({
                        method: 'pms_16.pms_16.doctype.service_apartment_booking.service_apartment_booking.make_group_invoice',
                        args: { booking_group: frm.doc.booking_group },
                        callback(r) {
                            if (r.message) frappe.set_route('Form', 'Sales Invoice', r.message);
                        },
                    }), __('Create'));
            }
        }

        if (frm.doc.booking_group) {
            frm.add_custom_button(__('Group Bookings'), () =>
                frappe.set_route('List', 'Service Apartment Booking', { booking_group: frm.doc.booking_group }));
        }
    },

    check_in(frm)  { recalc(frm); },
    check_out(frm) { recalc(frm); },
    rate_per_night(frm)  { recalc(frm); },
    extra_charges(frm)   { recalc(frm); },
    discount_amount(frm) { recalc(frm); },

    unit(frm) {
        load_unit_amenities(frm);
        if (frm.doc.unit && !flt(frm.doc.rate_per_night)) {
            frappe.db.get_value('Unit', frm.doc.unit, 'monthly_rent')
                .then(r => {
                    if (r.message && r.message.monthly_rent) {
                        frm.set_value('rate_per_night',
                            flt(r.message.monthly_rent) / 30);
                    }
                });
        }
    }
});

frappe.ui.form.on('Booking Amenity', {
    check_out_condition(frm, cdt, cdn) {
        const row = locals[cdt][cdn];
        if (['Damaged', 'Missing'].includes(row.check_out_condition)) {
            // Suggest the replacement cost; it can be changed
            if (!flt(row.charge) && row.amenity) {
                frappe.db.get_value('Amenity', row.amenity, 'replacement_cost').then(r => {
                    const cost = flt(r.message && r.message.replacement_cost);
                    if (cost) frappe.model.set_value(cdt, cdn, 'charge', cost * (row.qty || 1));
                });
            }
        } else if (row.check_out_condition === 'Good') {
            frappe.model.set_value(cdt, cdn, 'charge', 0);
        }
    },
    charge(frm) { recalc(frm); },
    amenities_remove(frm) { recalc(frm); },
});

function load_unit_amenities(frm) {
    if (!frm.doc.unit || frm.doc.status !== 'Booked') return;
    const fill = () => frappe.db.get_doc('Unit', frm.doc.unit).then(unit => {
        frm.clear_table('amenities');
        (unit.amenities || []).forEach(a => {
            if (a.condition === 'Missing') return;
            frm.add_child('amenities', {
                amenity: a.amenity,
                qty: a.qty,
                check_in_condition: a.condition,
                remarks: a.remarks,
            });
        });
        frm.refresh_field('amenities');
        recalc(frm);
    });
    if ((frm.doc.amenities || []).length) {
        frappe.confirm(__('Replace the amenities with the ones in unit {0}?', [frm.doc.unit]), fill);
    } else {
        fill();
    }
}

function set_amenity_columns(frm) {
    // Check-out columns matter only once the guest is in; after check-out
    // or cancellation the table is final.
    const grid = frm.get_field('amenities').grid;
    const locked = ['Checked Out', 'Cancelled'].includes(frm.doc.status);
    const before_stay = frm.doc.status === 'Booked';
    frm.set_df_property('amenities', 'read_only', locked ? 1 : 0);
    grid.update_docfield_property('check_out_condition', 'read_only', before_stay ? 1 : 0);
    grid.update_docfield_property('charge', 'read_only', before_stay ? 1 : 0);
    grid.update_docfield_property('check_in_condition', 'read_only', before_stay ? 0 : 1);
}

function recalc(frm) {
    const amenity_charges = (frm.doc.amenities || []).reduce((s, r) => s + flt(r.charge), 0);
    frm.set_value('amenity_charges', amenity_charges);
    let nights = flt(frm.doc.no_of_nights);
    if (frm.doc.check_in && frm.doc.check_out) {
        nights = Math.max(frappe.datetime.get_day_diff(frm.doc.check_out, frm.doc.check_in), 0);
        frm.set_value('no_of_nights', nights);
    }
    frm.set_value('total_amount',
        flt(frm.doc.rate_per_night) * nights
        + flt(frm.doc.extra_charges)
        + amenity_charges
        - flt(frm.doc.discount_amount));
}
