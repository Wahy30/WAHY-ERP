"""Staff tasks for trial requests: one per request, short, both time zones, closed when nothing is left."""
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged

from .test_signup import SignupCase


@tagged("post_install", "-at_install")
class TestTrialTasks(SignupCase):
    def submit(self, code, name="Yusuf"):
        free = self.slots(self.quran)
        signup = self.Signup.wahy_submit(self.payload([self.student(name, 9, slot=free[0])], phone=self.ph(code)))
        return signup, signup.student_ids.request_id

    def tasks(self, family):
        return self.env["mail.activity"].search([("res_model", "=", "wahy.family"), ("res_id", "=", family.id)])

    def test_new_request_makes_one_short_task_with_both_time_zones(self):
        signup, request = self.submit("301")
        tasks = self.tasks(signup.family_id)
        self.assertEqual(len(tasks), 1)
        self.assertEqual(request.owner_activity_id, tasks)
        self.assertEqual(tasks.summary, "Yusuf · ترايل مستني موافقتك")
        self.assertLess(len(tasks.summary), 60, "the title stays short")
        self.assertNotIn(tasks.summary, tasks.note or "", "the title is not written twice")
        self.assertIn("بتوقيت القاهرة", tasks.note)
        self.assertIn("بتوقيت الأسرة، Chicago", tasks.note, "the parent's time is named too")
        self.assertIn(request.teacher_id.name, tasks.note)

    def test_hold_expiry_updates_the_same_task(self):
        signup, request = self.submit("302")
        request.hold_ids.sudo().write({"expires_at": fields.Datetime.now() - timedelta(minutes=1)})
        self.env["wahy.trial.hold"]._cron_wahy_expire()
        tasks = self.tasks(signup.family_id)
        self.assertEqual(len(tasks), 1, "no second task for the same request")
        self.assertIn("الحجز المؤقت خلص", tasks.note)

    def test_booking_closes_the_task(self):
        signup, request = self.submit("303")
        request.with_user(self.sales).action_approve()
        self.assertEqual(request.state, "booked")
        self.assertFalse(self.tasks(signup.family_id), "nothing is left to do once it's booked and confirmed")
        done = signup.family_id.message_ids.filtered(lambda m: "اتحجز" in (m.body or ""))
        self.assertTrue(done, "the family's history says it was booked")

    def test_reject_closes_the_task(self):
        signup, request = self.submit("304")
        request.with_user(self.sales).action_reject()
        self.assertFalse(self.tasks(signup.family_id))

    def test_past_time_fails_with_the_true_reason_on_the_same_task(self):
        signup, request = self.submit("305")
        request.sudo()._flow().write({"starts_at": fields.Datetime.now() - timedelta(hours=1)})
        self.assertFalse(request.with_user(self.sales).action_approve())
        self.assertEqual(request.failure, "الميعاد فات")
        tasks = self.tasks(signup.family_id)
        self.assertEqual(len(tasks), 1)
        self.assertIn("الميعاد فات", tasks.summary)

    def test_a_task_marked_done_by_hand_is_not_reused(self):
        signup, request = self.submit("306")
        request.owner_activity_id.action_feedback(feedback="seen")
        request.with_user(self.sales).action_reject()
        self.assertFalse(self.tasks(signup.family_id), "rejecting leaves nothing open")

    def test_a_sent_email_is_never_reported_as_failed(self):
        signup, request = self.submit("307")
        request.with_user(self.sales).action_approve()
        mail = request.email_mail_id
        # What Odoo does when it sends: it marks the mail failed first, sends, then marks it sent.
        mail.write({"state": "exception", "failure_type": "unknown",
                    "failure_reason": "Error without exception. Probably due to sending an email without computed "
                                      "recipients."})
        mail.write({"state": "sent", "failure_type": False, "failure_reason": False})
        self.env.cr.flush()
        self.assertEqual(request.email_state, "sent")
        self.assertFalse(self.tasks(signup.family_id), "no false alarm about the email")

    def test_email_failure_task_is_in_arabic(self):
        signup, request = self.submit("308")
        request.with_user(self.sales).action_approve()
        request.email_mail_id.write({"state": "exception", "failure_type": "mail_email_invalid",
                                     "failure_reason": "Invalid recipient"})
        self.env.cr.flush()
        tasks = self.tasks(signup.family_id)
        self.assertEqual(len(tasks), 1)
        self.assertIn("إيميل تأكيد الترايل ما وصلش", tasks.summary)
        self.assertIn("عنوان إيميل الأسرة غلط", tasks.note)
        self.assertNotIn("Invalid recipient", tasks.note, "the technical reason stays on the request")
        self.assertIn("Invalid recipient", request.email_note)

    def test_emails_are_sent_within_seconds_not_the_next_hour(self):
        from unittest.mock import patch
        cron = self.env.ref("mail.ir_cron_mail_scheduler_action")
        Cron = self.registry["ir.cron"]
        # The job itself may be switched off in a test copy, so check the ask, not the trigger row it makes.
        with patch.object(Cron, "_trigger", autospec=True) as trigger:
            signup, request = self.submit("309")
        self.assertTrue(self.env["mail.mail"].search([("model", "=", "wahy.signup"), ("res_id", "=", signup.id)]),
                        "the receipt email is queued")
        self.assertIn(cron.id, [call.args[0].id for call in trigger.call_args_list],
                      "and Odoo's mail job is asked to run now")
