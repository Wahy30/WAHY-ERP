"""Staff see a family time twice (their zone and the family's); the family sees its own, with its city."""
from datetime import datetime, timedelta

import pytz

from odoo.tests import tagged

from ..models.both_times import weekly_for_staff
from .test_signup import SignupCase


@tagged("post_install", "-at_install")
class TestBothTimes(SignupCase):
    def submit(self, code, tz="America/Chicago"):
        free = self.slots(self.quran, tz=tz)
        signup = self.Signup.wahy_submit(self.payload([self.student("Yusuf", 9, slot=free[0])], phone=self.ph(code),
                                                      timezone=tz))
        return signup, signup.student_ids.request_id

    def test_request_and_form_line_show_the_family_time_with_its_city(self):
        signup, request = self.submit("401")
        self.assertIn("بتوقيت Chicago", request.family_when)
        self.assertEqual(signup.student_ids.slot_family_when, request.family_when)

    def test_family_email_names_the_city(self):
        signup, request = self.submit("402")
        request.with_user(self.sales).action_approve()
        self.assertIn("(Chicago time)", request.email_mail_id.body_html)

    def test_booked_trial_shows_the_family_time(self):
        signup, request = self.submit("403", tz="America/New_York")
        request.with_user(self.sales).action_approve()
        session = request.session_id
        self.assertIn("بتوقيت New York", session.family_when)
        self.assertTrue(session.family_start_preview, "a trial has a family time too, from the family's zone")

    def test_weekly_time_in_the_staff_zone(self):
        # Monday 10:00 in Chicago, on its next date, is the same moment in Cairo.
        label = weekly_for_staff("0", 10.0, "America/Chicago", "Africa/Cairo")
        chicago = pytz.timezone("America/Chicago")
        now = datetime.now(chicago)
        day = (now + timedelta(days=(0 - now.weekday()) % 7)).date()
        cairo = chicago.localize(datetime(day.year, day.month, day.day, 10)).astimezone(pytz.timezone("Africa/Cairo"))
        hour = cairo.hour % 12 or 12
        self.assertIn(f"{hour}:00", label)
        self.assertIn("بتوقيت القاهرة", label)
