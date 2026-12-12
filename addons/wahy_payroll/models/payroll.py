from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.wahy_management.models.adjustment import CATEGORIES
from odoo.addons.wahy_management.models.common import month_start, window_action

INPUT_CODES = {category: "WAHY_" + category.upper() for category, _label in CATEGORIES}
BASE_CODE = "WAHY_BASE"


class HrPayslip(models.Model):
    _inherit = "hr.payslip"

    wahy_teacher_id = fields.Many2one("wahy.teacher", string="Teacher", index="btree_not_null", readonly=True,
                                      copy=False)
    wahy_month = fields.Date(string="Statement Month", index=True, readonly=True, copy=False)
    wahy_adjustment_ids = fields.One2many("wahy.teacher.adjustment", "payslip_id", string="Deductions and Additions")
    wahy_session_count = fields.Integer(compute="_compute_wahy_counts", string="Paid Lessons")
    wahy_adjustment_count = fields.Integer(compute="_compute_wahy_counts", string="Adjustments")

    _wahy_one_per_month = models.UniqueIndex(
        "(wahy_teacher_id, wahy_month) WHERE wahy_teacher_id IS NOT NULL AND state <> 'cancel'",
        "This teacher already has a payslip for this month.")

    def _wahy_month_sessions(self):
        self.ensure_one()
        return self.env["wahy.session"].sudo().search([
            ("teacher_id", "=", self.wahy_teacher_id.id), ("billing_month", "=", self.wahy_month),
            ("kind", "=", "lesson"), ("state", "in", ("held", "student_absent")),
        ])

    def _wahy_month_adjustments(self, states=("confirmed",)):
        self.ensure_one()
        return self.env["wahy.teacher.adjustment"].sudo().search([
            ("teacher_id", "=", self.wahy_teacher_id.id), ("month", "=", self.wahy_month), ("state", "in", states),
        ])

    def _compute_wahy_counts(self):
        for slip in self:
            if slip.wahy_teacher_id and slip.wahy_month:
                slip.wahy_session_count = len(slip._wahy_month_sessions())
                slip.wahy_adjustment_count = len(slip._wahy_month_adjustments(("draft", "confirmed")))
            else:
                slip.wahy_session_count = slip.wahy_adjustment_count = 0

    def _wahy_statement(self):
        self.ensure_one()
        return self.env["wahy.teacher.payroll"].sudo().search([
            ("teacher_id", "=", self.wahy_teacher_id.id), ("month", "=", self.wahy_month)], limit=1)

    def action_wahy_refresh(self):
        """Fill the payslip inputs from the teacher's monthly statement, then compute it."""
        for slip in self.filtered("wahy_teacher_id"):
            if slip.state != "draft":
                raise UserError(_("Only a draft payslip can be refreshed from the statement."))
            statement = slip._wahy_statement()
            amounts = {BASE_CODE: statement.gross_amount if statement else 0.0}
            amounts.update({code: 0.0 for code in INPUT_CODES.values()})
            for adjustment in slip._wahy_month_adjustments():
                amounts[INPUT_CODES[adjustment.category]] += adjustment.amount
            names = {BASE_CODE: _("Base Pay (lessons or fixed wage)")}
            names.update({INPUT_CODES[key]: label for key, label in self.env["wahy.teacher.adjustment"]
                          ._fields["category"]._description_selection(self.env)})
            commands = [(5, 0, 0)] + [(0, 0, {
                "name": names[code], "code": code, "amount": amount, "contract_id": slip.contract_id.id,
                "date_from": slip.date_from, "date_to": slip.date_to,
            }) for code, amount in amounts.items() if amount]
            slip.write({"input_line_ids": commands})
            slip.action_compute_sheet()
        return True

    def _wahy_check_accounts(self):
        structure = self.env.ref("wahy_payroll.structure_wahy", raise_if_not_found=False)
        rules = structure.rule_ids if structure else self.env["hr.salary.rule"]
        net = rules.filtered(lambda r: r.code == "NET")
        lines = rules.filtered(lambda r: r.code not in ("NET", "GROSS"))
        if not net.account_credit_id or lines.filtered(lambda r: not r.account_debit_id):
            raise UserError(_(
                "Choose the accounts of the Wahy salary rules first: a debit account on each pay, addition "
                "and deduction rule, and a credit account on Net Pay. Payroll > Configuration > Salary Rules."))

    def action_payslip_done(self):
        if self.filtered("wahy_teacher_id"):
            self._wahy_check_accounts()
        for slip in self.filtered("wahy_teacher_id"):
            waiting = slip._wahy_month_adjustments(("draft",))
            if waiting:
                raise UserError(_(
                    "%(teacher)s has %(count)s deductions or additions still to review for this month. "
                    "Confirm or cancel them first, then refresh the payslip.",
                    teacher=slip.wahy_teacher_id.name, count=len(waiting)))
            slip.action_wahy_refresh()
        result = super().action_payslip_done()
        for slip in self.filtered("wahy_teacher_id"):
            slip._wahy_month_adjustments().write({"payslip_id": slip.id})
        return result

    def action_payslip_cancel(self):
        result = super().action_payslip_cancel()
        self.sudo().wahy_adjustment_ids.write({"payslip_id": False})
        return result

    def action_wahy_open_statement(self):
        self.ensure_one()
        return window_action(self.env, _("Monthly Statement"), "wahy.teacher.payroll", self._wahy_statement())

    def action_wahy_open_sessions(self):
        self.ensure_one()
        return window_action(self.env, _("Paid Lessons"), "wahy.session", domain=[
            ("id", "in", self._wahy_month_sessions().ids)])

    def action_wahy_open_adjustments(self):
        self.ensure_one()
        return window_action(self.env, _("Deductions and Additions"), "wahy.teacher.adjustment", domain=[
            ("id", "in", self._wahy_month_adjustments(("draft", "confirmed")).ids)])


class WahyTeacherAdjustment(models.Model):
    _inherit = "wahy.teacher.adjustment"

    payslip_id = fields.Many2one("hr.payslip", string="Payslip", readonly=True, copy=False, index="btree_not_null",
                                 ondelete="set null")

    def write(self, vals):
        locked = {"teacher_id", "amount", "kind", "category", "date", "state"}
        if locked.intersection(vals) and any(a.payslip_id.state in ("done", "paid") for a in self):
            raise UserError(_("This entry is on a confirmed payslip. Cancel the payslip first to change it."))
        return super().write(vals)


class WahyTeacherPayroll(models.Model):
    _inherit = "wahy.teacher.payroll"

    payslip_id = fields.Many2one("hr.payslip", compute="_compute_payslip", string="Payslip")
    payslip_state = fields.Selection(
        [("draft", "Draft"), ("done", "Validated"), ("paid", "Paid"), ("cancel", "Canceled")],
        compute="_compute_payslip", string="Payslip Status")

    def _compute_payslip(self):
        slips = self.env["hr.payslip"].sudo().search([
            ("wahy_teacher_id", "in", self.teacher_id.ids), ("wahy_month", "in", list(set(self.mapped("month")))),
            ("state", "!=", "cancel")]) if self else self.env["hr.payslip"]
        by_key = {(s.wahy_teacher_id.id, s.wahy_month): s for s in slips}
        for row in self:
            slip = by_key.get((row.teacher_id.id, row.month), self.env["hr.payslip"])
            row.payslip_id = slip
            row.payslip_state = slip.state or False

    def action_create_payslips(self):
        structure = self.env.ref("wahy_payroll.structure_wahy")
        Payslip = self.env["hr.payslip"]
        created = Payslip
        for row in self:
            if row.payslip_id:
                created |= row.payslip_id
                continue
            employee = row.teacher_id.employee_id
            if not employee:
                raise UserError(_("%s has no employee record. Use Link Now in the academy settings.",
                                  row.teacher_id.name))
            version = employee.current_version_id
            if not version:
                raise UserError(_("%s has no employee contract.", employee.name))
            slip = Payslip.create({
                "name": _("Salary of %(teacher)s for %(month)s", teacher=row.teacher_id.name,
                          month=row.month.strftime("%m/%Y")),
                "employee_id": employee.id, "contract_id": version.id, "struct_id": structure.id,
                "date_from": row.month, "date_to": row.month + relativedelta(months=1, days=-1),
                "wahy_teacher_id": row.teacher_id.id, "wahy_month": row.month,
                "company_id": employee.company_id.id or self.env.company.id,
            })
            slip.action_wahy_refresh()
            created |= slip
        self.invalidate_recordset(["payslip_id", "payslip_state"])
        return window_action(self.env, _("Payslips"), "hr.payslip", created)

    def action_open_payslip(self):
        self.ensure_one()
        if not self.payslip_id:
            return self.action_create_payslips()
        return window_action(self.env, _("Payslip"), "hr.payslip", self.payslip_id)


class WahyTeacher(models.Model):
    _inherit = "wahy.teacher"

    payslip_count = fields.Integer(compute="_compute_payslip_count", string="Payslips")

    def _compute_payslip_count(self):
        counts = dict(self.env["hr.payslip"].sudo()._read_group(
            [("wahy_teacher_id", "in", self.ids)], ["wahy_teacher_id"], ["__count"])) if self.ids else {}
        for teacher in self:
            teacher.payslip_count = counts.get(teacher, 0)

    def action_open_payslips(self):
        self.ensure_one()
        return window_action(self.env, _("Payslips"), "hr.payslip",
                             domain=[("wahy_teacher_id", "=", self.id)])
