from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestWahyManagement(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        params = cls.env["ir.config_parameter"].sudo()
        params.set_float("wahy_management.late_rate_per_minute", 0.5)
        params.set_float("wahy_management.late_grace_minutes", 5)
        params.set_float("wahy_management.teacher_absence_amount", 10)
        params.set_float("wahy_management.missed_report_amount", 7)
        params.set_float("wahy_management.report_deadline_day", 5)
        params.set_float("wahy_management.family_notice_hours", 0)
        cls.family = cls.env["wahy.family"].create({"name": "Synthetic management family"})
        cls.child = cls.env["wahy.child"].create({"name": "Synthetic student", "family_id": cls.family.id})
        cls.teacher = cls.env["wahy.teacher"].create({"name": "Synthetic teacher", "hourly_rate": 6})
        cls.subscription = cls.env["wahy.subscription"].create({
            "name": "Synthetic plan", "child_id": cls.child.id, "teacher_id": cls.teacher.id,
            "start_date": "2026-01-01", "timezone": "UTC",
        })
        cls.base = {
            "name": "Lesson", "kind": "lesson", "subscription_id": cls.subscription.id,
            "child_id": cls.child.id, "teacher_id": cls.teacher.id, "duration_minutes": 30,
        }

    def _lesson(self, starts_at, **values):
        return self.env["wahy.session"].create({**self.base, "starts_at": starts_at, **values})

    def test_cancellations_build_the_student_balance(self):
        by_teacher = self._lesson("2026-01-05 09:00:00")
        by_teacher.write({"state": "cancelled", "changed_by": "teacher"})
        by_family = self._lesson("2026-01-06 09:00:00")
        by_family.write({"state": "cancelled", "changed_by": "family"})
        absent = self._lesson("2026-01-07 09:00:00", state="teacher_absent")
        self.assertEqual(by_teacher.credit_state, "credited")
        self.assertEqual(by_family.credit_state, "not_credited")
        self.assertEqual(absent.credit_state, "credited")
        self.assertEqual(self.subscription.credit_balance, 2)
        by_family.credit_decision = "credit"
        self.assertEqual(by_family.credit_state, "credited")
        self.subscription.invalidate_recordset()
        self.assertEqual(self.subscription.credit_balance, 3)
        self._lesson("2026-01-08 09:00:00", state="held", is_makeup=True)
        self.subscription.invalidate_recordset()
        self.assertEqual(self.subscription.credit_balance, 2)
        self.assertEqual(self.child.credit_balance, 2)
        self.assertEqual(self.family.credit_balance, 2)

    def test_family_notice_rule(self):
        self.env["ir.config_parameter"].sudo().set_float("wahy_management.family_notice_hours", 24)
        early = self._lesson("2026-02-10 09:00:00")
        early.write({"state": "cancelled", "changed_by": "family", "cancelled_at": "2026-02-08 09:00:00"})
        late = self._lesson("2026-02-11 09:00:00")
        late.write({"state": "cancelled", "changed_by": "family", "cancelled_at": "2026-02-11 08:00:00"})
        (early | late).invalidate_recordset(["credit_state"])
        early._compute_credit_state()
        late._compute_credit_state()
        self.assertEqual(early.credit_state, "credited")
        self.assertEqual(late.credit_state, "not_credited")

    def test_lateness_and_absence_create_reviewable_deductions(self):
        lesson = self._lesson("2026-01-12 09:00:00", state="held")
        lesson.teacher_late_minutes = 12
        adjustment = lesson.adjustment_ids
        self.assertEqual(len(adjustment), 1)
        self.assertEqual(adjustment.category, "lateness")
        self.assertEqual(adjustment.amount, 3.5)  # (12 - 5 grace) * 0.5
        self.assertEqual(adjustment.state, "draft")
        lesson.teacher_late_minutes = 20
        self.assertEqual(adjustment.amount, 7.5)
        lesson.teacher_late_minutes = 3
        self.assertEqual(adjustment.state, "cancelled")
        absent = self._lesson("2026-01-13 09:00:00")
        absent.state = "teacher_absent"
        self.assertEqual(absent.adjustment_ids.amount, 10)
        self.assertEqual(absent.adjustment_ids.signed_amount, -10)

    def test_missed_report_deduction_is_created_once(self):
        self._lesson("2026-03-03 09:00:00", state="held")
        Adjustment = self.env["wahy.teacher.adjustment"]
        with patch.object(fields.Date, "context_today", return_value=fields.Date.to_date("2026-04-06")):
            self.assertEqual(Adjustment._cron_missed_reports(), 1)
            self.assertEqual(Adjustment._cron_missed_reports(), 0)
        deduction = Adjustment.search([("subscription_id", "=", self.subscription.id), ("category", "=", "missed_report")])
        self.assertEqual(deduction.amount, 7)
        self.assertEqual(str(deduction.report_month), "2026-03-01")

    def test_payroll_and_kpi_statements(self):
        self._lesson("2026-05-04 09:00:00", state="held", duration_minutes=60)
        self._lesson("2026-05-05 09:00:00", state="student_absent", duration_minutes=60)
        late = self._lesson("2026-05-06 09:00:00", state="held", duration_minutes=60)
        late.teacher_late_minutes = 15
        late.adjustment_ids.action_confirm()
        self.env["wahy.teacher.adjustment"].create({
            "teacher_id": self.teacher.id, "date": "2026-05-20", "category": "bonus", "kind": "addition",
            "reason": "Eid bonus", "amount": 20, "state": "confirmed",
        })
        self.env.flush_all()
        payroll = self.env["wahy.teacher.payroll"].search([("teacher_id", "=", self.teacher.id), ("month", "=", "2026-05-01")])
        self.assertEqual(payroll.paid_lessons, 3)
        self.assertEqual(payroll.gross_amount, 18)
        self.assertEqual(payroll.deductions, 5)
        self.assertEqual(payroll.additions, 20)
        self.assertEqual(payroll.net_amount, 33)
        kpi = self.env["wahy.teacher.kpi"].search([("teacher_id", "=", self.teacher.id), ("month", "=", "2026-05-01")])
        self.assertEqual(kpi.held, 2)
        self.assertEqual(kpi.late_count, 1)
        self.assertEqual(kpi.reports_due, 1)
        self.assertEqual(kpi.punctuality_rate, 50)

    def test_monthly_wage_from_linked_employee(self):
        employee = self.env["hr.employee"].create({"name": "Synthetic employee", "wage": 300})
        self.teacher.write({"pay_basis": "monthly", "employee_id": employee.id})
        self._lesson("2026-06-02 09:00:00", state="held", duration_minutes=60)
        self.env.flush_all()
        payroll = self.env["wahy.teacher.payroll"].search([("teacher_id", "=", self.teacher.id), ("month", "=", "2026-06-01")])
        self.assertEqual(payroll.gross_amount, 300)
        self.assertEqual(payroll.net_amount, 300)

    def test_scheduled_actions_pause_and_stop(self):
        future = self._lesson(fields.Datetime.now() + timedelta(days=3))
        pause = self.env["wahy.scheduled.action"].create({
            "action_type": "pause_subscription", "subscription_id": self.subscription.id,
            "pause_return_date": fields.Date.today() + timedelta(days=30),
            "run_at": fields.Datetime.now() - timedelta(minutes=1),
        })
        with patch.object(type(self.env["ir.cron"]), "_commit_progress", return_value=60):
            self.env["wahy.scheduled.action"]._cron_run_due()
        self.assertEqual(pause.state, "done")
        self.assertEqual(self.subscription.state, "paused")
        stop = self.env["wahy.scheduled.action"].create({
            "action_type": "stop_subscription", "subscription_id": self.subscription.id,
            "stop_reason": "Moved abroad", "run_at": fields.Datetime.now(),
        })
        stop.action_run_now()
        self.assertEqual(stop.state, "done", stop.result)
        self.assertEqual(self.subscription.state, "stopped")
        self.assertEqual(future.state, "cancelled")
        self.assertEqual(future.credit_state, "not_credited")
        with self.assertRaises(ValidationError):
            self.env["wahy.scheduled.action"].create({"action_type": "pause_subscription",
                                                       "subscription_id": self.subscription.id})

    def test_failed_action_is_recorded_not_raised(self):
        action = self.env["wahy.scheduled.action"].create({
            "action_type": "resume_subscription", "subscription_id": self.subscription.id,
            "run_at": fields.Datetime.now(),
        })
        self.subscription.write({"state": "stopped", "end_date": "2026-02-01", "stop_reason": "Done"})
        with patch.object(type(self.subscription), "write", side_effect=ValidationError("blocked")):
            action.action_run_now()
        self.assertEqual(action.state, "failed")
        self.assertIn("blocked", action.result)
