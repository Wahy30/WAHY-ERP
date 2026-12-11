from unittest.mock import patch

from psycopg2.errors import ExclusionViolation

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestWahyOperations(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Error-message checks are written in English; run them in English
        # even when the database user works in Arabic.
        cls.env = cls.env(context=dict(cls.env.context, lang="en_US"))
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

    def test_dashboard_links_exact_visible_records_and_respects_roles(self):
        owner = self._user_for_role("owner")
        sales = self._user_for_role("sales")
        teacher = self._user_for_role("teacher")
        self.session.create({**self.lesson_values, "state": "held"})
        self.session.create({**self.trial_values, "state": "attended"})
        own_families = self.env["wahy.family"].with_user(owner).with_context(tz="Africa/Cairo")
        snapshot = own_families.dashboard_snapshot("2026-01-05", "2026-01-11", self.teacher.id)
        metrics = {row["label"]: row for row in snapshot["operations"]["metrics"]}
        held = metrics["حصص انعقدت"]
        self.assertEqual(held["value"], 1)
        self.assertEqual(held["previous"], 0)
        self.assertEqual(self.session.with_user(owner).search_count(held["domain"]), held["value"])
        self.assertEqual(metrics["نسبة حضور الطلاب"]["value"], 100)
        cohort = snapshot["operations"]["conversion"]
        self.assertEqual(cohort["attended"]["value"], 1)
        self.assertEqual(cohort["converted"]["value"], 0)  # Existing enrollment predates the trial.
        self.assertTrue(cohort["small_sample"])
        self.assertIsNone(cohort["rate"])
        self.assertIsNone(snapshot["finance"])
        self.assertEqual(len(snapshot["operations"]["calendar"]), 7)
        sales_snapshot = own_families.with_user(sales).dashboard_snapshot("2026-01-05", "2026-01-11")
        self.assertIsNone(sales_snapshot["operations"])
        self.assertFalse(sales_snapshot["teachers"])
        self.assertIsNone(sales_snapshot["finance"])
        with self.assertRaises(AccessError):
            own_families.with_user(teacher).dashboard_snapshot()
        with self.assertRaises(ValidationError):
            own_families.dashboard_snapshot("2026-01-12", "2026-01-05")

    def test_lesson_start_preview_handles_different_days_and_dst(self):
        self.subscription.timezone = "America/New_York"
        self.teacher.timezone = "Africa/Cairo"
        coordinator = self._user_for_role("coordination")
        lesson = self.session.with_user(coordinator).with_context(lang="en_US", tz="Asia/Kathmandu").new({
            **self.lesson_values,
            "starts_at": "2027-01-03 22:00:00",
        })
        self.assertEqual(lesson.family_start_preview, "Sunday, 3 Jan 2027, 17:00 · America/New_York")
        self.assertEqual(lesson.teacher_start_preview, "Monday, 4 Jan 2027, 00:00 · Africa/Cairo")

        lesson.starts_at = fields.Datetime.to_datetime("2027-03-21 21:00:00")
        self.assertEqual(lesson.family_start_preview, "Sunday, 21 Mar 2027, 17:00 · America/New_York")
        self.assertEqual(lesson.teacher_start_preview, "Sunday, 21 Mar 2027, 23:00 · Africa/Cairo")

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

    def test_future_booking_rejects_archived_people_but_preserves_history(self):
        now = fields.Datetime.to_datetime("2026-01-05 08:00:00")
        with patch.object(fields.Datetime, "now", return_value=now):
            existing = self.session.create(self.trial_values)
            self.teacher.active = False
            with self.assertRaisesRegex(ValidationError, "archived teacher"), self.env.cr.savepoint():
                self.session.create({**self.trial_values, "starts_at": "2026-01-05 11:00:00"})
            existing.state = "cancelled"
            history = self.session.create({
                **self.trial_values, "starts_at": "2026-01-04 11:00:00", "state": "attended",
            })
            self.assertEqual(history.state, "attended")
            self.teacher.active = True
            self.child.active = False
            with self.assertRaisesRegex(ValidationError, "archived student"), self.env.cr.savepoint():
                self.session.create({**self.trial_values, "starts_at": "2026-01-05 11:00:00"})

    def test_teacher_weekly_limit_counts_minutes_in_each_local_week(self):
        self.teacher.write({"max_weekly_minutes": 45, "timezone": "Africa/Cairo"})
        now = fields.Datetime.to_datetime("2026-01-03 08:00:00")
        with patch.object(fields.Datetime, "now", return_value=now):
            # Sunday 23:45 Cairo spans 15 minutes in each local week.
            crossing = self.session.create({**self.trial_values, "starts_at": "2026-01-04 21:45:00"})
            self.session.create({**self.trial_values, "starts_at": "2026-01-04 18:00:00"})
            monday = self.session.create({**self.trial_values, "starts_at": "2026-01-04 22:15:00"})
            self.assertTrue(crossing)
            over_limit = {**self.trial_values, "duration_minutes": 15, "starts_at": "2026-01-05 01:00:00"}
            with self.assertRaisesRegex(ValidationError, "weekly limit"), self.env.cr.savepoint():
                self.session.create(over_limit)
            monday.state = "cancelled"
            self.session.create(over_limit)
            self.teacher.max_weekly_minutes = 0
            self.session.create({**self.trial_values, "starts_at": "2026-01-05 04:00:00"})

    def test_reschedule_chain_cannot_loop_or_change_replacement_student(self):
        original, replacement, final = self.session.create([
            {**self.trial_values, "starts_at": f"2026-01-05 {hour}:30:00"}
            for hour in ("09", "10", "11")
        ])
        original.write({"state": "rescheduled", "replacement_id": replacement.id})
        replacement.write({"state": "rescheduled", "replacement_id": final.id})
        with self.assertRaisesRegex(ValidationError, "reschedule chain"), self.env.cr.savepoint():
            final.write({"state": "rescheduled", "replacement_id": original.id})
        other_student = self.child.copy({"name": "Other replacement student"})
        with self.assertRaisesRegex(ValidationError, "same type for the same student"), self.env.cr.savepoint():
            final.child_id = other_student
        self.assertEqual(replacement.replacement_id, final)
        self.assertEqual(final.child_id, self.child)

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

    def test_teacher_workspace_is_scoped_and_approval_is_separate(self):
        teacher_user = self._user_for_role("teacher")
        self.teacher.user_id = teacher_user
        lesson = self.session.create(self.lesson_values)
        other_teacher = self.teacher.copy({"name": "Other teacher"})
        other_session = self.session.create({
            **self.trial_values, "teacher_id": other_teacher.id,
        })
        scoped = self.session.with_user(teacher_user)
        self.assertEqual(scoped.search([("teacher_user_id", "=", teacher_user.id)]), lesson)
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            other_session.with_user(teacher_user).action_mark_held()
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            lesson.with_user(teacher_user).write({"state": "held"})
        with patch.object(fields.Datetime, "now", return_value=fields.Datetime.to_datetime("2026-01-05 09:05:00")):
            lesson.with_user(teacher_user).action_mark_held()
        self.assertEqual(lesson.state, "held")
        action = self.subscription.with_user(teacher_user).action_open_monthly_progress()
        report = self.env["wahy.progress"].browse(action["res_id"])
        report.with_user(teacher_user).write({"teacher_notes": "Synthetic notes"})
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            report.with_user(teacher_user).action_approve()
        report.action_approve()
        self.assertEqual(report.state, "approved")
        self.subscription.teacher_id = other_teacher
        self.assertEqual(report.teacher_id, self.teacher)

    def test_academy_reviewers_can_create_unsent_progress_drafts(self):
        for role, month in [("owner", "2026-01-01"), ("management", "2026-02-01")]:
            with self.subTest(role=role):
                reviewer = self._user_for_role(role)
                reports = self.env["wahy.progress"].with_user(reviewer)
                values = {
                    "name": "Synthetic draft",
                    "subscription_id": self.subscription.id,
                    "month": month,
                }
                report = reports.with_context(
                    default_delivery_mail_id=999999,
                    default_legacy_delivery_state="sent",
                    default_state="approved",
                ).create(values)
                self.assertEqual(report.state, "draft")
                self.assertEqual(report.delivery_state, "not_sent")
                self.assertFalse(report.sudo().delivery_mail_id)
                with self.assertRaises(AccessError), self.env.cr.savepoint():
                    reports.create({**values, "delivery_mail_id": 999999})

    def test_progress_delivery_tracks_native_queue_and_corrections(self):
        self.env.company.email = "academy@example.test"
        self.family.email = "parent@example.test"
        report = self.env["wahy.progress"].create({
            "name": "Synthetic report", "subscription_id": self.subscription.id, "month": "2026-01-01",
            "teacher_notes": "Private teacher note", "support_points": "<script>sample</script>",
        })
        with self.assertRaises(UserError):
            report.action_queue_email()
        report.action_approve()
        self.family.contact_opt_out = True
        with self.assertRaises(UserError):
            report.action_queue_email()
        self.family.contact_opt_out = False
        report.action_queue_email()
        self.assertEqual(report.delivery_state, "queued")
        with self.assertRaises(UserError):
            report.action_queue_email()
        mail = report.delivery_mail_id
        self.assertEqual(mail.email_to, self.family.email)
        self.assertNotIn("Private teacher note", mail.body_html)
        self.assertIn("&lt;script&gt;", mail.body_html)
        mail.state = "sent"
        self.assertEqual(report.delivery_state, "sent")
        revision = report._create_correction("Synthetic correction")
        self.assertFalse(report.current)
        self.assertEqual(revision.version, 2)
        self.assertEqual(revision.delivery_state, "not_sent")

    def test_trial_reminders_are_deduplicated_and_expire_on_reschedule(self):
        self.family.owner_id = self.env.ref("base.user_admin")
        trial = self.session.create(self.trial_values)
        now = fields.Datetime.to_datetime("2026-01-04 09:30:00")
        with patch.object(fields.Datetime, "now", return_value=now):
            self.session._cron_trial_reminders()
            self.session._cron_trial_reminders()
            reminders = self.env["wahy.followup"].search([("trial_id", "=", trial.id)])
            self.assertEqual(len(reminders), 1)
            self.assertEqual(reminders.assignee_id, self.family.owner_id)
            trial.starts_at = "2026-01-05 10:00:00"
            self.session._cron_trial_reminders()
            self.assertEqual(reminders.state, "cancelled")

    def test_trial_email_respects_quiet_hours_and_cancels_on_opt_out(self):
        self.env.company.email = "academy@example.test"
        self.family.write({"email": "parent@example.test", "language": "en", "timezone": "Africa/Cairo"})
        trial = self.session.create({**self.trial_values, "starts_at": "2026-01-05 06:30:00"})
        ledger = self.env["wahy.trial.email"]
        with patch.dict("os.environ", WAHY_TRIAL_EMAIL_ENABLED="1"):
            with patch.object(fields.Datetime, "now", return_value=fields.Datetime.to_datetime("2026-01-05 05:35:00")):
                self.session._cron_trial_email()
            self.assertFalse(ledger.search([("trial_id", "=", trial.id)]))
            with patch.object(fields.Datetime, "now", return_value=fields.Datetime.to_datetime("2026-01-05 05:59:00")):
                self.session._cron_trial_email()
            self.assertFalse(ledger.search([("trial_id", "=", trial.id)]))
            with patch.object(fields.Datetime, "now", return_value=fields.Datetime.to_datetime("2026-01-05 06:01:00")):
                self.session._cron_trial_email()
                self.session._cron_trial_email()
                entries = ledger.search([("trial_id", "=", trial.id)])
                self.assertEqual(len(entries), 1)
                self.assertEqual(entries.mail_id.state, "outgoing")
                self.family.contact_opt_out = True
                self.assertEqual(entries.mail_id.state, "cancel")

    def test_imported_contact_suppression_blocks_equivalent_address(self):
        import base64
        import hashlib
        import hmac

        actual = b"synthetic migration test key only" + b"!"
        self.env["ir.config_parameter"].set_str(
            "wahy_operations.legacy_suppression_pepper_sha256", hashlib.sha256(actual).hexdigest(),
        )
        self.env["wahy.contact.suppression"].create({
            "kind": "email", "identity_hash": hmac.digest(actual, b"v1|email|parent@gmail.com", "sha256").hex(),
        })
        suppressions = self.env["wahy.contact.suppression"]
        with patch.dict("os.environ", WAHY_LEGACY_SUPPRESSION_PEPPER=base64.b64encode(actual).decode()):
            self.assertTrue(suppressions._is_blocked("email", "p.ar.ent+new@googlemail.com"))
            self.assertFalse(suppressions._is_blocked("email", "other@example.test"))
        with patch.dict("os.environ", WAHY_LEGACY_SUPPRESSION_PEPPER=""):
            self.assertTrue(suppressions._is_blocked("email", "other@example.test"))

    def test_customer_can_study_and_sponsor_students_with_one_contact(self):
        sales_user = self._user_for_role("sales")
        customer = self.env["wahy.family"].with_user(sales_user).create({
            "name": "Synthetic adult", "email": "adult@example.test",
        })
        first = customer.action_enroll_self()["res_id"]
        self.assertEqual(customer.action_enroll_self()["res_id"], first)
        student = self.env["wahy.child"].browse(first).with_user(sales_user)
        self.assertEqual(student.student_partner_id, customer.partner_id)
        dependent = self.env["wahy.child"].with_user(sales_user).create({
            "name": "Synthetic dependent", "family_id": customer.id,
        })
        self.assertFalse(dependent.student_partner_id)
        subscription = self.subscription.copy({
            "name": "Self-funded subscription", "child_id": student.id,
        })
        self.assertEqual(subscription.customer_partner_id, customer.partner_id)
        customer.write({"name": "Renamed adult", "phone": "+12025550123"})
        self.assertEqual(student.name, "Renamed adult")
        self.assertEqual(customer.partner_id.phone, "+12025550123")
        self.assertEqual(dependent.name, "Synthetic dependent")
        customer.partner_id.sudo().write({"email": "updated@example.test"})
        self.assertEqual(customer.email, "updated@example.test")

    def test_existing_contact_reused_without_replacing_native_permissions(self):
        contact = self.env["res.partner"].create({"name": "Existing native contact", "email": "native@example.test"})
        sales_user = self._user_for_role("sales")
        action = contact.with_user(sales_user).action_open_wahy_customer()
        self.assertEqual(action["context"]["default_partner_id"], contact.id)
        customer = self.env["wahy.family"].with_user(sales_user).with_context(**action["context"]).create({
            "name": "Untrusted name", "email": "discard@example.test",
        })
        self.assertEqual(customer.partner_id, contact)
        self.assertEqual(customer.email, "native@example.test")
        self.assertEqual(contact.with_user(sales_user).action_open_wahy_customer()["res_id"], customer.id)
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            customer.write({"email": "disallowed@example.test"})
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            customer.write({"owns_partner": True})
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            customer.write({"partner_id": self.family.partner_id.id})

    def test_existing_student_activity_keeps_paying_customer(self):
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.child.write({"family_id": self.family.copy({"name": "Alternative payer"}).id})

    def test_native_contact_email_change_cancels_queued_progress_email(self):
        self.env.company.email = "academy@example.test"
        self.family.email = "old-payer@example.test"
        report = self.env["wahy.progress"].create({
            "name": "Synthetic report", "subscription_id": self.subscription.id, "month": "2026-01-01",
        })
        report.action_approve()
        report.action_queue_email()
        self.assertEqual(report.delivery_state, "queued")
        self.family.partner_id.write({"email": "new-payer@example.test"})
        self.assertEqual(self.family.email, "new-payer@example.test")
        self.assertEqual(report.delivery_mail_id.state, "cancel")
