from odoo import _, api, fields, models
from odoo.exceptions import AccessError

from odoo.addons.wahy_inbox.team import STAFF

REGISTRATION = [
    ("preliminary", "مبدئي"),
    ("pending", "مستني تأكيد"),
    ("verified", "مؤكَّد"),
]


class Family(models.Model):
    _inherit = "wahy.family"

    # Separate from the sales stage: how sure we are about the family's own details.
    # Preliminary: only a WhatsApp number. Pending: details gathered by staff, waiting for the parent.
    # Verified: the parent filled and sent the form themselves. Families from before this module stay empty.
    registration_state = fields.Selection(REGISTRATION, string="حالة التسجيل", tracking=True, index=True,
                                          copy=False)
    signup_ids = fields.One2many("wahy.signup", "family_id", string="الاستمارات", readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.setdefault("registration_state", "preliminary")
        return super().create(vals_list)

    def action_wahy_signup_draft(self):
        """Staff: start a draft registration from the chat. The parent still confirms it; staff can't give consent."""
        self.ensure_one()
        if not (self.env.su or any(self.env.user.has_group(g) for g in STAFF)):
            raise AccessError(_("تسجيل العيلة من الشات للمبيعات والإدارة بس"))
        self.check_access("write")
        signup = self.env["wahy.signup"].sudo()._wahy_staff_draft(self)
        return {
            "type": "ir.actions.act_window", "name": _("تسجيل من الشات"), "res_model": "wahy.signup",
            "views": [(False, "form")], "res_id": signup.id,
        }
