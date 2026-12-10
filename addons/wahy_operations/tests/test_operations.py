from unittest.mock import patch

from psycopg2.errors import ExclusionViolation

from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestWahyOperations(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.family = cls.env["wahy.family"].create({"name": "Synthetic family", "phone": "+15550101000"})
        cls.child = cls.env["wahy.child"].create({"name": "Synthetic student", "family_id": cls.family.id})
        cls.teacher = cls.env["wahy.teacher"].create({"name": "Synthetic teacher"})
        cls.subscription = cls.env["wahy.subscription"].create({
            "name": "Synthetic subscription",
            "child_id": cls.child.id,
            "teacher_id": cls.teacher.id,
            "start_date": "2026-01-01",
        })
        cls.session = cls.env["wahy.session"]
        cls.lesson_values = {
            "name": "Synthetic lesson",
            "kind": "lesson",
            "subscription_id": cls.subscription.id,
            "child_id": cls.child.id,
            "teacher_id": cls.teacher.id,
            "starts_at": "2026-01-05 09:00:00",
        }
        cls.trial_values = {
            "name": "Synthetic trial",
            "kind": "trial",
            "child_id": cls.child.id,
            "teacher_id": cls.teacher.id,
            "starts_at": "2026-01-05 09:30:00",
            "state": "booked",
        }

    def test_schedule_blocks_teacher_and_student_conflicts(self):
        self.session.create(self.lesson_values)
        self.session.create(self.trial_values)
        other_child = self.child.copy({"name": "Other synthetic student"})
        other_teacher = self.teacher.copy({"name": "Other synthetic teacher"})
        for override in ({"child_id": other_child.id}, {"teacher_id": other_teacher.id}):
            with self.subTest(override=override):
                with self.assertRaises(ExclusionViolation), self.env.cr.savepoint():
                    self.session.create({
                        **self.trial_values,
                        **override,
                        "starts_at": "2026-01-05 09:15:00",
                    }).flush_recordset()

    def test_recurring_schedule_is_timezone_aware_and_repeatable(self):
        self.subscription.write({
            "lessons_per_week": 1,
            "slot_ids": [(0, 0, {"weekday": "0", "start_hour": 9.0})],
        })
        with patch.object(fields.Date, "context_today", return_value=fields.Date.to_date("2026-01-05")):
            self.subscription.action_generate_lessons()
            self.subscription.action_generate_lessons()
        starts = sorted(fields.Datetime.to_string(start) for start in self.subscription.session_ids.mapped("starts_at"))
        self.assertEqual(starts, ["2026-01-05 07:00:00", "2026-01-12 07:00:00"])

    def test_sales_can_book_trials_but_cannot_access_lessons(self):
        lesson = self.session.create(self.lesson_values)
        sales_user = self._user_for_role("sales")
        sales_sessions = self.session.with_user(sales_user)
        trial = sales_sessions.create(self.trial_values)
        self.assertEqual(sales_sessions.search([("id", "in", (lesson.id, trial.id))]), trial)
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            lesson.with_user(sales_user).write({"notes": "Restricted"})
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            sales_sessions.create({**self.lesson_values, "starts_at": "2026-01-05 10:30:00"})
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            trial.write({"kind": "lesson", "state": "scheduled", "subscription_id": self.subscription.id})
        self.assertFalse(sales_user.has_group("base.group_system"))

    def test_teacher_and_public_cannot_read_family_records(self):
        for user in (self.env.ref("base.public_user"), self._user_for_role("teacher")):
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                self.family.with_user(user).read(["phone"])

    def test_family_stage_and_broadcast_consent(self):
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.family.write({"stage": "lost", "closure_reason": "abusive_spam"})
        self.family.write({"stage": "lost", "closure_reason": "schedule"})
        draft = self.env["wahy.broadcast"].create({
            "name": "Synthetic draft",
            "stage": "lost",
            "body": "Synthetic message",
        })
        self.assertIn(self.family, self.family.search(draft.action_preview_audience()["domain"]))
        self.family.marketing_opt_out = True
        self.assertNotIn(self.family, self.family.search(draft.action_preview_audience()["domain"]))

    def _user_for_role(self, role):
        group = self.env.ref("wahy_core.group_wahy_" + role)
        return self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Synthetic operations " + role,
            "login": "wahy-operations-test-" + role,
            "group_ids": [(6, 0, [group.id])],
        })
