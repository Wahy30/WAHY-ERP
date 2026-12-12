from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestWahyPayroll(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        params = cls.env["ir.config_parameter"].sudo()
        params.set_float("wahy_management.late_rate_per_minute", 1)
        params.set_float("wahy_management.late_grace_minutes", 0)
        family = cls.env["wahy.family"].create({"name": "Pay family"})
        child = cls.env["wahy.child"].create({"name": "Pay student", "family_id": family.id})
        cls.teacher = cls.env["wahy.teacher"].create({"name": "Pay Teacher", "hourly_rate": 100})
        sub = cls.env["wahy.subscription"].create({
            "name": "Pay plan", "child_id": child.id, "teacher_id": cls.teacher.id,
            "start_date": "2026-01-01", "timezone": "UTC"})
        cls.lessons = cls.env["wahy.session"].create([{
            "name": f"Lesson {day}", "kind": "lesson", "subscription_id": sub.id, "child_id": child.id,
            "teacher_id": cls.teacher.id, "duration_minutes": 60, "starts_at": f"2026-03-{day:02d} 09:00:00",
        } for day in (2, 3, 4)])
        cls.lessons.write({"state": "held"})
        cls.lessons[0].teacher_late_minutes = 10  # draft lateness deduction of 10
        cls.month = cls.lessons[0].billing_month

    def _row(self):
        self.env["wahy.teacher.payroll"].invalidate_model()
        return self.env["wahy.teacher.payroll"].search([("teacher_id", "=", self.teacher.id),
                                                       ("month", "=", self.month)])

    def test_statement_feeds_payslip_and_locks_adjustments(self):
        self.assertTrue(self.teacher.employee_id, "teacher must have an employee")
        row = self._row()
        self.assertEqual(row.gross_amount, 300)
        row.action_create_payslips()
        slip = row.payslip_id
        self.assertEqual((slip.wahy_teacher_id, slip.wahy_month), (self.teacher, self.month))
        self.assertEqual(slip.get_salary_line_total("NET"), 300, "draft deduction is not counted yet")
        with self.assertRaises(UserError):
            slip.action_payslip_done()
        late = self.lessons[0].adjustment_ids
        late.action_confirm()
        bonus = self.env["wahy.teacher.adjustment"].create({
            "teacher_id": self.teacher.id, "date": "2026-03-10", "kind": "addition", "category": "bonus",
            "amount": 50, "reason": "Good month"})
        bonus.action_confirm()
        slip.action_wahy_refresh()
        self.assertEqual(slip.get_salary_line_total("NET"), 340)
        self.assertEqual(slip.get_salary_line_total("WAHY_LATENESS"), -10)
        self.assertEqual(slip.wahy_session_count, 3)
        self.assertEqual(self.teacher.payslip_count, 1)
        with self.assertRaises(UserError):  # accounts not chosen yet
            slip.action_payslip_done()
        Account = self.env["account.account"]
        expense = Account.create({"name": "Teacher salaries", "code": "690001", "account_type": "expense"})
        payable = Account.create({"name": "Salaries payable", "code": "290001", "account_type": "liability_current", "reconcile": True})
        ref = self.env.ref
        for code in ("basic", "wahy_bonus", "wahy_extra_lessons", "wahy_other"):
            ref("wahy_payroll.rule_" + code).account_debit_id = expense
        for code in ("wahy_lateness", "wahy_absence", "wahy_missed_report", "wahy_penalty"):
            ref("wahy_payroll.rule_" + code).account_debit_id = expense
        ref("wahy_payroll.rule_net").account_credit_id = payable
        slip.action_payslip_done()
        self.assertEqual(slip.state, "done")
        self.assertTrue(slip.move_id)
        payable_lines = slip.move_id.line_ids.filtered(lambda line: line.account_id == payable)
        self.assertEqual(sum(payable_lines.mapped("credit")), 340)
        self.assertEqual((late | bonus).payslip_id, slip)
        with self.assertRaises(UserError):
            bonus.amount = 70
