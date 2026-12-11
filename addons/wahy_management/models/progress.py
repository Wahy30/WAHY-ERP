from odoo import _, fields, models

from .common import window_action


class WahyProgress(models.Model):
    _inherit = "wahy.progress"

    month_lesson_count = fields.Integer(compute="_compute_month_lessons", string="Lessons This Month")
    month_held_count = fields.Integer(compute="_compute_month_lessons", string="Attended")

    def _compute_month_lessons(self):
        data = {}
        for subscription, month, state, count in self.env["wahy.session"].sudo()._read_group(
                [("subscription_id", "in", self.subscription_id.ids), ("kind", "=", "lesson"),
                 ("billing_month", "in", list(set(self.mapped("month"))))],
                ["subscription_id", "billing_month:day", "state"], ["__count"]):
            key = (subscription.id, fields.Date.to_date(month))
            total, held = data.get(key, (0, 0))
            data[key] = (total + count, held + (count if state == "held" else 0))
        for report in self:
            report.month_lesson_count, report.month_held_count = data.get(
                (report.subscription_id.id, report.month), (0, 0))

    def action_open_month_lessons(self):
        self.ensure_one()
        return window_action(self.env, _("Lessons"), "wahy.session",
                             domain=[("subscription_id", "=", self.subscription_id.id),
                                     ("billing_month", "=", self.month)],
                             context={"create": False})
