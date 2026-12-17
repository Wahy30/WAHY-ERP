"""Acceptance tests for the sign-up form and trial requests (plan approved by Ahmed, Dec 16).

Numbers in the test names follow the acceptance list in the plan (S1-S32)."""
import re
import uuid
from datetime import timedelta
from unittest.mock import patch

from freezegun import freeze_time

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged

from odoo.addons.wahy_inbox.tests.test_inbox import ENV
from odoo.addons.wahy_inbox_agents.models import context as ctx
from odoo.addons.wahy_inbox_agents.models.booking_request import english_label
from odoo.addons.wahy_inbox_agents.models.slots import _week_bounds, _zone

from ..models.signup import SignupError


class SignupCase(TransactionCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ", ENV))
        self.Signup = self.env["wahy.signup"]
        self.Finder = self.env["wahy.trial.finder"]
        # A real database has other teachers whose times would fill the lists.
        self.env["wahy.teacher"].search([]).write({"active": False})
        self.quran = self.env["wahy.subject"].create({"name": "Quran (test)"})
        self.tajweed = self.env["wahy.subject"].create({"name": "Tajweed (test)"})
        self.female = self.teacher("Ustadha Test", "female", self.quran)
        self.male = self.teacher("Sheikh Test", "male", self.quran | self.tajweed)
        self.sales = self.user("sales", "wahy_core.group_wahy_sales")
        self.coordinator = self.user("coord", "wahy_core.group_wahy_coordination")
        params = self.env["ir.config_parameter"].sudo()
        params.set_bool("wahy_ai.auto_booking", False)
        params.set_bool("wahy_signup.closed", False)
        params.set_int("wahy_signup.rate_limit", 5)
        # Real-looking Chicago numbers (+1 312) with a random part, so phonenumbers accepts them and a
        # real database is very unlikely to hold them already.
        self.run_code = str(uuid.uuid4().int % 8000 + 2000)
        self.us = self.env.ref("base.us")
        self.illinois = self.env["res.country.state"].search([("country_id", "=", self.us.id), ("code", "=", "IL")])
        self.reads_help = self.env.ref("wahy_signup.level_reads_help")
        self.reads_help.subject_ids = False
        self.facebook = self.env.ref("utm.utm_source_facebook")
        self.facebook.wahy_signup_visible = True
        weeks = self.Signup._wahy_per_week_options()
        self.per_week = 2 if 2 in weeks else weeks[0]

    def ph(self, code):
        return f"+1312{self.run_code}{code}"

    def peer(self, code):
        return self.ph(code)[1:]

    def user(self, name, group):
        return self.env["res.users"].create({
            "name": name.title() + " S", "login": f"{name}_signup@wahy.test",
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id, self.env.ref(group).id])]})

    def teacher(self, name, gender, subjects, start=6.0, end=23.0):
        teacher = self.env["wahy.teacher"].create({"name": name, "timezone": "Africa/Cairo", "gender": gender,
                                                   "subject_ids": [(6, 0, subjects.ids)]})
        for day in range(7):
            self.env["wahy.availability"].create({"teacher_id": teacher.id, "weekday": str(day),
                                                  "start_hour": start, "end_hour": end})
        return teacher

    def slots(self, subject=None, gender=None, tz="America/Chicago", **kw):
        return self.Finder.wahy_find(lambda utc: english_label(utc, tz), limit=kw.pop("limit", 12),
                                     days=kw.pop("days", 10), subject=subject, gender=gender, **kw)

    def student(self, name="Yusuf", age=9, subject=None, slot=None, pref="any", callback=False):
        row = {"name": name, "age": age, "subject_id": (subject or self.quran).id, "teacher_pref": pref,
               "level": self.reads_help.id, "per_week": self.per_week, "callback": callback or not slot}
        if slot:
            row["slot"] = {"teacherId": slot["teacherId"], "startsAt": slot["startsAt"]}
        return row

    def payload(self, students, phone=None, consent=True, **extra):
        phone = self.ph("101") if phone is None else phone
        data = {"parent_name": "Sarah Carter", "email": "sarah.carter@example.com", "phone": phone,
                "timezone": "America/Chicago", "students": students, "consent": consent,
                "submission_key": str(uuid.uuid4()), "heard_source_id": self.facebook.id,
                "country_id": self.us.id, "state_id": self.illinois.id, "phone_country_id": self.us.id}
        data.update(extra)
        return data

    def families(self, phone):
        return self.env["wahy.family"].with_context(active_test=False).search([("respondio_phone", "=", phone)])

    def chat_family(self, peer):
        """A first WhatsApp message from a new number: the inbox makes the family."""
        account = ENV["WAHY_META_WHATSAPP_ID"]
        conv = self.env["wahy.conversation"]
        conv._meta_receive("whatsapp", account, peer, str(uuid.uuid4()), fields.Datetime.now(), "Salam", None, None)
        row = conv.search([("inbox_route", "=", account + "/" + peer)], limit=1)
        row.family_id.phone = "+" + peer
        return row

    def say(self, peer, text):
        """A WhatsApp message from this number; returns that message."""
        account = ENV["WAHY_META_WHATSAPP_ID"]
        conv = self.env["wahy.conversation"]
        conv._meta_receive("whatsapp", account, peer, str(uuid.uuid4()), fields.Datetime.now(), text, None, None)
        return conv.search([("inbox_route", "=", account + "/" + peer)], order="id desc", limit=1)

    def read_link(self, row, role):
        return self.env["wahy.agent.context"]._wahy_read(row, "signup_link", role, self.env["wahy.child"], "none")

    def book(self, teacher, starts_at, name="Busy"):
        family = self.env["wahy.family"].create({"name": name, "phone": self.ph(str(uuid.uuid4().int % 9000 + 1000))})
        kid = self.env["wahy.child"].create({"name": name + " kid", "family_id": family.id})
        return self.env["wahy.session"].create({"name": name, "kind": "trial", "state": "booked",
                                                "starts_at": starts_at, "duration_minutes": 30,
                                                "teacher_id": teacher.id, "child_id": kid.id})


@tagged("post_install", "-at_install")
class TestSignup(SignupCase):

    # S1: a new parent registers two children -------------------------------------------------------------------
    def test_s01_new_parent_two_children(self):
        free = self.slots(self.quran)
        signup = self.Signup.wahy_submit(self.payload([self.student("Yusuf", 9, slot=free[0]),
                                                       self.student("Maryam", 7, slot=free[1])]))
        family = self.families(self.ph("101"))
        self.assertEqual(len(family), 1)
        self.assertEqual(signup.family_id, family)
        self.assertEqual(signup.state, "verified")
        self.assertEqual(family.registration_state, "verified")
        self.assertEqual(sorted(family.child_ids.mapped("name")), ["Maryam", "Yusuf"])
        requests = signup.student_ids.request_id
        self.assertEqual(len(requests), 2)
        self.assertEqual(set(requests.mapped("state")), {"pending"})
        self.assertEqual(set(requests.mapped("source")), {"form"})
        self.assertEqual(set(requests.hold_ids.mapped("state")), {"held"})
        self.assertFalse(self.env["wahy.session"].search([("family_id", "=", family.id)]), "nothing booked yet")

    # S2 / S24: a number that already belongs to a family -------------------------------------------------------
    def test_s02_existing_number_goes_to_review_and_changes_nothing(self):
        family = self.env["wahy.family"].create({"name": "Existing Family", "phone": self.ph("102"),
                                                 "email": "old@example.com"})
        kid = self.env["wahy.child"].create({"name": "Ali", "family_id": family.id})
        free = self.slots(self.quran)
        signup = self.Signup.wahy_submit(self.payload([self.student("Hamza", 10, slot=free[0])],
                                                      phone=self.ph("102"), parent_name="Someone Else"))
        self.assertEqual(signup.state, "needs_review")
        self.assertEqual(family.child_ids, kid)
        self.assertEqual((family.name, family.email), ("Existing Family", "old@example.com"))
        self.assertFalse(signup.student_ids.request_id)
        self.assertEqual(len(self.families(self.ph("102"))), 1)

    def test_s24_wrong_number_is_reviewed_then_linked_by_staff(self):
        family = self.env["wahy.family"].create({"name": "Another Family", "phone": self.ph("124")})
        free = self.slots(self.quran)
        signup = self.Signup.wahy_submit(self.payload([self.student("Bilal", 11, slot=free[0])],
                                                      phone=self.ph("124")))
        self.assertEqual(signup.state, "needs_review")
        self.assertFalse(family.child_ids)
        self.assertTrue(signup.activity_ids, "staff get a to-do to review it")
        signup.with_user(self.sales).action_wahy_link_family()
        self.assertEqual(signup.state, "verified")
        self.assertIn("Bilal", family.child_ids.mapped("name"))
        self.assertEqual(signup.student_ids.request_id.state, "pending")

    # S3: an adult registers themselves ----------------------------------------------------------------------
    def test_s03_adult_registers_self(self):
        free = self.slots(self.quran)
        signup = self.Signup.wahy_submit(self.payload([self.student("Ibrahim Johnson", 34, slot=free[0])],
                                                      phone=self.ph("103"), self_student=True, consent=False,
                                                      parent_name="Ibrahim Johnson"))
        child = signup.student_ids.child_id
        self.assertTrue(child.is_self_paying)
        self.assertEqual(child.family_id, signup.family_id)
        self.assertEqual(signup.student_ids.request_id.state, "pending")

    def test_s03_child_cannot_register_self(self):
        with self.assertRaises(SignupError):
            self.Signup.wahy_submit(self.payload([self.student("Kid", 12)], phone=self.ph("113"), self_student=True))
        self.assertFalse(self.families(self.ph("113")))

    # S4 / S6: the chat link completes that chat's family and nothing else -------------------------------------
    def test_s04_chat_link_completes_the_same_family(self):
        row = self.chat_family(self.peer("104"))
        family = row.family_id
        self.assertEqual(family.registration_state, "preliminary")
        link = self.env["wahy.signup.link"]._wahy_for_conversation(row)
        before = self.env["wahy.family"].search_count([])
        free = self.slots(self.quran)
        signup = self.Signup.wahy_submit(self.payload([self.student("Zaid", 8, slot=free[0])], phone=""), link=link)
        self.assertEqual(signup.family_id, family)
        self.assertEqual(signup.source, "chat_link")
        self.assertEqual(self.env["wahy.family"].search_count([]), before, "no second family")
        self.assertEqual(family.registration_state, "verified")
        self.assertTrue(link.used_at)

    def test_s06_link_cannot_change_identity_or_touch_another_family(self):
        row = self.chat_family(self.peer("106"))
        family = row.family_id
        name, phone = family.name, family.phone
        other = self.env["wahy.family"].create({"name": "Family B", "phone": self.ph("199")})
        link = self.env["wahy.signup.link"]._wahy_for_conversation(row)
        self.Signup.wahy_submit(self.payload([self.student("Zaid", 8, callback=True)], phone=self.ph("199"),
                                             parent_name="New Name"), link=link)
        self.assertEqual((family.name, family.phone), (name, phone), "the link can't rename or renumber")
        self.assertFalse(other.child_ids)
        self.assertFalse(other.signup_ids)

    # S5 / S25: expired or used links open nothing; opening a link doesn't use it --------------------------------
    def test_s05_expired_or_unknown_link_is_empty(self):
        row = self.chat_family(self.peer("105"))
        link = self.env["wahy.signup.link"]._wahy_for_conversation(row)
        token = link.sudo().token
        link.sudo().expires_at = fields.Datetime.now() - timedelta(minutes=1)
        Link = self.env["wahy.signup.link"]
        self.assertFalse(Link._wahy_from_token(token))
        self.assertFalse(Link._wahy_from_token("not-a-token"))

    def test_s25_link_preview_does_not_use_it_and_it_works_once(self):
        row = self.chat_family(self.peer("125"))
        link = self.env["wahy.signup.link"]._wahy_for_conversation(row)
        token = link.sudo().token
        Link = self.env["wahy.signup.link"]
        self.assertEqual(Link._wahy_from_token(token), link)
        self.assertEqual(Link._wahy_from_token(token), link, "opening it twice (a link preview) keeps it")
        self.Signup.wahy_submit(self.payload([self.student("Zaid", 8, callback=True)], phone=""), link=link)
        self.assertFalse(Link._wahy_from_token(token), "used up after one successful form")

    # S7 / S21: a time taken meanwhile: nothing is saved --------------------------------------------------------
    def test_s07_time_taken_before_submit_saves_nothing(self):
        free = self.slots(self.quran, gender="female")
        self.book(self.female, fields.Datetime.to_datetime(free[0]["startsAt"]))
        with self.assertRaises(SignupError) as caught:
            self.Signup.wahy_submit(self.payload([self.student("Yusuf", 9, slot=free[0], pref="female")],
                                                 phone=self.ph("107")))
        self.assertEqual(caught.exception.code, "slot_taken")
        self.assertFalse(self.families(self.ph("107")))
        self.assertFalse(self.Signup.search([("phone", "=", self.ph("107"))]))

    def test_s21_two_families_same_time(self):
        free = self.slots(self.quran, gender="female")
        self.Signup.wahy_submit(self.payload([self.student("First", 9, slot=free[0], pref="female")],
                                             phone=self.ph("121")))
        with self.assertRaises(SignupError):
            self.Signup.wahy_submit(self.payload([self.student("Second", 9, slot=free[0], pref="female")],
                                                 phone=self.ph("122"), email="second.family@example.com"))
        self.assertFalse(self.families(self.ph("122")))

    def test_s21_database_refuses_a_second_hold_on_the_same_time(self):
        free = self.slots(self.quran, gender="female")
        signup = self.Signup.wahy_submit(self.payload([self.student("First", 9, slot=free[0], pref="female")],
                                                      phone=self.ph("131")))
        hold = signup.student_ids.request_id.hold_ids
        with self.assertRaises(Exception), self.env.cr.savepoint():
            self.env["wahy.trial.hold"].sudo().create({
                "teacher_id": hold.teacher_id.id, "starts_at": hold.starts_at, "ends_at": hold.ends_at,
                "request_id": hold.request_id.id, "expires_at": hold.expires_at})
            self.env.flush_all()

    # S8: a child under 13 needs the parent's consent ---------------------------------------------------------
    def test_s08_under_13_without_consent_is_refused(self):
        with self.assertRaises(SignupError) as caught:
            self.Signup.wahy_submit(self.payload([self.student("Small", 6, callback=True)],
                                                 phone=self.ph("108"), consent=False))
        self.assertEqual(caught.exception.code, "consent")
        self.assertFalse(self.families(self.ph("108")))

    def test_s08_teenager_under_18_needs_consent_too(self):
        with self.assertRaises(SignupError) as caught:
            self.Signup.wahy_submit(self.payload([self.student("Teen", 15, callback=True)],
                                                 phone=self.ph("119"), consent=False))
        self.assertEqual(caught.exception.code, "consent")
        signup = self.Signup.wahy_submit(self.payload([self.student("Grown", 19, callback=True)],
                                                      phone=self.ph("129"), consent=False))
        self.assertEqual(signup.family_id.registration_state, "verified", "no consent needed for an adult student")

    def test_s08_consent_saved_with_text_version_and_time(self):
        signup = self.Signup.wahy_submit(self.payload([self.student("Small", 6, callback=True)],
                                                      phone=self.ph("118"), marketing=False))
        self.assertTrue(signup.consent_given)
        self.assertTrue(signup.consent_text and signup.consent_version and signup.consent_at)
        self.assertFalse(signup.marketing_opt_in, "marketing consent is a separate choice")
        self.assertTrue(signup.family_id.marketing_opt_out)

    # S9 / S10 / S22: staff decide -----------------------------------------------------------------------------
    def test_s09_approval_books_then_confirms_by_email(self):
        free = self.slots(self.quran)
        signup = self.Signup.wahy_submit(self.payload([self.student("Yusuf", 9, slot=free[0])],
                                                      phone=self.ph("109")))
        request = signup.student_ids.request_id
        self.assertTrue(request.with_user(self.sales).action_approve())
        self.assertEqual(request.state, "booked")
        self.assertEqual(request.session_id.state, "booked")
        self.assertEqual(request.hold_ids.state, "booked")
        self.assertEqual(request.email_state, "queued")
        mails = self.env["mail.mail"].sudo().search([("email_to", "=", "sarah.carter@example.com"),
                                                     ("subject", "ilike", "confirmed")])
        self.assertTrue(mails)

    def test_s10_reject_books_nothing_and_frees_the_time(self):
        free = self.slots(self.quran)
        signup = self.Signup.wahy_submit(self.payload([self.student("Yusuf", 9, slot=free[0])],
                                                      phone=self.ph("110")))
        request = signup.student_ids.request_id
        request.with_user(self.sales).action_reject()
        self.assertEqual(request.state, "rejected")
        self.assertFalse(request.session_id)
        self.assertEqual(request.hold_ids.state, "released")
        self.assertIn(free[0]["startsAt"], [s["startsAt"] for s in self.slots(self.quran)
                                             if s["teacherId"] == free[0]["teacherId"]])

    def test_s22_two_staff_approve_the_same_request(self):
        free = self.slots(self.quran)
        signup = self.Signup.wahy_submit(self.payload([self.student("Yusuf", 9, slot=free[0])],
                                                      phone=self.ph("120")))
        request = signup.student_ids.request_id
        request.with_user(self.sales).action_approve()
        with self.assertRaises(UserError):
            request.action_approve()
        self.assertEqual(self.env["wahy.session"].search_count([("child_id", "=", request.child_id.id)]), 1)

    def test_form_requests_never_book_by_themselves(self):
        self.env["ir.config_parameter"].sudo().set_bool("wahy_ai.auto_booking", True)
        free = self.slots(self.quran)
        signup = self.Signup.wahy_submit(self.payload([self.student("Yusuf", 9, slot=free[0])],
                                                      phone=self.ph("140")))
        request = signup.student_ids.request_id
        self.assertEqual(request.state, "pending")
        with self.assertRaises(AccessError):
            request._wahy_book(auto=True)
        self.assertEqual(request.state, "pending")

    # S11: campaign source --------------------------------------------------------------------------------
    def test_s11_campaign_source_reaches_registration_and_request(self):
        free = self.slots(self.quran)
        signup = self.Signup.wahy_submit(self.payload([self.student("Yusuf", 9, slot=free[0])],
                                                      phone=self.ph("111"), utm_source="facebook",
                                                      utm_campaign="Adults Tajweed", fbclid="abc123"))
        self.assertTrue(signup.touchpoint_id)
        self.assertEqual(signup.touchpoint_id.family_id, signup.family_id)
        self.assertEqual(signup.touchpoint_id.utm_campaign, "Adults Tajweed")
        self.assertEqual(signup.student_ids.request_id.touchpoint_id, signup.touchpoint_id)

    # S12 / S23: too many forms, and double clicks ---------------------------------------------------------
    def test_s12_rate_limit(self):
        for _index in range(5):
            self.Signup.sudo().create({"parent_name": "Spam", "phone": self.ph("112"), "ip_hash": "abc",
                                       "state": "needs_review"})
        self.assertFalse(self.Signup._wahy_rate_ok("abc", self.ph("999")))
        self.assertFalse(self.Signup._wahy_rate_ok("other", self.ph("112")))
        self.assertTrue(self.Signup._wahy_rate_ok("other", self.ph("999")))

    def test_s23_double_submit_makes_one_registration(self):
        data = self.payload([self.student("Yusuf", 9, callback=True)], phone=self.ph("123"))
        first = self.Signup.wahy_submit(data)
        second = self.Signup.wahy_submit(dict(data))
        self.assertEqual(first, second)
        self.assertEqual(len(self.families(self.ph("123")).child_ids), 1)

    # S13 / S28: time zones ---------------------------------------------------------------------------------
    def test_s13_times_shown_in_family_zone_and_stored_in_utc(self):
        free = self.slots(self.quran, tz="America/Chicago")
        utc = fields.Datetime.to_datetime(free[0]["startsAt"])
        self.assertEqual(free[0]["label"], english_label(utc, "America/Chicago"))
        self.assertNotEqual(english_label(utc, "America/Chicago"), english_label(utc, "Africa/Cairo"))

    def test_s28_daylight_saving_gap_between_america_and_egypt(self):
        # A teacher free at 18:00 Cairo time. Chicago moves its clock on 14 March 2027, Cairo on 30 April 2027,
        # so the same Cairo hour is 10 AM in Chicago before the 14th and 11 AM after it.
        with freeze_time("2027-03-12 06:00:00"):
            teacher = self.teacher("DST teacher", "female", self.tajweed, start=18.0, end=18.5)
            found = self.slots(self.tajweed, gender="female", limit=20, per_teacher=20)
            by_day = {s["label"].split(",")[0]: s["label"] for s in found if s["teacherId"] == teacher.id}
            self.assertIn("10:00 AM", by_day["Friday 12 March"])
            self.assertIn("10:00 AM", by_day["Saturday 13 March"])
            self.assertIn("11:00 AM", by_day["Monday 15 March"])
            utc = fields.Datetime.to_datetime([s for s in found if "Monday 15 March" in s["label"]][0]["startsAt"])
            self.assertTrue(self.Finder.wahy_is_free(teacher, utc, subject=self.tajweed, gender="female"))

    # S14 / S32: the right teachers ---------------------------------------------------------------------
    def test_s14_female_teacher_preference(self):
        free = self.slots(self.quran, gender="female")
        self.assertTrue(free)
        self.assertEqual({s["teacherId"] for s in free}, {self.female.id})

    def test_s32_subject_and_weekly_limit(self):
        self.assertFalse([s for s in self.slots(self.tajweed) if s["teacherId"] == self.female.id],
                         "the female teacher doesn't teach tajweed")
        self.male.max_weekly_minutes = 30
        first = [s for s in self.slots(self.tajweed) if s["teacherId"] == self.male.id][0]
        start = fields.Datetime.to_datetime(first["startsAt"])
        self.book(self.male, start)
        week = _week_bounds(start, _zone(self.male.timezone))
        later = [fields.Datetime.to_datetime(s["startsAt"]) for s in self.slots(self.tajweed, per_teacher=20)
                 if s["teacherId"] == self.male.id]
        self.assertFalse([t for t in later if week[0] <= t < week[1]], "no room left under the weekly limit")
        self.assertFalse(self.Finder.wahy_is_free(self.male, start + timedelta(hours=1), subject=self.tajweed))

    # S15 / S31: who can send the link --------------------------------------------------------------------
    def test_s15_only_reception_and_sales_read_the_link(self):
        row = self.chat_family(self.peer("115"))
        reception = self.read_link(row, "reception")
        self.assertEqual(reception["status"], ctx.OK)
        self.assertIn("/join/t/", reception["value"]["url"])
        self.assertEqual(self.read_link(row, "sales")["status"], ctx.OK)
        self.assertEqual(self.read_link(row, "aftersales")["status"], ctx.DENIED)

    def test_s31_registered_family_adds_a_child(self):
        row = self.chat_family(self.peer("131"))
        family = row.family_id
        family.registration_state = "verified"
        self.env["wahy.child"].create({"name": "Older Sister", "family_id": family.id})
        self.assertEqual(self.read_link(row, "aftersales")["status"], ctx.DENIED)
        # The assistant can still send a link to a registered family: it only adds students.
        link_read = self.read_link(row, "sales")
        self.assertEqual(link_read["status"], ctx.OK)
        link = self.env["wahy.signup.link"]._wahy_for_conversation(row)
        free = self.slots(self.quran)
        self.Signup.wahy_submit(self.payload([self.student("New Baby", 5, slot=free[0])], phone=""), link=link)
        self.assertIn("New Baby", family.child_ids.mapped("name"))
        self.assertEqual(family.registration_state, "verified")
        # Staff can do the same from the family screen; the parent still has to agree for a child.
        family.with_user(self.sales).action_wahy_signup_draft()
        draft = self.Signup.search([("family_id", "=", family.id), ("state", "=", "draft")])
        draft.student_ids = [(0, 0, {"name": "Twin", "age": 5, "subject_id": self.quran.id})]
        draft.with_user(self.sales).action_wahy_staff_confirm()
        self.assertIn("Twin", family.child_ids.mapped("name"))
        self.assertEqual(family.registration_state, "pending", "a child added by staff waits for the parent")

    def test_staff_draft_invents_nothing(self):
        row = self.chat_family(self.peer("160"))
        family = row.family_id
        free = self.slots(self.quran)
        self.env["wahy.agent.booking.request"].sudo()._flow().create({
            "name": "chat", "conversation_id": row.id, "family_id": family.id, "student_name": "Laila",
            "teacher_id": free[0]["teacherId"], "starts_at": fields.Datetime.to_datetime(free[0]["startsAt"]),
            "state": "rejected"})
        family.with_user(self.sales).action_wahy_signup_draft()
        draft = self.Signup.search([("family_id", "=", family.id), ("state", "=", "draft")])
        self.assertEqual(draft.student_ids.mapped("name"), ["Laila"])
        self.assertFalse(draft.student_ids.age, "no made-up age")
        self.assertFalse(draft.student_ids.subject_id)
        with self.assertRaises(UserError):
            draft.with_user(self.sales).action_wahy_staff_confirm()

    def test_link_prefills_only_what_the_family_said_in_this_chat(self):
        row = self.chat_family(self.peer("161"))
        family = row.family_id
        self.env["wahy.child"].create({"name": "Saved Child", "family_id": family.id})
        free = self.slots(self.quran)
        self.env["wahy.agent.booking.request"].sudo()._flow().create({
            "name": "chat", "conversation_id": row.id, "family_id": family.id, "student_name": "Laila",
            "teacher_id": free[0]["teacherId"], "starts_at": fields.Datetime.to_datetime(free[0]["startsAt"]),
            "state": "rejected"})
        link = self.env["wahy.signup.link"]._wahy_for_conversation(row)
        self.assertEqual(link._wahy_prefill(), {"students": [{"name": "Laila"}]})

    # S16 / S30: staff drafts ----------------------------------------------------------------------------
    def test_s16_staff_draft_needs_the_parent_to_confirm(self):
        row = self.chat_family(self.peer("116"))
        family = row.family_id
        with self.assertRaises(AccessError):
            family.with_user(self.coordinator).action_wahy_signup_draft()
        family.with_user(self.sales).action_wahy_signup_draft()
        draft = self.Signup.search([("family_id", "=", family.id), ("state", "=", "draft")])
        self.assertEqual(draft.source, "staff")
        with self.assertRaises(UserError):
            draft.with_user(self.sales).write({"consent_given": True})
        draft.student_ids = [(0, 0, {"name": "Adam", "age": 9, "subject_id": self.quran.id})]
        draft.with_user(self.sales).action_wahy_staff_confirm()
        self.assertEqual(family.registration_state, "pending")
        self.assertFalse(draft.consent_given)
        self.assertIn("Adam", family.child_ids.mapped("name"))
        self.assertFalse(self.env["wahy.agent.booking.request"].search([("family_id", "=", family.id)]))

    def test_s30_form_replaces_an_open_staff_draft(self):
        row = self.chat_family(self.peer("130"))
        family = row.family_id
        family.with_user(self.sales).action_wahy_signup_draft()
        draft = self.Signup.search([("family_id", "=", family.id), ("state", "=", "draft")])
        link = self.env["wahy.signup.link"]._wahy_for_conversation(row)
        self.Signup.wahy_submit(self.payload([self.student("Adam", 9, callback=True)], phone=""), link=link)
        self.assertEqual(draft.state, "superseded")
        self.assertEqual(family.registration_state, "verified")

    # S17: closed -------------------------------------------------------------------------------------------
    def test_s17_closed_switch(self):
        self.env["ir.config_parameter"].sudo().set_bool("wahy_signup.closed", True)
        self.assertFalse(self.Signup._wahy_enabled())
        self.assertEqual(self.read_link(self.chat_family(self.peer("117")), "reception")["status"], ctx.EMPTY)

    # S20: a first WhatsApp message before any form -------------------------------------------------------
    def test_s20_first_message_makes_a_preliminary_family(self):
        row = self.chat_family(self.peer("220"))
        self.assertEqual(row.family_id.registration_state, "preliminary")
        self.assertEqual(self.read_link(row, "reception")["status"], ctx.OK)

    # S26: two children, different subjects and teachers ---------------------------------------------------
    def test_s26_two_children_different_subjects(self):
        quran = self.slots(self.quran, gender="female")
        tajweed = self.slots(self.tajweed)
        signup = self.Signup.wahy_submit(self.payload([
            self.student("Yusuf", 9, subject=self.quran, slot=quran[0], pref="female"),
            self.student("Maryam", 14, subject=self.tajweed, slot=tajweed[0])], phone=self.ph("126")))
        by_name = {line.name: line.request_id for line in signup.student_ids}
        self.assertEqual((by_name["Yusuf"].subject_id, by_name["Yusuf"].teacher_id), (self.quran, self.female))
        self.assertEqual((by_name["Maryam"].subject_id, by_name["Maryam"].teacher_id), (self.tajweed, self.male))

    # S27: no time suits them -----------------------------------------------------------------------------
    def test_s27_no_time_makes_a_call_back_task(self):
        signup = self.Signup.wahy_submit(self.payload([self.student("Yusuf", 9, callback=True)],
                                                      phone=self.ph("127")))
        line = signup.student_ids
        self.assertFalse(line.request_id)
        self.assertTrue(line.followup_id)
        self.assertEqual(line.followup_id.family_id, signup.family_id)

    # S29: the confirmation can't reach the family ---------------------------------------------------------
    def test_s29_confirmation_failure_keeps_the_booking_and_tells_staff(self):
        free = self.slots(self.quran)
        signup = self.Signup.wahy_submit(self.payload([self.student("Yusuf", 9, slot=free[0])],
                                                      phone=self.ph("129")))
        family = signup.family_id
        family.email = False
        request = signup.student_ids.request_id
        request.with_user(self.sales).action_approve()
        self.assertEqual(request.state, "booked")
        self.assertEqual(request.email_state, "missing")
        self.assertTrue(family.activity_ids.filtered(lambda a: "تأكيد" in (a.summary or "")))

    def test_email_failure_is_recorded_tells_staff_and_can_be_retried(self):
        free = self.slots(self.quran)
        signup = self.Signup.wahy_submit(self.payload([self.student("Yusuf", 9, slot=free[0])],
                                                      phone=self.ph("170")))
        request = signup.student_ids.request_id
        request.with_user(self.sales).action_approve()
        self.assertEqual(request.email_state, "queued", "waiting to be sent, not sent yet")
        Server = self.registry["ir.mail_server"]
        with patch.object(Server, "_connect__", side_effect=OSError("SMTP server down")):
            request.email_mail_id.send()
        self.env.cr.flush()  # the state is read right before commit
        self.assertEqual(request.email_state, "failed")
        self.assertIn("SMTP server down", request.email_note)
        self.assertTrue(signup.family_id.activity_ids.filtered(lambda a: "إيميل" in (a.summary or "")))
        first = request.email_mail_id
        request.with_user(self.sales).action_wahy_retry_email()
        self.assertEqual(request.email_state, "queued")
        self.assertNotEqual(request.email_mail_id, first)
        # Odoo marks a delivered mail as sent; the request follows it.
        request.email_mail_id.write({"state": "sent"})
        self.env.cr.flush()
        self.assertEqual(request.email_state, "sent")
        with self.assertRaises(UserError):
            request.with_user(self.sales).action_wahy_retry_email()

    # Held times: manual booking can't take them; when the hold runs out the request stays ----------------
    def test_hold_blocks_manual_booking_and_other_offers(self):
        free = self.slots(self.quran)
        self.Signup.wahy_submit(self.payload([self.student("Yusuf", 9, slot=free[0])], phone=self.ph("141")))
        teacher = self.env["wahy.teacher"].browse(free[0]["teacherId"])
        with self.assertRaises(ValidationError):
            self.book(teacher, fields.Datetime.to_datetime(free[0]["startsAt"]), name="Manual")
        self.assertNotIn(free[0]["startsAt"], [s["startsAt"] for s in self.slots(self.quran)
                                               if s["teacherId"] == teacher.id])

    def test_hold_expiry_keeps_the_request(self):
        free = self.slots(self.quran)
        signup = self.Signup.wahy_submit(self.payload([self.student("Yusuf", 9, slot=free[0])],
                                                      phone=self.ph("143")))
        request = signup.student_ids.request_id
        request.hold_ids.sudo().write({"expires_at": fields.Datetime.now() - timedelta(minutes=1)})
        self.env["wahy.trial.hold"]._cron_wahy_expire()
        self.assertEqual(request.state, "pending")
        self.assertEqual(request.hold_ids.state, "expired")
        self.assertTrue(request.with_user(self.sales).action_approve(), "the time is still free, so it books")

    # Smart availability matching ---------------------------------------------------------------------------
    def chicago_day(self, ahead=3):
        import pytz
        local = pytz.UTC.localize(fields.Datetime.now()).astimezone(pytz.timezone("America/Chicago"))
        return (local + timedelta(days=ahead)).date()

    def match(self, prefs, flexible=False, subject=None, gender=None, tz="America/Chicago"):
        from ..models.preferred import clean_prefs
        return self.Finder.wahy_match(lambda utc: english_label(utc, tz), clean_prefs(prefs), tz, flexible=flexible,
                                      subject=subject or self.quran, gender=gender)

    def test_match_puts_fitting_times_first_before_any_cut(self):
        from ..models.preferred import clean_prefs, fits
        day = str(self.chicago_day().weekday())
        prefs = [{"day": day, "from": "10:00", "to": "11:00"}]
        found = self.match(prefs)
        self.assertTrue(found["matched"])
        self.assertTrue(found["recommended"])
        for slot in found["recommended"]:
            self.assertTrue(fits(fields.Datetime.to_datetime(slot["startsAt"]), 30, clean_prefs(prefs),
                                 "America/Chicago"), slot)
        for slot in found["other"]:
            self.assertFalse(fits(fields.Datetime.to_datetime(slot["startsAt"]), 30, clean_prefs(prefs),
                                  "America/Chicago"), slot)
        # The plain list (one time per teacher a day) never reaches 10 AM Chicago; matching reads every time first.
        plain = self.slots(self.quran)
        self.assertFalse([s for s in plain if fits(fields.Datetime.to_datetime(s["startsAt"]), 30, clean_prefs(prefs),
                                                   "America/Chicago")])

    def test_match_several_ranges_on_one_day(self):
        day = str(self.chicago_day().weekday())
        found = self.match([{"day": day, "from": "09:00", "to": "09:30"}, {"day": day, "from": "11:00", "to": "11:30"}])
        times = {s["label"].split(", ")[1] for s in found["recommended"]}
        self.assertEqual(times, {"9:00 AM", "11:00 AM"})

    def test_match_in_the_parents_zone_across_daylight_saving(self):
        with freeze_time("2027-03-11 06:00:00"):
            teacher = self.teacher("Evening teacher", "female", self.tajweed, start=18.0, end=18.5)
            # 18:00 in Cairo is 10 AM in Chicago before 14 March and 11 AM after it.
            found = self.match([{"day": "4", "from": "10:00", "to": "10:30"},
                                {"day": "0", "from": "11:00", "to": "11:30"}], subject=self.tajweed, gender="female")
            labels = [s["label"] for s in found["recommended"] if s["teacherId"] == teacher.id]
            self.assertIn("Friday 12 March, 10:00 AM", labels)
            self.assertIn("Monday 15 March, 11:00 AM", labels)

    def test_no_fitting_time_offers_others(self):
        prefs = [{"day": str(d), "from": "16:00", "to": "17:00"} for d in range(7)]  # midnight in Cairo
        found = self.match(prefs)
        self.assertFalse(found["matched"])
        self.assertFalse(found["recommended"])
        self.assertTrue(found["other"])
        flexible = self.match([], flexible=True)
        self.assertTrue(flexible["recommended"], "flexible: every free time fits")

    def test_siblings_keep_their_own_preferred_times(self):
        free = self.slots(self.quran)
        signup = self.Signup.wahy_submit(self.payload([
            dict(self.student("Yusuf", 9, slot=free[0]), prefs=[{"day": "0", "from": "17:00", "to": "19:00"},
                                                                {"day": "0", "from": "18:30", "to": "20:00"},
                                                                {"day": "5", "from": "09:00", "to": "12:00"}]),
            dict(self.student("Maryam", 7, callback=True), flexible=True)], phone=self.ph("180")))
        yusuf = signup.student_ids.filtered(lambda l: l.name == "Yusuf").child_id
        maryam = signup.student_ids.filtered(lambda l: l.name == "Maryam").child_id
        rows = [(t.weekday, t.start_hour, t.end_hour, t.timezone) for t in yusuf.preferred_time_ids]
        self.assertEqual(rows, [("0", 17.0, 20.0, "America/Chicago"), ("5", 9.0, 12.0, "America/Chicago")],
                         "overlapping ranges on one day are joined")
        self.assertFalse(yusuf.preferred_flexible)
        self.assertTrue(maryam.preferred_flexible)
        self.assertFalse(maryam.preferred_time_ids)
        self.assertIn("Monday", signup.student_ids.filtered(lambda l: l.name == "Yusuf").preferred_times)

    def test_wrong_times_are_refused(self):
        with self.assertRaises(SignupError):
            self.Signup.wahy_submit(self.payload([dict(self.student("Yusuf", 9, callback=True),
                                                       prefs=[{"day": "0", "from": "19:00", "to": "17:00"}])],
                                                 phone=self.ph("181")))

    # A time or an explicit call request, for every student ----------------------------------------------
    def test_no_time_and_no_call_request_is_refused(self):
        student = dict(self.student("Yusuf", 9, callback=True), callback=False)
        with self.assertRaises(SignupError):
            self.Signup.wahy_submit(self.payload([student], phone=self.ph("190")))
        self.assertFalse(self.families(self.ph("190")))

    # Prefill from what the family wrote in the chat -----------------------------------------------------
    def test_analysis_keeps_only_what_the_message_says(self):
        msg = self.say(self.peer("191"), "Assalamu alaikum, I'm Sara Ahmed. My son Omar is ٨ and my email is "
                                         "Sara@Example.com")
        Analysis = self.env["wahy.agent.analysis"]
        kept = Analysis._wahy_declared({
            "parent_name": "Sara Ahmed", "email": "sara@example.com",
            "students": [{"name": "Omar", "age": 8}, {"name": "Ali", "age": 10}, {"name": "Omar", "age": 12}]}, msg)
        self.assertEqual(kept["parent_name"], "Sara Ahmed")
        self.assertEqual(kept["email"], "sara@example.com")
        self.assertEqual(kept["students"][0], {"name": "Omar", "age": 8}, "Arabic digits count")
        self.assertNotIn("Ali", [x["name"] for x in kept["students"]], "a name not in the message is dropped")
        self.assertNotIn("age", kept["students"][1], "an age not in the message is dropped")
        self.assertEqual(Analysis._wahy_declared({"parent_name": "Guess Name"}, msg), {})

    def test_a_number_is_not_an_age_unless_tied_to_the_child(self):
        Analysis = self.env["wahy.agent.analysis"]
        doubtful = [
            "Omar needs 3 classes a week, trial at 7 please",
            "Omar's sister is 8",
            "Omar is free at 7pm",
            "Omar and Ali are 8 and 10",
            "Omar is 7:30 ok",
        ]
        for i, text in enumerate(doubtful):
            msg = self.say(self.peer("19%d" % (5 + i)), text)
            age = 8 if "8" in text else 7
            kept = Analysis._wahy_declared({"students": [{"name": "Omar", "age": age}]}, msg)
            self.assertEqual(kept["students"][0], {"name": "Omar"}, "age must stay empty for: %s" % text)
        sure = self.say(self.peer("199"), "Assalamu alaikum, a 6 year old boy named Omar")
        kept = Analysis._wahy_declared({"students": [{"name": "Omar", "age": 6}]}, sure)
        self.assertEqual(kept["students"][0], {"name": "Omar", "age": 6})

    def test_link_prefills_what_the_family_wrote_and_nothing_saved(self):
        msg = self.say(self.peer("192"), "Hi, I'm Sara. My daughter Huda is 7. sara@example.com")
        family = msg.family_id
        family.email = "saved@example.com"
        self.env["wahy.child"].create({"name": "Saved Child", "family_id": family.id})
        analysis = msg.wahy_analysis_ids[:1]
        values = {"message_id": msg.id, "family_id": family.id, "declared": {
            "parent_name": "Sara", "email": "sara@example.com", "students": [{"name": "Huda", "age": 7}]}}
        Analysis = self.env["wahy.agent.analysis"].sudo().with_context(wahy_analysis_write=True)
        if analysis:
            analysis.with_context(wahy_analysis_write=True).sudo().write({"declared": values["declared"]})
        else:
            Analysis.create(values)
        link = self.env["wahy.signup.link"]._wahy_for_conversation(msg)
        prefill = link._wahy_prefill()
        self.assertEqual(prefill, {"parent_name": "Sara", "email": "sara@example.com",
                                   "students": [{"name": "Huda", "age": 7}]})
        self.assertNotIn("saved@example.com", str(prefill))
        self.assertNotIn("Saved Child", str(prefill))

    # The time zone chosen in the form is the one the confirmations use -----------------------------------
    def test_confirmations_use_the_zone_chosen_in_the_form(self):
        row = self.chat_family(self.peer("193"))
        family = row.family_id
        family.timezone = "Africa/Cairo"
        link = self.env["wahy.signup.link"]._wahy_for_conversation(row)
        free = self.slots(self.quran, tz="America/Chicago")
        signup = self.Signup.wahy_submit(self.payload([self.student("Yusuf", 9, slot=free[0])], phone="",
                                                      email="yusuf.parent@example.com"), link=link)
        request = signup.student_ids.request_id
        self.assertEqual(request.timezone, "America/Chicago")
        self.assertEqual(family.timezone, "Africa/Cairo", "the family file keeps its own zone")
        request.with_user(self.sales).action_approve()
        chicago = english_label(request.starts_at, "America/Chicago")
        self.assertNotEqual(chicago, english_label(request.starts_at, "Africa/Cairo"))
        self.assertIn(chicago, request.email_mail_id.body_html)
        whatsapp = self.env["wahy.conversation"].sudo().search([("inbox_plan", "=", f"booking:{request.id}")])
        self.assertTrue(whatsapp, "the chat was open, so WhatsApp gets the confirmation too")
        self.assertIn(chicago, whatsapp.body)

    # A close name goes to a person -------------------------------------------------------------------------
    def test_similar_child_name_goes_to_review(self):
        row = self.chat_family(self.peer("150"))
        family = row.family_id
        self.env["wahy.child"].create({"name": "Yusuf Ahmed", "family_id": family.id})
        link = self.env["wahy.signup.link"]._wahy_for_conversation(row)
        signup = self.Signup.wahy_submit(self.payload([self.student("Yusuf Carter", 9, callback=True)], phone=""),
                                         link=link)
        self.assertEqual(signup.state, "needs_review")
        self.assertEqual(len(family.child_ids), 1)


@tagged("post_install", "-at_install")
class TestSignupPage(HttpCase):
    def test_page_matches_each_students_own_times(self):
        """Through the real /join/slots route, the way the page calls it for each student."""
        import json
        self.env["ir.config_parameter"].sudo().set_bool("wahy_signup.closed", False)
        self.env["wahy.teacher"].search([]).write({"active": False})
        subject = self.env["wahy.subject"].create({"name": "Quran (page test)"})
        teacher = self.env["wahy.teacher"].create({"name": "Page teacher", "timezone": "Africa/Cairo",
                                                   "subject_ids": [(6, 0, subject.ids)]})
        for day in range(7):
            self.env["wahy.availability"].create({"teacher_id": teacher.id, "weekday": str(day),
                                                  "start_hour": 6.0, "end_hour": 23.0})
        page = self.url_open("/join")
        csrf = re.search(r'data-csrf="([^"]+)"', page.text).group(1)
        # The form script is served as written, outside the minified site bundle.
        self.assertIn("/wahy_signup/static/src/signup.js", page.text)
        script = self.url_open("/wahy_signup/static/src/signup.js").text
        self.assertIn('"wj-slot on"', script)
        self.assertIn('data-range="${i}|${j}|from" aria-label=', script)

        def ask(prefs):
            res = self.url_open("/join/slots", data={"csrf_token": csrf, "subject_id": subject.id, "pref": "any",
                                                     "tz": "America/Chicago", "prefs": json.dumps(prefs)})
            return res.json()
        days = [{"day": str(d), "from": "09:00", "to": "10:00"} for d in range(7)]
        evenings = [{"day": str(d), "from": "13:00", "to": "14:00"} for d in range(7)]
        morning, afternoon = ask(days), ask(evenings)
        self.assertTrue(morning["recommended"] and afternoon["recommended"])
        self.assertTrue(all(" 9:" in s["label"] for s in morning["recommended"]), morning["recommended"])
        self.assertTrue(all(" 1:" in s["label"] for s in afternoon["recommended"]), afternoon["recommended"])
        self.assertFalse({s["startsAt"] for s in morning["recommended"]} & {s["startsAt"] for s in afternoon["recommended"]})

    # S17 / S18 (server side): the page, the expired link page, the bot field and the closed page.
    def test_page_bot_field_expired_and_closed(self):
        self.env["ir.config_parameter"].sudo().set_bool("wahy_signup.closed", False)
        page = self.url_open("/join")
        self.assertEqual(page.status_code, 200)
        self.assertIn('id="wahy-join"', page.text)
        self.assertIn('name="viewport"', page.text)
        csrf = re.search(r'data-csrf="([^"]+)"', page.text).group(1)
        before = self.env["wahy.signup"].sudo().search_count([])
        res = self.url_open("/join/submit", data={"csrf_token": csrf, "payload": "{}", "website_url": "spam"})
        self.assertEqual(res.json()["status"], "ok", "a bot is answered as if it worked")
        self.assertEqual(self.env["wahy.signup"].sudo().search_count([]), before, "and nothing is saved")
        expired = self.url_open("/join/t/not-a-real-token")
        self.assertEqual(expired.status_code, 200)
        self.assertIn("&#34;expired&#34;: true", expired.text)
        self.env["ir.config_parameter"].sudo().set_bool("wahy_signup.closed", True)
        self.assertIn("Registration is closed", self.url_open("/join").text)
