from collections import defaultdict

from odoo import _, api, fields, models

from .common import EDUCATION_GROUPS, FINANCE_GROUPS, month_start, window_action

INVOICE_GROUPS = "account.group_account_readonly,account.group_account_invoice"
CONSUMED = ("held", "student_absent")
LIVE = ("scheduled", "held", "student_absent", "teacher_absent")


def lesson_stats(env, domain, key):
    """Return per-key counters of lessons, balance credits and make-ups."""
    stats = defaultdict(lambda: defaultdict(int))
    groups = env["wahy.session"].sudo()._read_group(
        domain + [("kind", "=", "lesson")], [key, "state", "credit_state", "is_makeup"], ["__count"],
    )
    for record, state, credit_state, is_makeup, count in groups:
        row = stats[record.id]
        row["total"] += count
        row[state] += count
        if credit_state == "credited":
            row["credited"] += count
        if is_makeup and state in CONSUMED:
            row["makeup"] += count
    return stats


class WahySubscription(models.Model):
    _inherit = "wahy.subscription"

    lesson_count = fields.Integer(compute="_compute_lesson_stats")
    held_count = fields.Integer(compute="_compute_lesson_stats", string="Held")
    student_absent_count = fields.Integer(compute="_compute_lesson_stats", string="Student Absences")
    cancelled_count = fields.Integer(compute="_compute_lesson_stats", string="Cancelled")
    credited_count = fields.Integer(compute="_compute_lesson_stats", string="Added to Balance")
    makeup_count = fields.Integer(compute="_compute_lesson_stats", string="Make-ups Used")
    credit_balance = fields.Integer(compute="_compute_lesson_stats", string="Lesson Balance",
                                    help="Lessons owed to the student: credited cancellations minus make-ups used.")
    month_used = fields.Integer(compute="_compute_lesson_stats", string="Used This Month")
    month_quota = fields.Integer(related="billing_package_id.lessons_per_month", string="Monthly Lessons")
    month_remaining = fields.Integer(compute="_compute_lesson_stats", string="Remaining This Month")
    next_lesson_at = fields.Datetime(compute="_compute_lesson_stats", string="Next Lesson")
    progress_count = fields.Integer(compute="_compute_progress_count")
    scheduled_action_ids = fields.One2many("wahy.scheduled.action", "subscription_id")
    scheduled_action_count = fields.Integer(compute="_compute_scheduled_action_count")
    adjustment_count = fields.Integer(compute="_compute_adjustment_count", groups=FINANCE_GROUPS)
    current_invoice_id = fields.Many2one("account.move", compute="_compute_current_invoice",
                                         string="This Month's Invoice", groups=INVOICE_GROUPS)
    current_payment_state = fields.Selection(selection="_payment_state_selection", compute="_compute_current_invoice",
                                             string="This Month's Payment", groups=INVOICE_GROUPS)
    color = fields.Integer(compute="_compute_color")

    @api.depends("state")
    def _compute_color(self):
        for subscription in self:
            subscription.color = {"active": 10, "paused": 3, "stopped": 1}.get(subscription.state, 0)

    def _compute_lesson_stats(self):
        stats = lesson_stats(self.env, [("subscription_id", "in", self.ids)], "subscription_id")
        today = fields.Date.context_today(self)
        this_month = defaultdict(int)
        for subscription, count in self.env["wahy.session"].sudo()._read_group(
            [("subscription_id", "in", self.ids), ("kind", "=", "lesson"), ("state", "in", CONSUMED),
             ("billing_month", "=", month_start(today)), ("is_makeup", "=", False)],
            ["subscription_id"], ["__count"],
        ):
            this_month[subscription.id] = count
        upcoming = {
            subscription.id: first for subscription, first in self.env["wahy.session"].sudo()._read_group(
                [("subscription_id", "in", self.ids), ("state", "=", "scheduled"),
                 ("starts_at", ">=", fields.Datetime.now())],
                ["subscription_id"], ["starts_at:min"],
            )
        }
        for subscription in self:
            row = stats.get(subscription.id, {})
            subscription.lesson_count = row.get("total", 0)
            subscription.held_count = row.get("held", 0)
            subscription.student_absent_count = row.get("student_absent", 0)
            subscription.cancelled_count = row.get("cancelled", 0) + row.get("teacher_absent", 0)
            subscription.credited_count = row.get("credited", 0)
            subscription.makeup_count = row.get("makeup", 0)
            subscription.credit_balance = row.get("credited", 0) - row.get("makeup", 0)
            subscription.month_used = this_month.get(subscription.id, 0)
            quota = subscription.billing_package_id.lessons_per_month
            subscription.month_remaining = max(0, quota - subscription.month_used) if quota else 0
            subscription.next_lesson_at = upcoming.get(subscription.id, False)

    def _compute_progress_count(self):
        counts = dict(self.env["wahy.progress"].sudo()._read_group(
            [("subscription_id", "in", self.ids), ("current", "=", True)], ["subscription_id"], ["__count"]))
        for subscription in self:
            subscription.progress_count = counts.get(subscription, 0)

    def _compute_scheduled_action_count(self):
        counts = dict(self.env["wahy.scheduled.action"].sudo()._read_group(
            [("subscription_id", "in", self.ids), ("state", "=", "pending")], ["subscription_id"], ["__count"]))
        for subscription in self:
            subscription.scheduled_action_count = counts.get(subscription, 0)

    def _compute_adjustment_count(self):
        counts = dict(self.env["wahy.teacher.adjustment"]._read_group(
            [("subscription_id", "in", self.ids), ("state", "!=", "cancelled")], ["subscription_id"], ["__count"]))
        for subscription in self:
            subscription.adjustment_count = counts.get(subscription, 0)

    def _compute_current_invoice(self):
        month = month_start(fields.Date.context_today(self))
        invoices = {}
        lines = self.env["account.move.line"]
        if lines.has_access("read"):
            for line in lines.search([
                ("wahy_subscription_id", "in", self.ids), ("wahy_billing_month", "=", month),
                ("move_id.move_type", "=", "out_invoice"), ("move_id.state", "!=", "cancel"),
            ]):
                invoices[line.wahy_subscription_id.id] = line.move_id
        for subscription in self:
            subscription.current_invoice_id = invoices.get(subscription.id, False)
            subscription.current_payment_state = subscription.current_invoice_id.payment_state or False

    @api.model
    def _payment_state_selection(self):
        return self.env["account.move"]._fields["payment_state"]._description_selection(self.env)

    def action_open_lessons(self):
        self.ensure_one()
        return window_action(self.env, _("Lessons"), "wahy.session", domain=[("subscription_id", "=", self.id)],
                             context={"default_subscription_id": self.id, "default_kind": "lesson",
                                      "default_state": "scheduled"},
                             views=("list", "calendar", "form"))

    def action_open_balance_lessons(self):
        self.ensure_one()
        return window_action(
            self.env, _("Balance Movements"), "wahy.session",
            domain=[("subscription_id", "=", self.id), "|", ("credit_state", "!=", "none"), ("is_makeup", "=", True)],
            context={"create": False})

    def action_open_progress(self):
        self.ensure_one()
        return window_action(self.env, _("Progress Reports"), "wahy.progress",
                             domain=[("subscription_id", "=", self.id)], context={"create": False})

    def action_open_scheduled_actions(self):
        self.ensure_one()
        return window_action(self.env, _("Scheduled Actions"), "wahy.scheduled.action",
                             domain=[("subscription_id", "=", self.id)],
                             context={"default_subscription_id": self.id})

    def action_open_adjustments(self):
        self.ensure_one()
        return window_action(self.env, _("Teacher Adjustments"), "wahy.teacher.adjustment",
                             domain=[("subscription_id", "=", self.id)],
                             context={"default_subscription_id": self.id, "default_teacher_id": self.teacher_id.id})

    def action_book_makeup(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Book Make-up Lesson"),
            "res_model": "wahy.session",
            "views": [(False, "form")],
            "target": "new",
            "context": {
                "default_kind": "lesson", "default_state": "scheduled", "default_is_makeup": True,
                "default_name": _("Make-up • %(name)s", name=self.name),
                "default_subscription_id": self.id, "default_child_id": self.child_id.id,
                "default_teacher_id": self.teacher_id.id, "default_duration_minutes": int(self.duration_minutes),
            },
        }

    def action_pause(self):
        self.ensure_one()
        return self._open_scheduled_action_form("pause_subscription")

    def action_stop(self):
        self.ensure_one()
        return self._open_scheduled_action_form("stop_subscription")

    def _open_scheduled_action_form(self, action_type):
        return {
            "type": "ir.actions.act_window",
            "name": _("Schedule an Action"),
            "res_model": "wahy.scheduled.action",
            "views": [(False, "form")],
            "target": "new",
            "context": {"default_subscription_id": self.id, "default_action_type": action_type},
        }
