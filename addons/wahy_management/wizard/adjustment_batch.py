from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.adjustment import CATEGORIES, DEDUCTION_CATEGORIES


class WahyAdjustmentBatch(models.TransientModel):
    _name = "wahy.teacher.adjustment.batch"
    _description = "Apply an Adjustment to Several Teachers"

    teacher_ids = fields.Many2many("wahy.teacher", string="Teachers", required=True)
    category = fields.Selection(CATEGORIES, required=True, default="bonus")
    kind = fields.Selection([("deduction", "Deduction"), ("addition", "Addition")],
                            compute="_compute_kind", store=True)
    reason = fields.Char(required=True)
    amount = fields.Float(required=True)
    date = fields.Date(required=True, default=fields.Date.context_today)
    confirm_now = fields.Boolean(string="Confirm Immediately")

    @api.depends("category")
    def _compute_kind(self):
        for wizard in self:
            wizard.kind = "deduction" if wizard.category in DEDUCTION_CATEGORIES else "addition"

    def action_apply(self):
        self.ensure_one()
        if self.amount <= 0:
            raise UserError(_("Enter an amount greater than zero."))
        adjustments = self.env["wahy.teacher.adjustment"].create([{
            "teacher_id": teacher.id, "date": self.date, "kind": self.kind, "category": self.category,
            "reason": self.reason, "amount": self.amount,
        } for teacher in self.teacher_ids])
        if self.confirm_now:
            adjustments.action_confirm()
        return {
            "type": "ir.actions.act_window", "name": _("Teacher Adjustments"),
            "res_model": "wahy.teacher.adjustment", "views": [(False, "list"), (False, "form")],
            "domain": [("id", "in", adjustments.ids)],
        }
