"""Browser tests: a parent's whole journey through /join in a real Chrome, on a desktop and on a 360px phone screen,
using the files the site actually serves. Pictures of each step are saved in the test screenshots folder
(acceptance items 20, 25, 26, 27 and 29 of the Dec 16 plan)."""
import re
from unittest.mock import patch

import pytz

from odoo import fields
from odoo.tests import HttpCase, tagged
from odoo.tests.common import ChromeBrowser

PHONE = "+201001234567"


def _with_pictures():
    """Save a picture whenever the tour logs 'wahy-shot:<name>'."""
    original = ChromeBrowser._handle_console

    def handle(browser, type, args=None, stackTrace=None, **kw):  # pylint: disable=redefined-builtin
        if args:
            try:
                first = str(browser._from_remoteobject(args[0]))
            except Exception:  # noqa: BLE001
                first = ""
            if first.startswith("wahy-shot:"):
                name = re.sub(r"\W", "_", first.split(":", 1)[1])[:40]
                browser.take_screenshot(prefix=f"wahy_{name}_")
        return original(browser, type, args=args, stackTrace=stackTrace, **kw)
    return patch.object(ChromeBrowser, "_handle_console", handle)


@tagged("post_install", "-at_install", "wahy_browser")
class TestSignupBrowser(HttpCase):

    def setUp(self):
        super().setUp()
        params = self.env["ir.config_parameter"].sudo()
        params.set_bool("wahy_signup.closed", False)
        params.set_int("wahy_signup.rate_limit", 50)
        params.set_bool("wahy_ai.auto_booking", False)
        params.set_str("wahy_signup.default_country_id", str(self.env.ref("base.us").id))
        self.env.ref("utm.utm_source_facebook").wahy_signup_visible = True
        Family = self.env["wahy.family"].with_context(active_test=False)
        self.assertFalse(Family.search([("respondio_phone", "=", PHONE)]), "the test number must be new")
        self.env["wahy.teacher"].search([]).write({"active": False})
        self.subject = self.env["wahy.subject"].create({"name": "Quran (tour)", "wahy_signup_visible": True})
        for name, gender in (("Ustadha Tour", "female"), ("Sheikh Tour", "male")):
            teacher = self.env["wahy.teacher"].create({"name": name, "timezone": "Africa/Cairo", "gender": gender,
                                                       "subject_ids": [(6, 0, self.subject.ids)]})
            for day in range(7):
                self.env["wahy.availability"].create({"teacher_id": teacher.id, "weekday": str(day),
                                                      "start_hour": 0.0, "end_hour": 24.0})

    def _journey(self):
        with _with_pictures():
            self.start_tour("/join", "wahy_signup_journey", timeout=240)
        signup = self.env["wahy.signup"].sudo().search([("email", "=", "tour.parent@example.com")],
                                                       order="id desc", limit=1)
        self.assertTrue(signup)
        us, texas = self.env.ref("base.us"), self.env["res.country.state"].search(
            [("country_id.code", "=", "US"), ("code", "=", "TX")])
        # Each answer lands in the record that owns it.
        self.assertEqual(signup.state, "verified")
        self.assertEqual((signup.country_id, signup.state_id), (us, texas))
        self.assertEqual(signup.phone, PHONE)
        self.assertEqual(signup.phone_country_id, self.env.ref("base.eg"), "a US family with an Egyptian number")
        self.assertEqual(signup.timezone, "America/Chicago")
        self.assertEqual(signup.heard_source_id, self.env.ref("utm.utm_source_facebook"))
        partner = signup.family_id.partner_id
        self.assertEqual((partner.country_id, partner.state_id, partner.tz), (us, texas, "America/Chicago"))
        self.assertEqual(signup.family_id.respondio_phone, PHONE)
        # Two children, each with their own preferred times and their own trial on their own day.
        lines = signup.student_ids.sorted("id")
        self.assertEqual(lines.mapped("name"), ["Omar Tour", "Huda Tour"])
        zone = pytz.timezone("America/Chicago")
        for line, day, hours in ((lines[0], "0", (16, 19)), (lines[1], "2", (9, 12))):
            self.assertTrue(line.request_id, "a trial request waiting for staff approval")
            local = pytz.UTC.localize(fields.Datetime.to_datetime(line.request_id.starts_at)).astimezone(zone)
            self.assertEqual(str(local.weekday()), day)
            self.assertTrue(hours[0] <= local.hour < hours[1], local)
            times = self.env["wahy.preferred.time"].sudo().search([("signup_student_id", "=", line.id)])
            self.assertEqual(times.mapped("weekday"), [day])
            self.assertEqual(set(times.mapped("timezone")), {"America/Chicago"})

    def test_journey_desktop(self):
        self.browser_size = "1366x900"
        self._journey()

    def test_journey_phone_360(self):
        self.browser_size = "360x740"
        self._journey()

    def test_slots_route_sees_the_test_teachers(self):
        """Same data as the journey, through the route the page calls (runs without Chrome)."""
        import json
        page = self.url_open("/join")
        csrf = re.search(r'data-csrf="([^"]+)"', page.text).group(1)
        prefs = [{"day": "0", "from": "16:00", "to": "19:00"}]
        res = self.url_open("/join/slots", data={"csrf_token": csrf, "subject_id": self.subject.id, "pref": "any",
                                                 "tz": "America/Denver", "prefs": json.dumps(prefs)}).json()
        Finder = self.env["wahy.trial.finder"]
        found = Finder._wahy_teachers(self.subject, None)
        teachers = self.env["wahy.teacher"].with_context(active_test=False).search([("name", "like", "% Tour")])
        detail = [(t.name, t.active, len(t.availability_ids), t.subject_ids.ids, t.gender, t.timezone,
                   t.max_weekly_minutes) for t in teachers]
        self.assertTrue(res["recommended"], f"route={res} finder_teachers={found.ids} subject={self.subject.id} "
                                            f"teachers={detail}")
        self.assertTrue(all(s["label"].startswith("Monday") for s in res["recommended"]), res["recommended"])
