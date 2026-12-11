from odoo import _, api, fields, models

from .common import FINANCE_GROUPS, window_action
from .subscription import lesson_stats

INVOICE_GROUPS = "account.group_account_readonly,account.group_account_invoice"


class WahyChild(models.Model):
    _inherit = "wahy.child"

    subscription_ids = fields.One2many("wahy.subscription", "child_id")
    subscription_count = fields.Integer(compute="_compute_links")
    lesson_count = fields.Integer(compute="_compute_links")
    credit_balance = fields.Integer(compute="_compute_links", string="Lesson Balance")
    progress_count = fields.Integer(compute="_compute_links")
    active_teacher_ids = fields.Many2many("wahy.teacher", compute="_compute_links", string="Teachers")

    def _compute_links(self):
        stats = lesson_stats(self.env, [("child_id", "in", self.ids)], "child_id")
        subscriptions = dict(self.env["wahy.subscription"].sudo()._read_group(
            [("child_id", "in", self.ids)], ["child_id"], ["__count"]))
        teachers = dict(self.env["wahy.subscription"].sudo()._read_group(
            [("child_id", "in", self.ids), ("state", "=", "active")], ["child_id"], ["teacher_id:recordset"]))
        progress = dict(self.env["wahy.progress"].sudo()._read_group(
            [("child_id", "in", self.ids), ("current", "=", True)], ["child_id"], ["__count"]))
        for child in self:
            row = stats.get(child.id, {})
            child.subscription_count = subscriptions.get(child, 0)
            child.lesson_count = row.get("total", 0)
            child.credit_balance = row.get("credited", 0) - row.get("makeup", 0)
            child.progress_count = progress.get(child, 0)
            child.active_teacher_ids = teachers.get(child, self.env["wahy.teacher"])

    def action_open_subscriptions(self):
        self.ensure_one()
        return window_action(self.env, _("Subscriptions"), "wahy.subscription",
                             domain=[("child_id", "=", self.id)], context={"default_child_id": self.id})

    def action_open_lessons(self):
        self.ensure_one()
        return window_action(self.env, _("Lessons"), "wahy.session",
                             domain=[("child_id", "=", self.id), ("kind", "=", "lesson")],
                             context={"create": False}, views=("list", "calendar", "form"))

    def action_open_progress(self):
        self.ensure_one()
        return window_action(self.env, _("Progress Reports"), "wahy.progress",
                             domain=[("child_id", "=", self.id)], context={"create": False})


class WahyFamily(models.Model):
    _inherit = "wahy.family"

    student_count = fields.Integer(compute="_compute_links")
    subscription_count = fields.Integer(compute="_compute_links")
    active_subscription_count = fields.Integer(compute="_compute_links", string="Active Subscriptions")
    lesson_count = fields.Integer(compute="_compute_links")
    credit_balance = fields.Integer(compute="_compute_links", string="Lesson Balance")
    conversation_count = fields.Integer(compute="_compute_links")
    followup_count = fields.Integer(compute="_compute_links")
    invoice_count = fields.Integer(compute="_compute_invoices", groups=INVOICE_GROUPS)
    amount_due = fields.Monetary(compute="_compute_invoices", currency_field="company_currency_id",
                                 groups=INVOICE_GROUPS, string="Amount Due")
    company_currency_id = fields.Many2one("res.currency", compute="_compute_company_currency")

    def _compute_company_currency(self):
        for family in self:
            family.company_currency_id = self.env.company.currency_id

    def _compute_links(self):
        stats = lesson_stats(self.env, [("family_id", "in", self.ids)], "family_id")
        students = dict(self.env["wahy.child"].sudo()._read_group(
            [("family_id", "in", self.ids)], ["family_id"], ["__count"]))
        subscriptions = {}
        active = {}
        for family, state, count in self.env["wahy.subscription"].sudo()._read_group(
                [("family_id", "in", self.ids)], ["family_id", "state"], ["__count"]):
            subscriptions[family] = subscriptions.get(family, 0) + count
            if state == "active":
                active[family] = count
        conversations = dict(self.env["wahy.conversation"].sudo()._read_group(
            [("family_id", "in", self.ids)], ["family_id"], ["__count"]))
        followups = dict(self.env["wahy.followup"].sudo()._read_group(
            [("family_id", "in", self.ids), ("state", "=", "open")], ["family_id"], ["__count"]))
        for family in self:
            row = stats.get(family.id, {})
            family.student_count = students.get(family, 0)
            family.subscription_count = subscriptions.get(family, 0)
            family.active_subscription_count = active.get(family, 0)
            family.lesson_count = row.get("total", 0)
            family.credit_balance = row.get("credited", 0) - row.get("makeup", 0)
            family.conversation_count = conversations.get(family, 0)
            family.followup_count = followups.get(family, 0)

    def _invoice_domain(self):
        return [("partner_id", "in", self.partner_id.ids), ("move_type", "in", ("out_invoice", "out_refund")),
                ("state", "!=", "cancel")]

    def _compute_invoices(self):
        Move = self.env["account.move"]
        if not Move.has_access("read"):
            self.invoice_count = 0
            self.amount_due = 0
            return
        data = {partner: (count, due) for partner, count, due in Move._read_group(
            self._invoice_domain(), ["partner_id"], ["__count", "amount_residual_signed:sum"])}
        for family in self:
            count, due = data.get(family.partner_id, (0, 0.0))
            family.invoice_count = count
            family.amount_due = due

    def action_open_students(self):
        self.ensure_one()
        return window_action(self.env, _("Students"), "wahy.child", domain=[("family_id", "=", self.id)],
                             context={"default_family_id": self.id})

    def action_open_subscriptions(self):
        self.ensure_one()
        return window_action(self.env, _("Subscriptions"), "wahy.subscription",
                             domain=[("family_id", "=", self.id)], views=("list", "kanban", "form"))

    def action_open_lessons(self):
        self.ensure_one()
        return window_action(self.env, _("Lessons"), "wahy.session",
                             domain=[("family_id", "=", self.id), ("kind", "=", "lesson")],
                             context={"create": False}, views=("list", "calendar", "form"))

    def action_open_invoices(self):
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id("account.action_move_out_invoice_type")
        action["domain"] = self._invoice_domain()
        action["context"] = {"default_move_type": "out_invoice", "default_partner_id": self.partner_id.id}
        return action

    def action_open_conversations(self):
        self.ensure_one()
        return window_action(self.env, _("Conversations"), "wahy.conversation",
                             domain=[("family_id", "=", self.id)], context={"default_family_id": self.id})

    def action_open_followups(self):
        self.ensure_one()
        return window_action(self.env, _("Follow-up Tasks"), "wahy.followup",
                             domain=[("family_id", "=", self.id)],
                             context={"default_family_id": self.id, "default_scope": "family"})


class WahyTeacher(models.Model):
    _name = "wahy.teacher"
    _inherit = ["wahy.teacher", "image.mixin"]

    phone = fields.Char(tracking=True)
    email = fields.Char(tracking=True)
    hire_date = fields.Date(string="Joined On")
    bio = fields.Text(string="About the Teacher")
    company_id = fields.Many2one("res.company", default=lambda self: self.env.company, groups=FINANCE_GROUPS)
    currency_id = fields.Many2one(related="company_id.currency_id", groups=FINANCE_GROUPS)
    hourly_rate = fields.Monetary(currency_field="currency_id", tracking=True, groups=FINANCE_GROUPS,
                                  help="Pay per teaching hour, used by the monthly payroll statement.")
    pay_basis = fields.Selection(
        [("hourly", "Per Teaching Hour"), ("monthly", "Fixed Monthly Wage")], default="hourly", required=True,
        tracking=True, groups=FINANCE_GROUPS,
        help="Fixed monthly pay uses the wage on the linked employee's Payroll tab.")
    employee_id = fields.Many2one("hr.employee", string="Employee", ondelete="set null", copy=False, tracking=True,
                                  groups="hr.group_hr_user")
    employee_wage = fields.Monetary(related="employee_id.wage", string="Monthly Wage", groups="hr.group_hr_user")

    _unique_employee = models.Constraint("UNIQUE(employee_id)", "This employee is already linked to a teacher.")

    def action_open_employee(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "hr.employee", "res_id": self.employee_id.id,
                "views": [(False, "form")], "name": self.employee_id.name}
    subscription_ids = fields.One2many("wahy.subscription", "teacher_id")
    active_subscription_count = fields.Integer(compute="_compute_links", string="Active Students")
    lesson_count = fields.Integer(compute="_compute_links")
    upcoming_lesson_count = fields.Integer(compute="_compute_links", string="Upcoming Lessons")
    progress_count = fields.Integer(compute="_compute_links")
    draft_report_count = fields.Integer(compute="_compute_links", string="Reports to Finish")
    adjustment_count = fields.Integer(compute="_compute_adjustments", groups=FINANCE_GROUPS)
    month_net_adjustment = fields.Monetary(compute="_compute_adjustments", currency_field="currency_id",
                                           groups=FINANCE_GROUPS, string="This Month's Adjustments")

    def _compute_links(self):
        Session = self.env["wahy.session"].sudo()
        now = fields.Datetime.now()
        subscriptions = dict(self.env["wahy.subscription"].sudo()._read_group(
            [("teacher_id", "in", self.ids), ("state", "=", "active")], ["teacher_id"], ["__count"]))
        lessons = dict(Session._read_group([("teacher_id", "in", self.ids)], ["teacher_id"], ["__count"]))
        upcoming = dict(Session._read_group(
            [("teacher_id", "in", self.ids), ("state", "in", ("scheduled", "booked")), ("starts_at", ">=", now)],
            ["teacher_id"], ["__count"]))
        reports = {}
        drafts = {}
        for teacher, state, count in self.env["wahy.progress"].sudo()._read_group(
                [("teacher_id", "in", self.ids), ("current", "=", True)], ["teacher_id", "state"], ["__count"]):
            reports[teacher] = reports.get(teacher, 0) + count
            if state == "draft":
                drafts[teacher] = count
        for teacher in self:
            teacher.active_subscription_count = subscriptions.get(teacher, 0)
            teacher.lesson_count = lessons.get(teacher, 0)
            teacher.upcoming_lesson_count = upcoming.get(teacher, 0)
            teacher.progress_count = reports.get(teacher, 0)
            teacher.draft_report_count = drafts.get(teacher, 0)

    def _compute_adjustments(self):
        month = fields.Date.start_of(fields.Date.context_today(self), "month")
        counts = {}
        totals = {}
        for teacher, month_value, count, total in self.env["wahy.teacher.adjustment"]._read_group(
                [("teacher_id", "in", self.ids), ("state", "!=", "cancelled")],
                ["teacher_id", "month:month"], ["__count", "signed_amount:sum"]):
            counts[teacher] = counts.get(teacher, 0) + count
            if month_value and fields.Date.to_date(month_value) == month:
                totals[teacher] = total
        for teacher in self:
            teacher.adjustment_count = counts.get(teacher, 0)
            teacher.month_net_adjustment = totals.get(teacher, 0.0)

    def action_open_subscriptions(self):
        self.ensure_one()
        return window_action(self.env, _("Students"), "wahy.subscription",
                             domain=[("teacher_id", "=", self.id)], views=("list", "kanban", "form"),
                             context={"search_default_filter_active": 1})

    def action_open_lessons(self):
        self.ensure_one()
        return window_action(self.env, _("Lessons"), "wahy.session", domain=[("teacher_id", "=", self.id)],
                             context={"create": False}, views=("calendar", "list", "form"))

    def action_open_progress(self):
        self.ensure_one()
        return window_action(self.env, _("Progress Reports"), "wahy.progress",
                             domain=[("teacher_id", "=", self.id)], context={"create": False})

    def action_open_adjustments(self):
        self.ensure_one()
        return window_action(self.env, _("Teacher Adjustments"), "wahy.teacher.adjustment",
                             domain=[("teacher_id", "=", self.id)], context={"default_teacher_id": self.id})

    def action_open_kpi(self):
        self.ensure_one()
        return window_action(self.env, _("Teacher KPIs"), "wahy.teacher.kpi",
                             domain=[("teacher_id", "=", self.id)], views=("list", "graph", "pivot"),
                             context={"create": False})

    def action_open_payroll(self):
        self.ensure_one()
        return window_action(self.env, _("Payroll Statement"), "wahy.teacher.payroll",
                             domain=[("teacher_id", "=", self.id)], views=("list", "pivot"),
                             context={"create": False})
