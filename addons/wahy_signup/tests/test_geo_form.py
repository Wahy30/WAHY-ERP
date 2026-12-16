"""Acceptance list of version 20.0.1.1.0 (Ahmed, Dec 16): the form reads its countries, states, dialing codes,
time zones and choices from Odoo, and saves each answer where the system keeps it. G01-G30 follow his table.
Items 20, 25 (screen), 26, 27 and 29 run in a real browser in test_browser.py."""
import json
import re
from datetime import datetime

from odoo.tests import HttpCase, TransactionCase, tagged

from odoo.addons.wahy_inbox_agents.models.booking_request import english_label

from .test_signup import SignupCase
from ..models.signup import SignupError


@tagged("post_install", "-at_install")
class TestGeoForm(SignupCase):

    def geo(self, country, state=None, device=None):
        Zone = self.env["wahy.state.timezone"]
        found = Zone.wahy_zones_for(country, state)
        return found, Zone.wahy_pick_zone(country, state, device)

    def st(self, code, country="base.us"):
        return self.env["res.country.state"].search([("country_id", "=", self.env.ref(country).id),
                                                     ("code", "=", code)])

    # G01: the United States first, and the default is a setting ---------------------------------------------
    def test_g01_default_country_is_a_setting(self):
        self.env["ir.config_parameter"].sudo().set_str("wahy_signup.default_country_id", "")
        self.assertEqual(self.Signup._wahy_form_choices()["defaultCountry"], self.us.id)
        egypt = self.env.ref("base.eg")
        self.env["ir.config_parameter"].sudo().set_str("wahy_signup.default_country_id", str(egypt.id))
        self.assertEqual(self.Signup._wahy_form_choices()["defaultCountry"], egypt.id)
        choices = self.Signup._wahy_form_choices()
        us = next(c for c in choices["countries"] if c["id"] == self.us.id)
        self.assertEqual((us["dial"], us["code"], us["stateLabel"]), (1, "US", "State"))
        self.assertTrue(us["flag"].endswith(".png"))
        self.assertEqual(len(choices["countries"]), self.env["res.country"].search_count([]))

    # G02: every US state, DC and the territories the system holds -------------------------------------------
    def test_g02_us_states_and_territories(self):
        states = self.env["res.country.state"].search([("country_id", "=", self.us.id)])
        codes = set(states.mapped("code"))
        self.assertTrue({"NY", "CA", "TX", "DC", "PR", "GU", "VI", "AS", "MP"} <= codes)
        self.assertGreaterEqual(len(states), 59)

    # G03-G08: the zone each state suggests ---------------------------------------------------------------------
    def test_g03_g08_state_zones(self):
        cases = {"NY": ("America/New_York", "Eastern Time"), "CA": ("America/Los_Angeles", "Pacific Time"),
                 "HI": ("Pacific/Honolulu", "Hawaii")}
        for code, (zone, name) in cases.items():
            found, (pick, why) = self.geo(self.us, self.st(code))
            self.assertEqual((pick, why), (zone, "state"), code)
            self.assertIn(name, found["zones"][0]["name"])
        found, (pick, why) = self.geo(self.us, self.st("TX"), "Etc/UTC")
        self.assertEqual({z["id"] for z in found["zones"]}, {"America/Chicago", "America/Denver"})
        self.assertEqual((pick, why), ("America/Chicago", "state_many"), "Texas asks the parent to check")
        self.assertEqual(self.geo(self.us, self.st("TX"), "America/Denver")[1], ("America/Denver", "device"))
        found, _pick = self.geo(self.us, self.st("AZ"))
        phoenix = next(z for z in found["zones"] if z["id"] == "America/Phoenix")
        self.assertIn("no daylight saving", phoenix["name"])
        self.assertIn("America/Denver", [z["id"] for z in found["zones"]], "the Navajo Nation keeps daylight saving")
        found, _pick = self.geo(self.us, self.st("AK"))
        self.assertTrue({"America/Anchorage", "America/Adak"} <= {z["id"] for z in found["zones"]})

    # G09: Canada, Egypt and Saudi Arabia --------------------------------------------------------------------------
    def test_g09_other_countries(self):
        for xmlid, zone in (("base.eg", "Africa/Cairo"), ("base.sa", "Asia/Riyadh")):
            country = self.env.ref(xmlid)
            found, (pick, why) = self.geo(country)
            self.assertEqual((pick, why), (zone, "country"))
            self.assertTrue(country.state_ids, xmlid)
        canada = self.env.ref("base.ca")
        found, (pick, why) = self.geo(canada, None, "America/Toronto")
        self.assertEqual(pick, "America/Toronto")
        self.assertGreater(len(found["zones"]), 3)
        self.assertEqual(self.env.ref("base.eg").wahy_state_label, "Governorate")

    # G10: a country without states needs none -----------------------------------------------------------------------
    def test_g10_country_without_states(self):
        country = self.env["res.country"].create({"name": "Testland", "code": "XQ", "phone_code": 999})
        payload = self.payload([self.student(callback=True)], phone=self.ph("301"),
                               country_id=country.id, state_id=False, timezone="Africa/Cairo")
        clean = self.Signup._wahy_clean_payload(payload)
        self.assertEqual((clean["country_id"], clean["state_id"]), (country.id, False))
        # A country that requires states (the US) does need one.
        with self.assertRaises(SignupError) as err:
            self.Signup._wahy_clean_payload(self.payload([self.student(callback=True)], state_id=False))
        self.assertEqual(err.exception.code, "state")
        # And a state from another country is refused on the server.
        with self.assertRaises(SignupError):
            self.Signup._wahy_clean_payload(self.payload([self.student(callback=True)],
                                                         state_id=self.st("QC", "base.ca").id))

    # G11: a family in the US with an Egyptian WhatsApp number -------------------------------------------------------
    def test_g11_us_family_with_egyptian_number(self):
        number = f"+2010{self.run_code}0011"
        signup = self.Signup.wahy_submit(self.payload([self.student(callback=True)], phone=number,
                                                      phone_country_id=self.env.ref("base.eg").id))
        self.assertEqual(signup.phone, number)
        self.assertEqual(signup.phone_country_id, self.env.ref("base.eg"))
        self.assertEqual(signup.family_id.partner_id.country_id, self.us, "where they live stays the US")

    # G12: a pasted international number, with spaces, brackets and dashes --------------------------------------------
    def test_g12_pasted_and_formatted_numbers(self):
        egypt = self.env.ref("base.eg")
        for typed in ("+20 100 123 4567", "0020-100-123-4567", "(+20) 1001234567"):
            self.assertEqual(self.Signup.wahy_parse_phone(typed, self.us), ("+201001234567", egypt), typed)
        self.assertEqual(self.Signup.wahy_parse_phone("(312) 555-0187", self.us)[0], "+13125550187")
        self.assertEqual(self.Signup.wahy_parse_phone("312.555.0187", self.us)[0], "+13125550187")
        # No area code is forced by the state: a New York family may keep a Chicago number.
        clean = self.Signup._wahy_clean_payload(self.payload([self.student(callback=True)], state_id=self.st("NY").id))
        self.assertTrue(clean["phone"].startswith("+1312"))
        for bad in ("12", "+1 555", "abc"):
            with self.assertRaises(SignupError):
                self.Signup.wahy_parse_phone(bad, self.us)

    # G13: the same number written differently makes one family -----------------------------------------------------
    def test_g13_same_number_other_formats_one_family(self):
        number = self.ph("302")
        first = self.Signup.wahy_submit(self.payload([self.student(callback=True)], phone=number))
        national = number[2:]
        spaced = f"({national[:3]}) {national[3:6]}-{national[6:]}"
        second = self.Signup.wahy_submit(self.payload([self.student("Maryam", 7, callback=True)], phone=spaced))
        third = self.Signup.wahy_submit(self.payload([self.student("Ali", 6, callback=True)], phone="00" + number[1:],
                                                     phone_country_id=False))
        self.assertEqual(len(self.families(number)), 1)
        self.assertEqual(second.family_id | third.family_id, first.family_id)
        self.assertEqual({second.state, third.state}, {"needs_review"}, "the public page can't add to a family")

    # G14-G15: states and their zones are managed in Odoo -------------------------------------------------------------
    def test_g14_g15_states_and_zones_from_odoo(self):
        state = self.env["res.country.state"].create({"name": "Test Territory", "code": "TT", "country_id": self.us.id})
        _found, (pick, why) = self.geo(self.us, state)
        self.assertEqual(pick, False, "no link yet: the parent chooses from the country's zones")
        link = self.env["wahy.state.timezone"].create({"state_id": state.id, "tz": "America/Chicago"})
        self.assertEqual(self.geo(self.us, state)[1], ("America/Chicago", "state"))
        link.tz = "America/Denver"
        self.assertEqual(self.geo(self.us, state)[1], ("America/Denver", "state"))
        link.active = False
        self.assertEqual(self.geo(self.us, state)[1][0], False)

    # G16-G17: subjects offered on the form are switched in Odoo -------------------------------------------------------
    def test_g16_g17_subjects_from_odoo(self):
        new = self.env["wahy.subject"].create({"name": "Arabic (form test)"})
        self.assertIn(new.id, [s["id"] for s in self.Signup._wahy_form_choices()["subjects"]])
        new.wahy_signup_visible = False
        self.assertNotIn(new.id, [s["id"] for s in self.Signup._wahy_form_choices()["subjects"]])
        with self.assertRaises(SignupError):
            self.Signup._wahy_clean_payload(self.payload([self.student(subject=new, callback=True)]))
        new.write({"wahy_signup_visible": True, "active": False})
        self.assertNotIn(new.id, [s["id"] for s in self.Signup._wahy_form_choices()["subjects"]])
        # Reading levels, sources and lessons a week come from Odoo too.
        level = self.env["wahy.reading.level"].create({"name": "Test level", "code": "test_lvl"})
        self.assertIn(level.id, [x["id"] for x in self.Signup._wahy_form_choices()["levels"]])
        level.active = False
        self.assertNotIn(level.id, [x["id"] for x in self.Signup._wahy_form_choices()["levels"]])

    # G18: changing the zone moves every time shown ------------------------------------------------------------------
    def test_g18_zone_change_moves_times(self):
        free = self.slots(self.quran, tz="America/Chicago")
        utc = datetime.fromisoformat(free[0]["startsAt"].replace("T", " ")[:19])
        self.assertNotEqual(english_label(utc, "America/Chicago"), english_label(utc, "America/Los_Angeles"))
        with self.assertRaises(SignupError) as err:
            self.Signup._wahy_clean_payload(self.payload([self.student(callback=True)], timezone="Mars/Olympus"))
        self.assertEqual(err.exception.code, "timezone", "no silent fall back to a default zone")

    # G19: daylight saving starts on different days in the US and Egypt ------------------------------------------------
    def test_g19_daylight_saving_gap(self):
        # 2027: Houston moves its clocks on 14 March, Cairo on 30 April.
        cases = [(datetime(2027, 3, 10, 22), "Wednesday 10 March, 4:00 PM", "Thursday 11 March, 12:00 AM"),
                 (datetime(2027, 3, 20, 22), "Saturday 20 March, 5:00 PM", "Sunday 21 March, 12:00 AM"),
                 (datetime(2027, 5, 5, 22), "Wednesday 5 May, 5:00 PM", "Thursday 6 May, 1:00 AM")]
        for utc, houston, cairo in cases:
            self.assertEqual(english_label(utc, "America/Chicago"), houston)
            self.assertEqual(english_label(utc, "Africa/Cairo"), cairo)

    # G21-G23: where a new and an existing family's answers go ---------------------------------------------------------
    def test_g23_new_family_saved_in_the_right_records(self):
        texas = self.st("TX")
        signup = self.Signup.wahy_submit(self.payload([self.student(callback=True)], phone=self.ph("303"),
                                                      state_id=texas.id))
        family = signup.family_id
        partner = family.partner_id
        self.assertEqual((partner.country_id, partner.state_id, partner.tz), (self.us, texas, "America/Chicago"))
        self.assertEqual((partner.phone, family.respondio_phone), (self.ph("303"), self.ph("303")))
        self.assertEqual(family.timezone, "America/Chicago", "the family's zone is the partner's own field")
        self.assertEqual(signup.heard_source_id, self.facebook)
        self.assertEqual(signup.student_ids.level_id, self.reads_help)

    def test_g22_existing_family_only_fills_gaps(self):
        family = self.env["wahy.family"].create({"name": "Known Family", "phone": self.ph("304"),
                                                 "timezone": "America/New_York", "country_id": self.us.id})
        signup = self.Signup.wahy_submit(self.payload([self.student(callback=True)], phone=self.ph("304"),
                                                      timezone="America/Chicago"))
        self.assertEqual(signup.state, "needs_review")
        self.assertEqual(family.timezone, "America/New_York", "the public page changes nothing on a known family")
        self.assertEqual(family.name, "Known Family")

    # G25: a time and a call request can't both be sent --------------------------------------------------------------
    def test_g25_slot_and_callback_together_refused(self):
        free = self.slots(self.quran)
        row = self.student(slot=free[0])
        row["callback"] = True
        with self.assertRaises(SignupError):
            self.Signup._wahy_clean_payload(self.payload([row]))

    # G28: an update keeps what admins changed -------------------------------------------------------------------------
    def test_g28_update_keeps_admin_changes(self):
        Data = self.env["ir.model.data"]
        for xmlid in ("wahy_geo.us_44_chicago", "wahy_signup.level_reads_help", "wahy_signup.source_other"):
            module, name = xmlid.split(".")
            self.assertTrue(Data.search([("module", "=", module), ("name", "=", name)]).noupdate, xmlid)
        from odoo.addons.wahy_geo import post_init_hook as geo_hook
        from odoo.addons.wahy_signup import seed_form_sources
        egypt = self.env.ref("base.eg")
        egypt.wahy_state_label = "Muhafaza"
        geo_hook(self.env)
        self.assertEqual(egypt.wahy_state_label, "Muhafaza")
        self.facebook.wahy_signup_sequence = 99
        seed_form_sources(self.env)
        self.assertEqual(self.facebook.wahy_signup_sequence, 99)


@tagged("post_install", "-at_install")
class TestGeoRoutes(HttpCase):
    def test_form_error_reply_is_json(self):
        """Ahmed's phone test, Dec 16: a form error came back as a server error ('Something went wrong')."""
        page = self.url_open("/join")
        csrf = re.search(r'data-csrf="([^"]+)"', page.text).group(1)
        payload = json.dumps({"parent_name": "Sarah", "email": "bad-email", "students": []})
        res = self.url_open("/join/submit", data={"csrf_token": csrf, "payload": payload})
        self.assertEqual(res.status_code, 422)
        self.assertEqual(res.json()["status"], "invalid")
        self.assertTrue(res.json()["message"])

    """The public routes the page calls: only reference data, checked on the server."""

    def test_geo_and_phone_routes(self):
        self.env["ir.config_parameter"].sudo().set_bool("wahy_signup.closed", False)
        page = self.url_open("/join")
        csrf = re.search(r'data-csrf="([^"]+)"', page.text).group(1)
        config = json.loads(re.search(r'data-config="([^"]+)"', page.text).group(1).replace("&#34;", '"')
                            .replace("&quot;", '"').replace("&amp;", "&"))
        self.assertIn("countries", config)
        self.assertNotIn("families", json.dumps(config))
        us = self.env.ref("base.us")
        texas = self.env["res.country.state"].search([("country_id", "=", us.id), ("code", "=", "TX")])
        res = self.url_open("/join/geo", data={"csrf_token": csrf, "country_id": us.id, "state_id": texas.id,
                                               "device": "America/Denver"}).json()
        self.assertEqual((res["pick"], res["why"], res["stateLabel"]), ("America/Denver", "device", "State"))
        self.assertTrue(res["stateRequired"])
        self.assertEqual(set(res), {"status", "states", "stateLabel", "stateRequired", "scope", "zones", "pick", "why"})
        res = self.url_open("/join/phone", data={"csrf_token": csrf, "phone": "+20 100 123 4567"}).json()
        self.assertEqual((res["status"], res["e164"]), ("ok", "+201001234567"))
        res = self.url_open("/join/phone", data={"csrf_token": csrf, "phone": "123",
                                                 "phone_country_id": us.id}).json()
        self.assertEqual(res["status"], "invalid")
        # The page script has no country or dialing code list of its own.
        script = self.url_open("/wahy_signup/static/src/signup.js").text
        self.assertNotIn('"+44", "+61"', script)
        self.assertNotIn("[1, 2, 3, 4, 5].map", script)
        self.assertIn("signup.js?v=20.0.1.3.0", page.text)


@tagged("post_install", "-at_install")
class TestSubjectFollowUps(SignupCase):
    """Ahmed, Dec 16: Level and the memorised question follow the chosen subject; teacher choices read in English."""

    def test_level_and_memorised_follow_the_subject(self):
        other = self.env["wahy.subject"].create({"name": "Follow-up Arabic " + self.run_code})
        only_other = self.env["wahy.reading.level"].create(
            {"name": "Knows the alphabet " + self.run_code, "code": "fu_" + self.run_code,
             "subject_ids": [(6, 0, other.ids)]})
        self.quran.write({"wahy_signup_memorized_label": "Already memorised (optional)",
                            "wahy_signup_memorized_hint": "e.g. Juz Amma"})
        other.wahy_signup_memorized_label = False
        choices = self.Signup._wahy_form_choices()
        level_row = next(lv for lv in choices["levels"] if lv["id"] == only_other.id)
        self.assertEqual(level_row["subjects"], other.ids)
        subject_row = next(s for s in choices["subjects"] if s["id"] == self.quran.id)
        self.assertEqual((subject_row["memorized"], subject_row["memorizedHint"]),
                         ("Already memorised (optional)", "e.g. Juz Amma"))
        self.assertEqual(next(s for s in choices["subjects"] if s["id"] == other.id)["memorized"], "")
        # A level meant for another subject is not saved; a fitting one is.
        row = self.student(callback=True)
        row.update(level=only_other.id, memorized="Juz Amma")
        signup = self.Signup.wahy_submit(self.payload([row], phone=self.ph("161"), email="fu161@example.com"))
        self.assertFalse(signup.student_ids.level_id)
        self.assertEqual(signup.student_ids.memorized, "Juz Amma")
        row = self.student(subject=other, callback=True)
        row.update(level=only_other.id, memorized="Juz Amma")
        signup = self.Signup.wahy_submit(self.payload([row], phone=self.ph("162"), email="fu162@example.com"))
        self.assertEqual(signup.student_ids.level_id, only_other)
        self.assertFalse(signup.student_ids.memorized)

    def test_teacher_choices_read_in_english(self):
        Signup = self.Signup.with_context(lang="ar_001")
        labels = dict((p["id"], p["name"]) for p in Signup._wahy_form_choices()["prefs"])
        for key, label in labels.items():
            self.assertTrue(label.isascii(), label)

    def test_known_email_goes_to_review_not_an_error(self):
        """Ahmed's phone test, Dec 16: a new number with an email a family already has failed with an error."""
        known = self.env["wahy.family"].create({"name": "Known by email " + self.run_code,
                                                "email": f"known{self.run_code}@example.com"})
        signup = self.Signup.wahy_submit(self.payload([self.student(callback=True)], phone=self.ph("163"),
                                                      email=f"Known{self.run_code}@example.com"))
        self.assertEqual(signup.state, "needs_review")
        self.assertEqual(signup.family_id, known)
        self.assertFalse(self.families(self.ph("163")))
