from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .common import PLATFORMS, safe_div


class WahyAdBudget(models.Model):
    _name = "wahy.mi.budget"
    _description = "Advertising Budget"
    _inherit = ["mail.thread"]
    _order = "date_from desc, id desc"

    name = fields.Char(required=True, tracking=True)
    period = fields.Selection([("daily", "Daily"), ("weekly", "Weekly"), ("monthly", "Monthly")], required=True,
                              default="monthly", tracking=True)
    date_from = fields.Date(required=True, default=lambda self: fields.Date.start_of(fields.Date.context_today(self), "month"),
                            tracking=True)
    date_to = fields.Date(required=True, default=lambda self: fields.Date.end_of(fields.Date.context_today(self), "month"),
                          tracking=True)
    platform = fields.Selection(PLATFORMS, tracking=True)
    account_id = fields.Many2one("wahy.mi.ad.account", tracking=True)
    campaign_id = fields.Many2one("wahy.mi.campaign", tracking=True)
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company, required=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    amount = fields.Monetary(string="Budget per Period", required=True, tracking=True,
                             help="Planned spend for each day, week or month (company currency). "
                                  "Wahy never changes budgets on the ad platforms.")
    planned_total = fields.Monetary(compute="_compute_actual", string="Planned to Date")
    actual = fields.Monetary(compute="_compute_actual", string="Spent to Date")
    variance = fields.Monetary(compute="_compute_actual")
    usage = fields.Float(compute="_compute_actual", string="Used %")
    over_period_count = fields.Integer(compute="_compute_actual", string="Periods Over Budget")
    active = fields.Boolean(default=True)

    @api.constrains("date_from", "date_to", "amount")
    def _check_values(self):
        for budget in self:
            if budget.date_from > budget.date_to:
                raise ValidationError(self.env._("The budget must start before it ends."))
            if budget.amount < 0:
                raise ValidationError(self.env._("The budget cannot be negative."))

    def _spend_domain(self, date_from, date_to):
        domain = [("date", ">=", date_from), ("date", "<=", date_to), ("is_stale", "=", False)]
        if self.campaign_id:
            domain.append(("campaign_id", "=", self.campaign_id.id))
        elif self.account_id:
            domain.append(("account_id", "=", self.account_id.id))
        elif self.platform:
            domain.append(("platform", "=", self.platform))
        return domain

    def _periods(self, until):
        start = self.date_from
        end_limit = min(self.date_to, until)
        while start <= end_limit:
            if self.period == "daily":
                end = start
            elif self.period == "weekly":
                end = start + timedelta(days=6)
            else:
                end = fields.Date.end_of(start, "month")
            yield start, min(end, self.date_to)
            start = end + timedelta(days=1)

    def _compute_actual(self):
        today = fields.Date.context_today(self)
        Spend = self.env["wahy.mi.spend"].sudo()
        for budget in self:
            periods = list(budget._periods(today)) if budget.date_from else []
            actual, over = 0.0, 0
            for start, end in periods:
                groups = Spend._read_group(budget._spend_domain(start, end), [], ["spend_company:sum"])
                spent = groups[0][0] or 0.0 if groups else 0.0
                actual += spent
                over += spent > budget.amount
            budget.planned_total = budget.amount * len(periods)
            budget.actual = actual
            budget.variance = budget.planned_total - actual
            budget.usage = (safe_div(actual, budget.planned_total) or 0.0) * 100
            budget.over_period_count = over

    def action_view_spend(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.name, "res_model": "wahy.mi.spend",
                "view_mode": "list,pivot,graph", "domain": self._spend_domain(self.date_from, self.date_to)}
