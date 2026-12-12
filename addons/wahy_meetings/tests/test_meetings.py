from unittest.mock import MagicMock, patch

from odoo.tests import TransactionCase, tagged


def _response(status, payload):
    response = MagicMock(status_code=status, content=b"x", text="")
    response.json.return_value = payload
    return response


@tagged("post_install", "-at_install")
class TestWahyMeetings(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        params = cls.env["ir.config_parameter"].sudo()
        params.set_float("wahy_management.late_rate_per_minute", 0.5)
        params.set_float("wahy_management.late_grace_minutes", 5)
        family = cls.env["wahy.family"].create({"name": "Meeting family"})
        child = cls.env["wahy.child"].create({"name": "Meeting student", "family_id": family.id})
        cls.teacher = cls.env["wahy.teacher"].create({"name": "Meeting Teacher", "email": "t@example.com"})
        subscription = cls.env["wahy.subscription"].create({
            "name": "Meeting plan", "child_id": child.id, "teacher_id": cls.teacher.id,
            "start_date": "2026-01-01", "timezone": "UTC",
        })
        cls.lesson = cls.env["wahy.session"].create({
            "name": "Lesson", "kind": "lesson", "subscription_id": subscription.id, "child_id": child.id,
            "teacher_id": cls.teacher.id, "duration_minutes": 30, "starts_at": "2026-01-05 09:00:00",
        })
        cls.env.company.sudo().write({"zoom_client": "id", "zoom_client_secret": "secret",
                                      "zoom_company_refresh_token": "refresh"})

    def test_zoom_link_and_attendance_fill_lateness(self):
        token = _response(200, {"access_token": "access", "refresh_token": "refresh2"})
        created = _response(201, {"id": 123, "join_url": "https://zoom.example/j/123"})
        with patch("requests.post", side_effect=[token, created]):
            self.lesson.meeting_provider = "zoom"
            self.lesson.action_create_meeting_link()
        self.assertEqual(self.lesson.meeting_ref, "123")
        self.assertEqual(self.lesson.join_url, "https://zoom.example/j/123")
        self.assertEqual(self.env.company.sudo().zoom_company_refresh_token, "refresh2")

        participants = _response(200, {"participants": [
            {"name": "Student", "user_email": "", "join_time": "2026-01-05T09:01:00Z",
             "leave_time": "2026-01-05T09:31:00Z"},
            {"name": "Meeting Teacher", "user_email": "T@example.com", "join_time": "2026-01-05T09:12:00Z",
             "leave_time": "2026-01-05T09:40:00Z"},
        ]})
        with patch("requests.post", return_value=token), patch("requests.get", return_value=participants):
            self.lesson.action_fetch_meeting_attendance()
        self.assertEqual(self.lesson.attendance_source, "zoom")
        self.assertEqual(self.lesson.teacher_late_minutes, 12)
        self.assertEqual(self.lesson.actual_minutes, 39)
        deduction = self.lesson.adjustment_ids.filtered(lambda a: a.category == "lateness")
        self.assertEqual(deduction.state, "draft")
        self.assertEqual(deduction.amount, 3.5)
        self.assertEqual(self.lesson.state, "held")
        self.assertFalse(self.lesson.attendance_review)

    def test_teacher_alone_marks_student_absent_and_unknown_teacher_needs_review(self):
        self.lesson.write({"meeting_provider": "zoom", "meeting_ref": "9"})
        token = _response(200, {"access_token": "access", "refresh_token": "r"})
        alone = _response(200, {"participants": [
            {"name": "meeting teacher", "user_email": "", "join_time": "2026-01-05T09:00:00Z",
             "leave_time": "2026-01-05T09:30:00Z"}]})
        with patch("requests.post", return_value=token), patch("requests.get", return_value=alone):
            self.lesson.action_fetch_meeting_attendance()
        self.assertEqual(self.lesson.state, "student_absent")
        other = self.lesson.copy({"starts_at": "2026-01-06 09:00:00", "meeting_ref": "10", "meeting_provider": "zoom"})
        strangers = _response(200, {"participants": [
            {"name": "Someone", "user_email": "", "join_time": "2026-01-06T09:00:00Z",
             "leave_time": "2026-01-06T09:30:00Z"}]})
        with patch("requests.post", return_value=token), patch("requests.get", return_value=strangers):
            other.action_fetch_meeting_attendance()
        self.assertEqual(other.state, "scheduled")
        self.assertTrue(other.attendance_review)

    def test_teacher_own_zoom_account_is_used(self):
        self.teacher.sudo().wahy_zoom_refresh_token = "teacher-refresh"
        token = _response(200, {"access_token": "teacher-access", "refresh_token": "teacher-refresh2"})
        created = _response(201, {"id": 77, "join_url": "https://zoom.example/j/77?pwd=x"})
        lesson = self.lesson.copy({"starts_at": "2026-01-07 09:00:00"})
        with patch("requests.post", side_effect=[token, created]) as post:
            lesson.meeting_provider = "zoom"
            lesson.action_create_meeting_link()
        self.assertIn("/users/me/meetings", post.call_args_list[1].args[0])
        self.assertEqual(post.call_args_list[1].kwargs["headers"]["Authorization"], "Bearer teacher-access")
        self.assertEqual(self.teacher.sudo().wahy_zoom_refresh_token, "teacher-refresh2")
        self.assertIn("&uname=Meeting%20Teacher", lesson.teacher_join_url)
        self.assertFalse(lesson.zoom_room_id)

    def test_odoo_meeting_logs_join_and_leave(self):
        from odoo import fields as odoo_fields
        from datetime import timedelta
        user = self.env["res.users"].create({
            "name": "Meeting Teacher", "login": "meet.teacher@example.com",
            "group_ids": [(4, self.env.ref("wahy_core.group_wahy_teacher").id)]})
        self.teacher.user_id = user
        lesson = self.lesson.copy({"starts_at": odoo_fields.Datetime.now() - timedelta(minutes=8),
                                   "meeting_provider": "odoo"})
        lesson.action_create_meeting_link()
        channel = lesson.meeting_channel_id
        self.assertIn(f"/chat/{channel.id}/", lesson.join_url)
        self.assertEqual(lesson.subscription_id.meeting_channel_id, channel)
        guest = self.env["mail.guest"].create({"name": "Meeting student"})
        channel._add_members(guests=guest)
        members = channel.channel_member_ids
        student_member = members.filtered(lambda m: m.guest_id == guest)
        teacher_member = members.filtered(lambda m: m.partner_id == user.partner_id)
        rtc = self.env["discuss.channel.rtc.session"].sudo()
        student = rtc.create({"channel_member_id": student_member.id})
        teacher = rtc.create({"channel_member_id": teacher_member.id})
        teacher.unlink()
        student.unlink()
        self.assertEqual(len(lesson.meeting_event_ids), 4)
        self.assertEqual(lesson.attendance_source, "odoo")
        self.assertEqual(lesson.state, "held")
        self.assertEqual(lesson.teacher_late_minutes, 8)
        self.assertTrue(lesson.student_joined_at)
        self.assertEqual(set(lesson.meeting_event_ids.mapped("role")), {"teacher", "student"})

    def test_room_logs_calls_outside_lesson_time_and_links_everything(self):
        user = self.env["res.users"].create({
            "name": "Room Teacher", "login": "room.teacher@example.com",
            "group_ids": [(4, self.env.ref("wahy_core.group_wahy_teacher").id)]})
        self.teacher.user_id = user
        lesson = self.lesson.copy({"starts_at": "2030-01-01 09:00:00", "meeting_provider": "odoo"})
        lesson.action_create_meeting_link()
        room = lesson.meeting_channel_id
        self.assertEqual(room.wahy_subscription_id, lesson.subscription_id)
        guest = self.env["mail.guest"].create({"name": "Parent"})
        room._add_members(guests=guest)
        member = room.channel_member_ids.filtered(lambda m: m.guest_id == guest)
        rtc = self.env["discuss.channel.rtc.session"].sudo().create({"channel_member_id": member.id})
        rtc.unlink()
        events = room.wahy_event_ids
        self.assertEqual(len(events), 2)
        self.assertTrue(all(events.mapped("outside_lesson")))
        self.assertEqual(set(events.mapped("role")), {"student"})
        self.assertEqual(events.teacher_id, self.teacher)
        self.assertEqual(lesson.state, "scheduled", "a call outside lesson time changes no lesson")
        self.assertEqual(self.teacher.meeting_event_count, 2)
        self.assertEqual(lesson.subscription_id.meeting_event_count, 2)
        self.assertEqual(room.wahy_current_session_id, lesson)
        self.assertEqual(room.action_wahy_open_room()["res_id"], room.id)
        self.assertTrue(lesson.teacher_identification)

    def test_room_serves_all_lessons_and_teacher_login(self):
        from odoo.exceptions import UserError
        later = self.lesson.copy({"starts_at": "2031-01-02 09:00:00", "meeting_provider": "odoo"})
        other = self.lesson.copy({"starts_at": "2031-01-09 09:00:00"})
        later.action_create_meeting_link()
        room = later.meeting_channel_id
        self.assertEqual(room.default_display_mode, "video_full_screen")
        self.assertTrue(room.wahy_student_link.startswith("http"))
        self.assertEqual(other.meeting_channel_id, room, "upcoming lessons share the room")
        self.assertEqual(other.join_url, room.wahy_student_link)
        new = self.lesson.copy({"starts_at": "2031-01-16 09:00:00"})
        self.assertEqual(new.meeting_channel_id, room, "new lessons get the room too")
        self.assertFalse(self.teacher.wahy_has_login)
        self.teacher.email = False
        with self.assertRaises(UserError):
            self.teacher.action_create_teacher_login()
        self.teacher.email = "Login.Teacher@example.com"
        self.teacher.action_create_teacher_login()
        self.assertTrue(self.teacher.wahy_has_login)
        self.assertEqual(self.teacher.sudo().user_id.login, "login.teacher@example.com")
        self.assertIn(self.teacher.id, self.env["wahy.teacher"].search([("wahy_has_login", "=", True)]).ids)

    def test_late_with_zero_rate_is_flagged(self):
        self.env["ir.config_parameter"].sudo().set_float("wahy_management.late_rate_per_minute", 0)
        self.lesson._wahy_apply_attendance([
            {"name": "Meeting Teacher", "email": "", "join": self.lesson.starts_at.replace(minute=15), "leave": None,
             "role": "teacher"},
            {"name": "Kid", "email": "", "join": self.lesson.starts_at, "leave": None, "role": "student"}], "odoo")
        self.assertEqual(self.lesson.teacher_late_minutes, 15)
        self.assertTrue(self.lesson.attendance_review)
        self.assertFalse(self.lesson.adjustment_ids)
