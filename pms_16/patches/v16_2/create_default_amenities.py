"""A starter list of amenities, so units can be filled in straight away.
Existing amenities are left as they are; add or rename them freely."""

import frappe

AMENITIES = (
    ("Bed", "Furniture"),
    ("Mattress", "Furniture"),
    ("Wardrobe", "Furniture"),
    ("Sofa", "Furniture"),
    ("Dining Table", "Furniture"),
    ("Study Table", "Furniture"),
    ("Chair", "Furniture"),
    ("Curtains", "Furniture"),
    ("Refrigerator", "Appliance"),
    ("Washing Machine", "Appliance"),
    ("Air Conditioner", "Appliance"),
    ("Water Heater", "Appliance"),
    ("Microwave", "Kitchen"),
    ("Gas Stove", "Kitchen"),
    ("Water Purifier", "Kitchen"),
    ("Cookware Set", "Kitchen"),
    ("Television", "Electronics"),
    ("Wi-Fi Router", "Electronics"),
    ("Ceiling Fan", "Electronics"),
    ("Iron", "Electronics"),
    ("Towels", "Bathroom"),
    ("Bed Linen", "Bathroom"),
    ("Power Backup", "Utility"),
)


def execute():
    for name, category in AMENITIES:
        if not frappe.db.exists("Amenity", name):
            frappe.get_doc({
                "doctype": "Amenity",
                "amenity_name": name,
                "category": category,
                "is_active": 1,
            }).insert(ignore_permissions=True)
