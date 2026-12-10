from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class WahyTeacher(models.Model):
    _name = "wahy.teacher"
    _description = "Wahy Teacher"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "name, id"

    name = fields.Char(required=True, tracking=True)
    active = fields.Boolean(default=True, tracking=True)
    max_weekly_minutes = fields.Integer(
        string="Weekly Limit (Minutes)", default=0, required=True, tracking=True
    )

    @api.constrains("max_weekly_minutes")
    def _check_weekly_limit(self):
        for teacher in self:
            if teacher.max_weekly_minutes < 0:
                raise ValidationError(_("Weekly limit must not be negative."))
