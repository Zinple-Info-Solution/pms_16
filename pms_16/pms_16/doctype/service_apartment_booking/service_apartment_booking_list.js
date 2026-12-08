// Copyright (c) 2026, admin and contributors
frappe.listview_settings["Service Apartment Booking"] = {
    onload(listview) {
        if (!frappe.model.can_create("Service Apartment Booking")) return;
        listview.page.add_inner_button(__("Book Multiple Units"), () => book_multiple_units());
    },
};

// One booking per unit, for the same guest and dates, linked as a group so
// they can be billed on one invoice.
function book_multiple_units() {
    const dialog = new frappe.ui.Dialog({
        title: __("Book Multiple Units"),
        size: "large",
        fields: [
            { fieldname: "guest", fieldtype: "Link", options: "Tenant", label: __("Guest (Tenant)"), reqd: 1 },
            {
                fieldname: "building", fieldtype: "Link", options: "Property", label: __("Building"), reqd: 1,
                change: () => dialog.set_value("units", []),
            },
            { fieldtype: "Column Break" },
            { fieldname: "check_in", fieldtype: "Datetime", label: __("Check In"), reqd: 1 },
            { fieldname: "check_out", fieldtype: "Datetime", label: __("Check Out"), reqd: 1 },
            { fieldtype: "Section Break" },
            {
                fieldname: "units", fieldtype: "MultiSelectList", label: __("Units"), reqd: 1,
                description: __("Units already booked for these dates or under an active lease can't be booked."),
                get_data(txt) {
                    const building = dialog.get_value("building");
                    if (!building) {
                        frappe.show_alert({ message: __("Pick the Building first"), indicator: "orange" });
                        return [];
                    }
                    return frappe.db.get_list("Unit", {
                        filters: { property: building, name: ["like", `%${txt || ""}%`] },
                        fields: ["name", "unit_type", "status"],
                        order_by: "name asc",
                        limit: 100,
                    }).then(rows => rows.map(r => ({
                        value: r.name,
                        description: [r.unit_type, __(r.status)].filter(Boolean).join(" · "),
                    })));
                },
            },
            {
                fieldname: "rate_per_night", fieldtype: "Currency", label: __("Rate Per Night"),
                description: __("Same rate for every unit. Leave 0 to use each unit's own rate."),
            },
            { fieldname: "notes", fieldtype: "Small Text", label: __("Notes") },
        ],
        primary_action_label: __("Book"),
        primary_action(values) {
            frappe.call({
                method: "pms_16.pms_16.doctype.service_apartment_booking.service_apartment_booking.book_multiple_units",
                args: values,
                freeze: true,
                freeze_message: __("Booking units..."),
                callback(r) {
                    if (!r.message) return;
                    dialog.hide();
                    const { group, bookings } = r.message;
                    frappe.show_alert({
                        message: __("{0} bookings created", [bookings.length]),
                        indicator: "green",
                    });
                    if (group) {
                        frappe.set_route("List", "Service Apartment Booking", { booking_group: group });
                    } else {
                        frappe.set_route("Form", "Service Apartment Booking", bookings[0]);
                    }
                },
            });
        },
    });
    dialog.show();
}
