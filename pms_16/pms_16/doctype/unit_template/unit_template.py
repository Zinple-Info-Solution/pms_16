# Copyright (c) 2026, admin and contributors
# For license information, please see license.txt

from frappe.model.document import Document

from pms_16.pms_16.doctype.unit_amenity.unit_amenity import validate_amenity_rows


class UnitTemplate(Document):

    def validate(self):
        validate_amenity_rows(self)
