"""Rename the contact tags: the family's contact is the guardian."""
import json

from odoo import SUPERUSER_ID, api

NAMES = {
    "partner_tag_family": ("Guardian", "ولي أمر"),
    "partner_tag_student": ("Student", "طالب"),
    "partner_tag_teacher": ("Teacher", "معلم"),
    "partner_tag_staff": ("Staff", "موظف"),
}


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    arabic = env["res.lang"].search([("code", "like", "ar%"), ("active", "=", True)]).mapped("code")
    for xmlid, (english, translated) in NAMES.items():
        tag = env.ref("wahy_management." + xmlid, raise_if_not_found=False)
        if not tag:
            continue
        names = {"en_US": english, **{code: translated for code in arabic}}
        cr.execute("UPDATE res_partner_category SET name = name || %s::jsonb WHERE id = %s",
                   [json.dumps(names), tag.id])
    env.invalidate_all()
