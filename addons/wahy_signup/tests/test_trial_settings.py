from datetime import timedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.wahy_inbox_agents.models.booking_request import english_label

from ..models.trial_settings import (PARAM_TRIAL_DAYS, PARAM_TRIAL_MINUTES, PARAM_TRIAL_NOTICE, PARAM_TRIAL_OTHER,
                                     PARAM_TRIAL_PER_DAY, PARAM_TRIAL_RECOMMENDED, trial_setting)
from .test_signup import SignupCase


@tagged("post_install", "-at_install")
class TestTrialSettings(SignupCase):
    def set(self, key, value):
        self.env["ir.config_parameter"].sudo().set_str(key, str(value))

    def match(self):
        tz = "America/Chicago"
        return self.Finder.wahy_match(lambda utc: english_label(utc, tz), [], tz, flexible=True, subject=self.quran)

    def test_defaults_are_the_old_numbers(self):
        for key, value in ((PARAM_TRIAL_MINUTES, 30), (PARAM_TRIAL_NOTICE, 3), (PARAM_TRIAL_DAYS, 10),
                           (PARAM_TRIAL_RECOMMENDED, 8), (PARAM_TRIAL_OTHER, 6), (PARAM_TRIAL_PER_DAY, 2)):
            self.env["ir.config_parameter"].sudo().set_str(key, "")
            self.assertEqual(trial_setting(self.env, key), value)
        self.set(PARAM_TRIAL_MINUTES, 999)
        self.assertEqual(trial_setting(self.env, PARAM_TRIAL_MINUTES), 30, "out of range falls back")

    def test_trial_length_changes_the_offered_times_and_the_request(self):
        self.set(PARAM_TRIAL_MINUTES, 45)
        free = self.Finder.wahy_find(lambda utc: str(utc), limit=0, days=3, subject=self.quran, every=True)
        minutes = {fields.Datetime.to_datetime(s["startsAt"]).minute for s in free}
        self.assertTrue(minutes - {0, 30}, "45-minute steps give times like :15 and :45")
        signup = self.Signup.wahy_submit(self.payload([self.student("Yusuf", 9, slot=free[0])], phone=self.ph("301")))
        request = signup.student_ids.request_id
        self.assertEqual(request.minutes, 45)
        self.assertEqual(request.hold_ids.ends_at - request.hold_ids.starts_at, timedelta(minutes=45))

    def test_minimum_notice_moves_the_first_time(self):
        self.set(PARAM_TRIAL_NOTICE, 48)
        now = fields.Datetime.now()
        free = self.Finder.wahy_find(lambda utc: str(utc), limit=0, days=5, subject=self.quran, every=True)
        self.assertTrue(free)
        self.assertTrue(all(fields.Datetime.to_datetime(s["startsAt"]) >= now + timedelta(hours=48) for s in free))

    def test_form_counts_follow_settings(self):
        self.set(PARAM_TRIAL_RECOMMENDED, 3)
        self.set(PARAM_TRIAL_PER_DAY, 1)
        self.set(PARAM_TRIAL_DAYS, 4)
        found = self.match()
        self.assertEqual(len(found["recommended"]), 3)
        import pytz
        days = [pytz.UTC.localize(fields.Datetime.to_datetime(s["startsAt"])).astimezone(
            pytz.timezone("America/Chicago")).date() for s in found["recommended"]]
        self.assertEqual(len(days), len(set(days)), "one time a day")
        last = max(fields.Datetime.to_datetime(s["startsAt"]) for s in found["recommended"])
        self.assertLess(last, fields.Datetime.now() + timedelta(days=5))

    def test_chat_offers_the_same_length(self):
        self.set(PARAM_TRIAL_MINUTES, 45)
        conv = self.chat_family("201550001111")
        slots = conv._wahy_trial_slots(limit=20)
        self.assertTrue(slots)
        form = {(s["teacherId"], s["startsAt"]) for s in self.Finder.wahy_find(
            lambda utc: str(utc), limit=0, days=7, every=True)}
        self.assertTrue(all((s["teacherId"], s["startsAt"]) in form for s in slots))
        self.assertEqual(self.env["wahy.agent.booking.request"].default_get(["minutes"])["minutes"], 45)

    def test_settings_screen_refuses_numbers_out_of_range(self):
        with self.assertRaises(ValidationError):
            self.env["res.config.settings"].create({"wahy_trial_minutes": 5})
        settings = self.env["res.config.settings"].create({"wahy_trial_minutes": 45, "wahy_trial_days": 14})
        settings.execute()
        self.assertEqual(trial_setting(self.env, PARAM_TRIAL_MINUTES), 45)
        self.assertEqual(trial_setting(self.env, PARAM_TRIAL_DAYS), 14)

    def test_settings_numbers_have_their_names(self):
        arch = self.env["res.config.settings"].get_views([(False, "form")])["views"]["form"]["arch"]
        arch = arch.decode() if isinstance(arch, bytes) else str(arch)
        for name in ("wahy_trial_minutes", "wahy_trial_notice_hours", "wahy_trial_days", "wahy_trial_recommended",
                     "wahy_trial_other", "wahy_trial_per_day", "wahy_signup_link_days", "wahy_signup_rate_limit",
                     "wahy_signup_hold_hours", "wahy_signup_max_students", "wahy_signup_consent_age"):
            self.assertIn('for="%s"' % name, arch, name)


    def test_form_knows_each_countrys_whatsapp_length(self):
        from ..models.signup import phone_lengths
        self.assertEqual(phone_lengths("US"), (10, "1"))
        self.assertEqual(phone_lengths("EG"), (10, "0"))
        self.assertEqual(phone_lengths("SA"), (9, "0"))
        self.assertEqual(phone_lengths("ZZ"), (0, ""))
        countries = {c["code"]: c for c in self.Signup._wahy_form_choices()["countries"]}
        self.assertEqual(countries["US"]["phoneMax"], 10)
        self.assertEqual(countries["EG"]["trunk"], "0")
