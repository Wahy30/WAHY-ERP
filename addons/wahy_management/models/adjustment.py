from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .common import month_start

CATEGORIES = [
    ("lateness", "Late Start"),
    ("missed_report", "Missed Monthly Report"),
    ("absence", "Teacher Absence"),
    ("bonus", "Bonus"),
    ("extra_lessons", "Extra Lessons"),
    ("penalty", "Other Deduction"),
    ("other", "Other Addition"),
]
DEDUCTION_CATEGORIES = {"lateness", "missed_report", "absence", "penalty"}


class WahyTeacherAdjustment(models.Model):
    _name = "wahy.teacher.adjustment"
    _description = "Wahy Teacher Deduction or Addition"
    _inherit = ["mail.thread"]
    _order = "date desc, id desc"
    _rec_name = "reason"

    teacher_id = fields.Many2one("wahy.teacher", required=True, ondelete="restrict", index=True, tracking=True)
    date = fields.Date(required=True, default=fields.Date.context_today, tracking=True)
    month = fields.Date(compute="_compute_month", store=True, index=True, string="Payroll Month")
    kind = fields.Selection([("deduction", "Deduction"), ("addition", "Addition")],
                            required=True, default="deduction", tracking=True)
    category = fields.Selection(CATEGORIES, required=True, default="penalty", tracking=True)
    reason = fields.Char(required=True, tracking=True)
    minutes = fields.Integer(help="Late minutes or extra minutes behind this adjustment.")
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    amount = fields.Monetary(required=True, currency_field="currency_id", tracking=True)
    signed_amount = fields.Monetary(compute="_compute_signed_amount", store=True, currency_field="currency_id",
                                    string="Net Effect")
    state = fields.Selection([("draft", "To Review"), ("confirmed", "Confirmed"), ("cancelled", "Cancelled")],
                             required=True, default="draft", tracking=True, index=True)
    automatic = fields.Boolean(readonly=True, copy=False, help="Created by Wahy rules, not by hand.")
    session_id = fields.Many2one("wahy.session", ondelete="set null", index=True, readonly=True)
    subscription_id = fields.Many2one("wahy.subscription", ondelete="set null", index=True)
    child_id = fields.Many2one(related="subscription_id.child_id", string="Student")
    report_month = fields.Date(readonly=True, copy=False, help="Reporting month of a missed progress report.")
    notes = fields.Text()

    _positive_amount = models.Constraint("CHECK(amount >= 0)", "Enter the amount as a positive number.")
    _unique_session_rule = models.UniqueIndex(
        "(session_id, category) WHERE session_id IS NOT NULL AND automatic IS TRUE AND state <> 'cancelled'",
        "This lesson already has an automatic adjustment of this type.",
    )
    _unique_missed_report = models.UniqueIndex(
        "(subscription_id, report_month) WHERE category = 'missed_report' AND state <> 'cancelled'",
        "A missed-report deduction already exists for this subscription and month.",
    )

    @api.depends("date")
    def _compute_month(self):
        for adjustment in self:
            adjustment.month = month_start(adjustment.date)

    @api.depends("amount", "kind")
    def _compute_signed_amount(self):
        for adjustment in self:
            adjustment.signed_amount = adjustment.amount if adjustment.kind == "addition" else -adjustment.amount

    @api.onchange("category")
    def _onchange_category(self):
        if self.category:
            self.kind = "deduction" if self.category in DEDUCTION_CATEGORIES else "addition"

    @api.constrains("kind", "category")
    def _check_kind(self):
        for adjustment in self:
            if (adjustment.category in DEDUCTION_CATEGORIES) != (adjustment.kind == "deduction"):
                raise ValidationError(_("The adjustment type does not match its category."))

    def write(self, vals):
        locked = {"teacher_id", "amount", "kind", "category", "date"}
        if locked.intersection(vals) and any(adjustment.state == "confirmed" for adjustment in self):
            raise UserError(_("Reset a confirmed adjustment to review before changing it."))
        return super().write(vals)

    def action_confirm(self):
        self.filtered(lambda adjustment: adjustment.state == "draft").write({"state": "confirmed"})
        return True

    def action_cancel(self):
        self.filtered(lambda adjustment: adjustment.state != "cancelled").write({"state": "cancelled"})
        return True

    def action_reset(self):
        self.filtered(lambda adjustment: adjustment.state != "draft").write({"state": "draft"})
        return True


class WahyTeacherAdjustmentRules(models.Model):
    _inherit = "wahy.teacher.adjustment"

    @api.model
    def _cron_missed_reports(self):
        """Create review-ready deductions for last month's reports still not written."""
        from .common import PARAM_MISSED_REPORT_AMOUNT, PARAM_REPORT_DEADLINE_DAY, get_param
        amount = get_param(self.env, PARAM_MISSED_REPORT_AMOUNT)
        deadline_day = int(get_param(self.env, PARAM_REPORT_DEADLINE_DAY, 5) or 5)
        if not amount:
            return
        today = fields.Date.context_today(self)
        if today.day < deadline_day:
            return
        last_month = fields.Date.start_of(fields.Date.subtract(today, months=1), "month")
        Session = self.env["wahy.session"].sudo()
        groups = Session._read_group(
            [("kind", "=", "lesson"), ("billing_month", "=", last_month), ("state", "in", ("held", "student_absent"))],
            ["subscription_id"], ["__count"],
        )
        subscriptions = self.env["wahy.subscription"].browse([subscription.id for subscription, _count in groups])
        written = self.env["wahy.progress"].sudo().search([
            ("subscription_id", "in", subscriptions.ids), ("month", "=", last_month), ("current", "=", True),
        ]).subscription_id
        existing = self.sudo().search([
            ("category", "=", "missed_report"), ("report_month", "=", last_month), ("state", "!=", "cancelled"),
            ("subscription_id", "in", subscriptions.ids),
        ]).subscription_id
        values = [{
            "teacher_id": subscription.teacher_id.id, "date": today, "kind": "deduction",
            "category": "missed_report", "amount": amount, "automatic": True,
            "subscription_id": subscription.id, "report_month": last_month,
            "reason": _("Monthly report not written • %(student)s • %(month)s",
                        student=subscription.child_id.name, month=last_month.strftime("%Y-%m")),
        } for subscription in (subscriptions - written - existing).sudo()]
        if values:
            self.sudo().create(values)
        return len(values)
