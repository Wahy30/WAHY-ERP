from datetime import timedelta

import pytz

from odoo import _, api, fields, models

from .common import (
    FINANCE_GROUPS, PARAM_FAMILY_NOTICE_HOURS, PARAM_LATE_GRACE, PARAM_LATE_RATE,
    PARAM_TEACHER_ABSENCE_AMOUNT, get_param, window_action,
)

CREDIT_STATES = [
    ("none", "Not Applicable"),
    ("credited", "Added to Balance"),
    ("not_credited", "Not Added"),
    ("replaced", "Replaced by Another Lesson"),
]
INVOICE_GROUPS = "account.group_account_readonly,account.group_account_invoice"


class WahySession(models.Model):
    _inherit = "wahy.session"

    teacher_late_minutes = fields.Integer(string="Teacher Late (Minutes)", tracking=True)
    is_makeup = fields.Boolean(string="Make-up Lesson", tracking=True,
                               help="This lesson uses one lesson from the student's balance.")
    cancelled_at = fields.Datetime(readonly=True, copy=False)
    notice_hours = fields.Float(compute="_compute_notice_hours", string="Notice (Hours)")
    credit_decision = fields.Selection(
        [("auto", "Follow Academy Rule"), ("credit", "Add to Balance"), ("no_credit", "Do Not Add")],
        required=True, default="auto", tracking=True, string="Balance Decision",
    )
    credit_state = fields.Selection(CREDIT_STATES, compute="_compute_credit_state", store=True, index=True,
                                    string="Student Balance")
    adjustment_ids = fields.One2many("wahy.teacher.adjustment", "session_id", groups=FINANCE_GROUPS)
    billing_month = fields.Date(compute="_compute_billing_month", store=True, index=True)
    invoice_id = fields.Many2one("account.move", compute="_compute_invoice", string="Month Invoice",
                                 groups=INVOICE_GROUPS)
    invoice_payment_state = fields.Selection(selection="_payment_state_selection", compute="_compute_invoice",
                                             string="Payment", groups=INVOICE_GROUPS)

    @api.model
    def _payment_state_selection(self):
        return self.env["account.move"]._fields["payment_state"]._description_selection(self.env)

    _valid_late = models.Constraint("CHECK(teacher_late_minutes >= 0 AND teacher_late_minutes <= 600)",
                                    "Late minutes must be between 0 and 600.")

    @api.depends("starts_at", "subscription_id.timezone")
    def _compute_billing_month(self):
        for session in self:
            if session.starts_at and session.subscription_id:
                zone = pytz.timezone(session.subscription_id.timezone or "UTC")
                local = pytz.UTC.localize(session.starts_at).astimezone(zone).date()
                session.billing_month = local.replace(day=1)
            else:
                session.billing_month = False

    @api.depends("cancelled_at", "starts_at")
    def _compute_notice_hours(self):
        for session in self:
            session.notice_hours = (
                (session.starts_at - session.cancelled_at).total_seconds() / 3600
                if session.cancelled_at and session.starts_at else 0.0
            )

    @api.depends("kind", "state", "changed_by", "credit_decision", "cancelled_at", "starts_at")
    def _compute_credit_state(self):
        notice = get_param(self.env, PARAM_FAMILY_NOTICE_HOURS, 0.0)
        for session in self:
            if session.kind != "lesson":
                session.credit_state = "none"
            elif session.state == "rescheduled":
                session.credit_state = "replaced"
            elif session.state not in ("cancelled", "teacher_absent", "student_absent"):
                session.credit_state = "none"
            elif session.credit_decision == "credit":
                session.credit_state = "credited"
            elif session.credit_decision == "no_credit":
                session.credit_state = "not_credited"
            elif session.state == "teacher_absent" or session.changed_by in ("teacher", "academy"):
                session.credit_state = "credited"
            elif session.state == "cancelled" and session.changed_by == "family" and notice > 0 and (
                session.cancelled_at and session.starts_at
                and session.starts_at - session.cancelled_at >= timedelta(hours=notice)
            ):
                session.credit_state = "credited"
            else:
                session.credit_state = "not_credited"

    def _compute_invoice(self):
        lines = self.env["account.move.line"]
        by_key = {}
        if lines.has_access("read"):
            found = lines.search([
                ("wahy_subscription_id", "in", self.subscription_id.ids),
                ("wahy_billing_month", "in", list({month for month in self.mapped("billing_month") if month})),
                ("move_id.move_type", "=", "out_invoice"),
                ("move_id.state", "!=", "cancel"),
            ])
            by_key = {(line.wahy_subscription_id.id, line.wahy_billing_month): line.move_id for line in found}
        for session in self:
            session.invoice_id = by_key.get((session.subscription_id.id, session.billing_month), False)
            session.invoice_payment_state = session.invoice_id.payment_state or False

    def write(self, vals):
        if vals.get("state") in ("cancelled", "rescheduled") and "cancelled_at" not in vals:
            vals = dict(vals, cancelled_at=fields.Datetime.now())
        result = super().write(vals)
        if {"teacher_late_minutes", "state"}.intersection(vals):
            self.sudo()._wahy_sync_automatic_adjustments()
        return result

    @api.model_create_multi
    def create(self, vals_list):
        sessions = super().create(vals_list)
        sessions.filtered(lambda s: s.teacher_late_minutes or s.state == "teacher_absent").sudo()._wahy_sync_automatic_adjustments()
        return sessions

    def _wahy_sync_automatic_adjustments(self):
        Adjustment = self.env["wahy.teacher.adjustment"].sudo()
        rate = get_param(self.env, PARAM_LATE_RATE)
        grace = get_param(self.env, PARAM_LATE_GRACE)
        absence_amount = get_param(self.env, PARAM_TEACHER_ABSENCE_AMOUNT)
        for session in self:
            existing = Adjustment.search([("session_id", "=", session.id), ("automatic", "=", True),
                                          ("state", "!=", "cancelled")])
            late = existing.filtered(lambda adjustment: adjustment.category == "lateness")
            absence = existing.filtered(lambda adjustment: adjustment.category == "absence")
            billable_late = max(0, session.teacher_late_minutes - grace)
            if session.kind == "lesson" and session.state == "held" and billable_late and rate:
                values = {"minutes": session.teacher_late_minutes, "amount": round(billable_late * rate, 2)}
                if late.filtered(lambda adjustment: adjustment.state == "draft"):
                    late.filtered(lambda adjustment: adjustment.state == "draft").write(values)
                elif not late:
                    Adjustment.create(dict(values, **session._wahy_adjustment_base("lateness", _(
                        "Late start %(minutes)s min • %(lesson)s",
                        minutes=session.teacher_late_minutes, lesson=session.display_name))))
            else:
                late.filtered(lambda adjustment: adjustment.state == "draft").action_cancel()
            if session.kind == "lesson" and session.state == "teacher_absent" and absence_amount:
                if not absence:
                    Adjustment.create(dict(session._wahy_adjustment_base("absence", _(
                        "Teacher absence • %(lesson)s", lesson=session.display_name)), amount=absence_amount))
            else:
                absence.filtered(lambda adjustment: adjustment.state == "draft").action_cancel()

    def _wahy_adjustment_base(self, category, reason):
        self.ensure_one()
        local_date = fields.Date.context_today(self.with_context(tz=self.teacher_id.timezone or "UTC"), self.starts_at)
        return {
            "teacher_id": self.teacher_id.id, "date": local_date, "kind": "deduction", "category": category,
            "reason": reason, "automatic": True, "session_id": self.id,
            "subscription_id": self.subscription_id.id,
        }

    def action_open_month_invoice(self):
        self.ensure_one()
        return window_action(self.env, _("Invoice"), "account.move", self.invoice_id)

    def action_open_adjustments(self):
        self.ensure_one()
        return window_action(self.env, _("Teacher Adjustments"), "wahy.teacher.adjustment", self.adjustment_ids)
