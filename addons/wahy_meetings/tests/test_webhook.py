import hashlib
import hmac
import json
import time

from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestZoomWebhook(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        params = cls.env["ir.config_parameter"].sudo()
        params.set_float("wahy_management.late_rate_per_minute", 1)
        params.set_float("wahy_management.late_grace_minutes", 0)
        family = cls.env["wahy.family"].create({"name": "Hook family"})
        child = cls.env["wahy.child"].create({"name": "Hook Student", "family_id": family.id})
        teacher = cls.env["wahy.teacher"].create({"name": "Hook Teacher"})
        subscription = cls.env["wahy.subscription"].create({
            "name": "Hook plan", "child_id": child.id, "teacher_id": teacher.id,
            "start_date": "2026-01-01", "timezone": "UTC",
        })
        cls.lesson = cls.env["wahy.session"].create({
            "name": "Hook lesson", "kind": "lesson", "subscription_id": subscription.id, "child_id": child.id,
            "teacher_id": teacher.id, "duration_minutes": 30, "starts_at": "2026-02-02 10:00:00",
            "meeting_provider": "zoom", "meeting_ref": "555",
        })
        cls.env.company.sudo().wahy_zoom_webhook_secret = "s3cret"

    def _post(self, body, sign=True):
        raw = json.dumps(body).encode()
        stamp = str(int(time.time()))
        headers = {"Content-Type": "application/json", "x-zm-request-timestamp": stamp}
        if sign:
            digest = hmac.new(b"s3cret", b"v0:" + stamp.encode() + b":" + raw, hashlib.sha256).hexdigest()
            headers["x-zm-signature"] = "v0=" + digest
        return self.url_open("/wahy/zoom/webhook", data=raw, headers=headers)

    def _person(self, name, key, **times):
        return {"event": times.pop("event"), "payload": {"object": {"id": "555", "host_id": "h", "participant": dict(
            {"user_name": name, "participant_uuid": key, "id": key}, **times)}}}

    def test_url_validation_and_signature(self):
        response = self._post({"event": "endpoint.url_validation", "payload": {"plainToken": "abc"}}, sign=False)
        self.assertEqual(response.json()["encryptedToken"],
                         hmac.new(b"s3cret", b"abc", hashlib.sha256).hexdigest())
        bad = self._post(self._person("X", "x", event="meeting.participant_joined",
                                      join_time="2026-02-02T10:00:00Z"), sign=False)
        self.assertEqual(bad.status_code, 401)
        self.assertFalse(self.lesson.meeting_event_ids)

    def test_notices_fill_lateness_when_meeting_ends(self):
        self._post(self._person("Hook Student", "s", event="meeting.participant_joined", join_time="2026-02-02T09:58:00Z"))
        self._post(self._person("Hook Teacher", "t", event="meeting.participant_joined", join_time="2026-02-02T10:07:00Z"))
        self._post(self._person("Hook Teacher", "t", event="meeting.participant_left", leave_time="2026-02-02T10:20:00Z"))
        self._post(self._person("Hook Teacher", "t", event="meeting.participant_joined", join_time="2026-02-02T10:21:00Z"))
        self._post(self._person("Hook Student", "s", event="meeting.participant_left", leave_time="2026-02-02T10:35:00Z"))
        self._post({"event": "meeting.ended", "payload": {"object": {"id": "555", "end_time": "2026-02-02T10:36:00Z"}}})
        self.lesson.invalidate_recordset()
        self.assertEqual(len(self.lesson.meeting_event_ids), 6)
        self.assertEqual(self.lesson.state, "held")
        self.assertEqual(self.lesson.teacher_late_minutes, 7)
        self.assertEqual(self.lesson.actual_minutes, 37)
        deduction = self.lesson.adjustment_ids.filtered(lambda a: a.category == "lateness")
        self.assertEqual((deduction.state, deduction.amount), ("draft", 7))
