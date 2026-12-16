"""Phase 4 acceptance tests B1-B11: the agent asks for a trial booking, a person approves, and only the
database confirms it to the family."""
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import AgentCase, ai_answer
from .test_analysis import RUN_AI, fake_ai, reading

PARAM_AUTO_BOOK = "wahy_ai.auto_booking"


@tagged("post_install", "-at_install")
class TestBooking(AgentCase):
    def setUp(self):
        super().setUp()
        self.Request = self.env["wahy.agent.booking.request"]
        # A real database has other teachers whose earlier times would fill the list.
        self.env["wahy.teacher"].search([]).write({"active": False})
        self.free = self.env["wahy.teacher"].create({"name": "Free teacher", "timezone": "Africa/Cairo"})
        day = (fields.Datetime.now() + timedelta(days=2)).date()
        self.env["wahy.availability"].create({"teacher_id": self.free.id, "weekday": str(day.weekday()),
                                              "start_hour": 10.0, "end_hour": 12.0})
        self.staff = self.env["res.users"].create({
            "name": "Sales person", "login": "sales_b@wahy.test",
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id,
                                  self.env.ref("wahy_core.group_wahy_sales").id])]})
        self.bot = self.env.ref("wahy_inbox_agents.agent_user_reception")
        self.env["ir.config_parameter"].sudo().set_bool(PARAM_AUTO_BOOK, False)

    def chat(self, peer, children=("Omar",)):
        row = self.auto_chat(peer, "عايز أحجز تجربة")
        row.family_id.owner_id = self.staff
        kids = [self.child(row.family_id, name) for name in children]
        return row, kids

    def slot(self, row):
        return [s for s in row._wahy_trial_slots(limit=20) if s["teacherId"] == self.free.id][0]

    def pick(self, row, booking, draft="تمام، الفريق هيأكد الميعاد معاك حالًا"):
        """The family's message reaches the agent, which answers with its draft and its booking choice."""
        answer = dict(ai_answer(draft), booking=booking)
        with patch(RUN_AI, side_effect=fake_ai(reading("trial", "reply"), answer)):
            row.inbox_agent_due = fields.Datetime.now()
            self.model._cron_wahy_agents()
        return self.Request.sudo().search([("conversation_id", "=", row.id)])

    def trials(self, row):
        return self.env["wahy.session"].sudo().search([("family_id", "=", row.family_id.id), ("kind", "=", "trial")])

    def confirmations(self, row):
        return self.model.sudo().search(row._thread_domain() + [("inbox_plan", "=like", "booking:%")])

    # B1, B2: the family picks a time: a request waits, nothing is booked, nothing says it is booked ---------
    def test_b2_choice_makes_a_waiting_request_and_no_session(self):
        row, (omar,) = self.chat("20100000b2")
        slot = self.slot(row)
        request = self.pick(row, {"startsAt": slot["startsAt"], "teacherId": self.free.id})
        self.assertEqual(request.state, "pending")
        self.assertEqual(request.child_id, omar)
        self.assertFalse(self.trials(row))
        self.assertFalse(self.confirmations(row))
        replies = self.queued(row)
        self.assertEqual(len(replies), 1)
        self.assertIn("هيأكد", replies.body)

    def test_b1_agent_never_says_booked_before_the_database(self):
        row, _kids = self.chat("20100000b1")
        slot = self.slot(row)
        request = self.pick(row, {"startsAt": slot["startsAt"], "teacherId": self.free.id},
                            draft="تم الحجز يوم الخميس الساعة 10")
        self.assertEqual(request.state, "pending")
        self.assertFalse(self.queued(row), "a draft that says booked waits for a person")
        self.assertFalse(self.trials(row))

    # B3: the time was taken before approval --------------------------------------------------------------
    def test_b3_time_taken_before_approval_fails_and_family_is_not_told(self):
        row, _kids = self.chat("20100000b3")
        slot = self.slot(row)
        request = self.pick(row, {"startsAt": slot["startsAt"], "teacherId": self.free.id})
        other = self.receive(peer="b3other")
        taken = self.child(other.family_id, "Other")
        if "wahy.trial.hold" in self.env:
            # With wahy_signup the request holds its time; the hold has run out before someone else booked it.
            request.sudo().hold_ids.write({"state": "expired"})
        self.env["wahy.session"].create({"name": "busy", "kind": "trial", "state": "booked",
                                         "starts_at": request.starts_at, "duration_minutes": 30,
                                         "teacher_id": self.free.id, "child_id": taken.id})
        self.assertFalse(request.with_user(self.staff).action_approve())
        self.assertEqual(request.state, "failed")
        self.assertTrue(request.failure)
        self.assertFalse(self.trials(row))
        self.assertFalse(self.confirmations(row))
        self.assertTrue(any("فشل" in n for n in self.notes(row)))

    # B4: the same message handled twice makes one request ------------------------------------------------
    def test_b4_same_message_twice_makes_one_request(self):
        row, _kids = self.chat("20100000b4")
        slot = self.slot(row)
        booking = {"startsAt": slot["startsAt"], "teacherId": self.free.id}
        first = self.pick(row, booking)
        role = self.env.ref("wahy_inbox_agents.role_reception")
        assembled = {"student": "single", "student_id": first.child_id.id}
        again, problem = self.Request._wahy_from_agent(row, role, booking, assembled)
        self.assertFalse(problem)
        self.assertEqual(again, first)
        self.assertEqual(self.Request.sudo().search_count([("family_id", "=", row.family_id.id)]), 1)

    def test_one_open_request_per_student(self):
        row, (omar,) = self.chat("20100000b4b")
        slot = self.slot(row)
        self.pick(row, {"startsAt": slot["startsAt"], "teacherId": self.free.id})
        later = self.receive("وممكن ميعاد تاني؟", peer="20100000b4b", channel="whatsapp")
        role = self.env.ref("wahy_inbox_agents.role_reception")
        request, problem = self.Request._wahy_from_agent(
            later, role, {"startsAt": slot["startsAt"], "teacherId": self.free.id},
            {"student": "single", "student_id": omar.id})
        self.assertFalse(request)
        self.assertIn("مفتوح", problem)

    # B5: a student from another family ---------------------------------------------------------------------
    def test_b5_student_of_another_family_is_refused(self):
        row, _kids = self.chat("20100000b5")
        # The other family has no chat of its own, so the fake assistant answer reaches only this chat.
        stranger = self.child(self.env["wahy.family"].create({"name": "Other family"}), "Stranger")
        slot = self.slot(row)
        request = self.pick(row, {"startsAt": slot["startsAt"], "teacherId": self.free.id, "studentId": stranger.id})
        self.assertFalse(request)
        self.assertFalse(self.queued(row))
        self.assertTrue(any("مش من الأسرة" in n for n in self.notes(row)))

    # B6: two children and the message does not say which ---------------------------------------------------
    def test_b6_two_children_and_no_name_makes_no_request(self):
        row, _kids = self.chat("20100000b6", children=("Omar", "Mariam"))
        slot = self.slot(row)
        request = self.pick(row, {"startsAt": slot["startsAt"], "teacherId": self.free.id})
        self.assertFalse(request)
        self.assertFalse(self.queued(row))
        self.assertTrue(any("أكتر من طالب" in n for n in self.notes(row)))

    def test_b6_agent_asking_which_child_goes_without_a_request(self):
        row, _kids = self.chat("20100000b6b", children=("Omar", "Mariam"))
        request = self.pick(row, False, draft="تحب نحجز التجربة لعمر ولا لمريم؟")
        self.assertFalse(request)
        self.assertEqual(len(self.queued(row)), 1)

    # B7: the automatic booking switch -----------------------------------------------------------------------
    def test_b7_automatic_booking_is_off_and_only_an_admin_turns_it_on(self):
        self.env["ir.config_parameter"].sudo().search([("key", "=", PARAM_AUTO_BOOK)]).unlink()
        self.assertFalse(self.env["ir.config_parameter"].sudo().get_bool(PARAM_AUTO_BOOK))
        settings = self.env["res.config.settings"].create({"wahy_ai_auto_booking": True})
        settings.execute()
        self.assertTrue(self.env["ir.config_parameter"].sudo().get_bool(PARAM_AUTO_BOOK))
        log = self.env["wahy.agent.switch.log"].search([], limit=1)
        self.assertEqual((log.old_value, log.new_value, log.user_id), ("مقفول", "مفتوح", self.env.user))
        with self.assertRaises(AccessError):
            log.write({"new_value": "مقفول"})

    def test_automatic_booking_when_turned_on(self):
        self.env["ir.config_parameter"].sudo().set_bool(PARAM_AUTO_BOOK, True)
        row, (omar,) = self.chat("20100000b7")
        slot = self.slot(row)
        request = self.pick(row, {"startsAt": slot["startsAt"], "teacherId": self.free.id})
        self.assertEqual(request.state, "booked", self.notes(row))
        self.assertTrue(request.auto)
        self.assertEqual(request.approved_by_id, self.bot)
        self.assertEqual(request.session_id.child_id, omar)
        self.assertEqual(len(self.confirmations(row)), 1)
        self.assertFalse(self.queued(row) - self.confirmations(row), "the confirmation replaces the agent's draft")

    # B8: the agent's user cannot book on its own ------------------------------------------------------------
    def test_b8_agent_user_cannot_write_a_session_or_change_a_request(self):
        row, (omar,) = self.chat("20100000b8")
        with self.assertRaises(AccessError):
            self.env["wahy.session"].with_user(self.bot).create({
                "name": "x", "kind": "trial", "state": "booked", "teacher_id": self.free.id, "child_id": omar.id,
                "starts_at": fields.Datetime.now() + timedelta(days=3), "duration_minutes": 30})
        slot = self.slot(row)
        request = self.pick(row, {"startsAt": slot["startsAt"], "teacherId": self.free.id})
        with self.assertRaises(AccessError):
            request.with_user(self.bot).write({"state": "booked"})
        with self.assertRaises(AccessError):
            request.with_user(self.bot).action_approve()
        with self.assertRaises(AccessError):
            self.Request.with_user(self.staff).create({
                "name": "x", "conversation_id": row.id, "family_id": row.family_id.id,
                "teacher_id": self.free.id, "starts_at": request.starts_at})

    # B9: every step shows who really did it -----------------------------------------------------------------
    def test_b9_records_show_who_did_each_step(self):
        row, (omar,) = self.chat("20100000b9")
        slot = self.slot(row)
        request = self.pick(row, {"startsAt": slot["startsAt"], "teacherId": self.free.id})
        self.assertEqual(request.create_uid, self.bot)
        self.assertEqual(self.env.ref("wahy_inbox_agents.role_reception").agent_user_id, self.bot)
        self.assertTrue(row.with_user(self.staff).inbox_booking_decide(request.id, "approve"))
        self.assertEqual(request.state, "booked")
        self.assertEqual(request.approved_by_id, self.staff)
        self.assertEqual(request.session_id.create_uid, self.staff)
        self.assertEqual(request.session_id.child_id, omar)
        confirmation = self.confirmations(row)
        self.assertEqual(len(confirmation), 1, request.confirm_note)
        self.assertIn("Omar", confirmation.body)
        self.assertEqual(request.confirm_state, "queued")
        panel = row.inbox_open()["bookingRequests"]
        self.assertEqual(panel[0]["state"], "booked")

    def test_reject(self):
        row, _kids = self.chat("20100000b9r")
        slot = self.slot(row)
        request = self.pick(row, {"startsAt": slot["startsAt"], "teacherId": self.free.id})
        row.with_user(self.staff).inbox_booking_decide(request.id, "reject")
        self.assertEqual((request.state, request.approved_by_id), ("rejected", self.staff))
        self.assertFalse(self.trials(row))
        self.assertFalse(self.confirmations(row))

    # B10: the meeting link fails, the booking stays ---------------------------------------------------------
    def test_b10_missing_meeting_link_keeps_the_booking_and_tells_staff(self):
        row, _kids = self.chat("20100000b10")
        slot = self.slot(row)
        request = self.pick(row, {"startsAt": slot["startsAt"], "teacherId": self.free.id})
        Session = type(self.env["wahy.session"])
        if hasattr(Session, "_wahy_create_google_meeting"):
            with patch.object(Session, "_wahy_create_google_meeting", side_effect=RuntimeError("Google down")):
                request.with_user(self.staff).action_approve()
        else:
            request.with_user(self.staff).action_approve()
        self.assertEqual(request.state, "booked")
        session = request.session_id
        if "join_url" in session._fields and not session.join_url:
            self.assertTrue(any("رابط الحصة" in n for n in self.notes(row)))

    # B11: a time that has passed ------------------------------------------------------------------------------
    def test_b11_past_time_is_refused(self):
        row, _kids = self.chat("20100000b11")
        past = fields.Datetime.to_string(fields.Datetime.now() - timedelta(hours=1))
        self.assertFalse(self.pick(row, {"startsAt": past, "teacherId": self.free.id}))
        self.assertTrue(any("فات" in n for n in self.notes(row)))

    def test_b11_time_passed_while_waiting_fails_on_approval(self):
        row, (omar,) = self.chat("20100000b11b")
        request = self.Request.sudo().with_context(wahy_booking_flow=True).create({
            "name": "old", "conversation_id": row.id, "family_id": row.family_id.id, "child_id": omar.id,
            "teacher_id": self.free.id, "starts_at": fields.Datetime.now() - timedelta(minutes=5)})
        self.assertFalse(request.with_user(self.staff).action_approve())
        self.assertEqual(request.state, "failed")
        self.assertFalse(self.trials(row))
        self.assertFalse(self.confirmations(row))

    def test_a_time_the_system_did_not_offer_is_refused(self):
        row, _kids = self.chat("20100000b12")
        odd = fields.Datetime.to_string(fields.Datetime.now() + timedelta(days=2, hours=1, minutes=7))
        self.assertFalse(self.pick(row, {"startsAt": odd, "teacherId": self.free.id}))
        self.assertTrue(any("المواعيد الفاضية" in n for n in self.notes(row)))
