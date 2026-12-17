"""The inbox: the family panel and the trial wizard show family times in both zones."""
import uuid
from datetime import timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.tests import TransactionCase, tagged

from odoo.addons.wahy_inbox.tests.test_inbox import ENV


@tagged("post_install", "-at_install")
class TestBothTimesInbox(TransactionCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ", ENV))
        self.env.user.tz = "Africa/Cairo"
        model = self.env["wahy.conversation"]
        account = ENV["WAHY_META_INSTAGRAM_ID"]
        model._meta_receive("instagram", account, "4471", str(uuid.uuid4()), fields.Datetime.now(), "hello", None, None)
        self.chat = model.search([("inbox_route", "=", account + "/4471"), ("channel", "=", "instagram")], limit=1)
        self.family = self.chat.family_id
        self.family.timezone = "America/Chicago"
        child = self.env["wahy.child"].create({"name": "Both times student", "family_id": self.family.id})
        self.teacher = self.env["wahy.teacher"].create({"name": "Both times teacher"})
        self.sub = self.env["wahy.subscription"].create({
            "name": "Both times plan", "child_id": child.id, "teacher_id": self.teacher.id,
            "start_date": fields.Date.today(), "lessons_per_week": 1, "duration_minutes": "30",
            "timezone": "America/Chicago", "slot_ids": [Command.create({"weekday": "5", "start_hour": 10.0})],
        })

    def test_panel_shows_both_zones(self):
        start = (fields.Datetime.now() + timedelta(days=1)).replace(hour=3, minute=7, second=0, microsecond=0)
        self.env["wahy.session"].search([("subscription_id", "=", self.sub.id)]).unlink()
        self.env["wahy.session"].create({
            "subscription_id": self.sub.id, "child_id": self.sub.child_id.id, "teacher_id": self.teacher.id,
            "name": "Both times lesson", "kind": "lesson", "starts_at": start, "duration_minutes": 30,
        })
        student = self.chat.inbox_open()["panel"]["students"][0]
        self.assertIn("بتوقيت Chicago", student["schedule"])
        self.assertIn("بتوقيت القاهرة", student["schedule"])
        self.assertIn("بتوقيت Chicago", student["next"])
        self.assertIn("بتوقيت القاهرة", student["next"])

    def test_trial_wizard_shows_the_family_time(self):
        wizard = self.env["wahy.inbox.booking"].create({
            "message_id": self.chat.id, "teacher_id": self.teacher.id, "student": "New",
            "starts_at": fields.Datetime.now() + timedelta(days=3), "minutes": 30})
        self.assertIn("بتوقيت Chicago", wizard.family_when)
