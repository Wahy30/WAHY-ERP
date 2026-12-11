from odoo import _, api, fields, models

from .common import window_action


class AccountMove(models.Model):
    _inherit = "account.move"

    wahy_lesson_count = fields.Integer(compute="_compute_wahy_lesson_count", string="Lessons")

    def _wahy_lesson_domain(self):
        self.ensure_one()
        lines = self.invoice_line_ids.filtered("wahy_subscription_id")
        if not lines:
            return [("id", "=", 0)]
        domain = ["|"] * (len(lines) - 1)
        for line in lines:
            domain += ["&", ("subscription_id", "=", line.wahy_subscription_id.id),
                       ("billing_month", "=", line.wahy_billing_month)]
        return domain

    @api.depends("invoice_line_ids.wahy_subscription_id", "invoice_line_ids.wahy_billing_month")
    def _compute_wahy_lesson_count(self):
        Session = self.env["wahy.session"]
        readable = Session.has_access("read")
        for move in self:
            move.wahy_lesson_count = Session.search_count(move._wahy_lesson_domain()) if readable and move.id else 0

    def action_open_wahy_lessons(self):
        self.ensure_one()
        return window_action(self.env, _("Invoiced Month Lessons"), "wahy.session",
                             domain=self._wahy_lesson_domain(), context={"create": False})
