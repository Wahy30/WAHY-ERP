from datetime import timedelta

from odoo import Command, fields
from odoo.tests import HttpCase, TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestLinks(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.quran = env["wahy.subject"].create({"name": "Links Quran"})
        cls.arabic = env["wahy.subject"].create({"name": "Links Arabic"})
        cls.family = env["wahy.family"].create({"name": "Links family"})
        cls.child = env["wahy.child"].create({"family_id": cls.family.id, "name": "Links student"})
        cls.teacher = env["wahy.teacher"].create({"name": "Links teacher",
                                                  "subject_ids": [Command.set(cls.quran.ids)]})
        for day in range(7):
            env["wahy.availability"].create({"teacher_id": cls.teacher.id, "weekday": str(day),
                                             "start_hour": 0, "end_hour": 24})
        cls.package = env["wahy.billing.package"].search([], limit=1)
        values = {"name": "Links sub", "child_id": cls.child.id, "teacher_id": cls.teacher.id,
                  "start_date": "2026-01-01", "timezone": "UTC", "subject_id": cls.quran.id}
        if cls.package:
            values["billing_package_id"] = cls.package.id
        cls.sub = env["wahy.subscription"].create(values)
        start = (fields.Datetime.now() + timedelta(days=3)).replace(hour=10, minute=0, second=0, microsecond=0)
        trial_at = start + timedelta(days=1)
        cls.lesson = env["wahy.session"].create({
            "name": "Links lesson", "kind": "lesson", "starts_at": start, "teacher_id": cls.teacher.id,
            "subscription_id": cls.sub.id, "child_id": cls.child.id})
        conversation = env["wahy.conversation"].create({
            "name": "Links chat", "family_id": cls.family.id, "direction": "in", "body": "hi"})
        cls.request = env["wahy.agent.booking.request"].sudo().with_context(wahy_booking_flow=True).create({
            "name": "Links request", "conversation_id": conversation.id, "family_id": cls.family.id,
            "child_id": cls.child.id, "teacher_id": cls.teacher.id, "starts_at": trial_at,
            "subject_id": cls.arabic.id})
        env["wahy.trial.hold"].sudo().search([("request_id", "=", cls.request.id)]).write({"state": "released"})
        cls.trial = env["wahy.session"].create({
            "name": "Links trial", "kind": "trial", "state": "booked", "starts_at": trial_at,
            "teacher_id": cls.teacher.id, "child_id": cls.child.id, "duration_minutes": 30})
        cls.request.sudo().with_context(wahy_booking_flow=True).write({"session_id": cls.trial.id})
        cls.signup = env["wahy.signup"].sudo().create({
            "parent_name": "Links parent", "email": "links@example.com", "family_id": cls.family.id,
            "state": "verified",
            "student_ids": [Command.create({"name": "Links student", "age": 9, "subject_id": cls.arabic.id,
                                            "child_id": cls.child.id, "request_id": cls.request.id})]})

    def assert_opens(self, action, records):
        found = self.env[action["res_model"]].search(action["domain"])
        self.assertEqual(found, records, action["name"])

    def test_lesson_and_trial_carry_their_subject(self):
        self.assertEqual(self.lesson.subject_id, self.quran)
        self.assertEqual(self.trial.subject_id, self.arabic)
        self.sub.subject_id = self.arabic
        self.assertEqual(self.lesson.subject_id, self.arabic)
        self.sub.subject_id = self.quran
        self.request.sudo().subject_id = self.quran
        self.assertEqual(self.trial.subject_id, self.quran)
        old_trial = self.env["wahy.session"].create({
            "name": "Old trial", "kind": "trial", "state": "attended", "teacher_id": self.teacher.id,
            "child_id": self.child.id, "duration_minutes": 30,
            "starts_at": fields.Datetime.now() - timedelta(days=40)})
        self.assertFalse(old_trial.subject_id)
        old_trial.subject_id = self.arabic
        self.sub.subject_id = self.arabic
        self.assertEqual(old_trial.subject_id, self.arabic)

    def test_subject_opens_everything_taught_under_it(self):
        self.assertEqual(self.quran.wahy_subscription_count, 1)
        self.assert_opens(self.quran.action_wahy_subscriptions(), self.sub)
        self.assertEqual(self.quran.wahy_lesson_count, 1)
        self.assert_opens(self.quran.action_wahy_lessons(), self.lesson)
        self.assertEqual(self.quran.wahy_teacher_count, 1)
        self.assert_opens(self.quran.action_wahy_teachers(), self.teacher)
        self.assertEqual(self.arabic.wahy_trial_count, 1)
        self.assert_opens(self.arabic.action_wahy_trials(), self.trial)
        self.assertEqual(self.arabic.wahy_request_count, 1)
        self.assert_opens(self.arabic.action_wahy_requests(), self.request)
        self.assertEqual(self.arabic.wahy_signup_count, 1)
        self.assert_opens(self.arabic.action_wahy_signups(), self.signup)
        self.assertEqual(self.arabic.wahy_lesson_count, 0)

    def test_lessons_group_by_subject(self):
        groups = self.env["wahy.session"]._read_group(
            [("id", "in", (self.lesson | self.trial).ids)], ["subject_id"], ["__count"])
        self.assertEqual({subject: count for subject, count in groups}, {self.quran: 1, self.arabic: 1})

    def test_package_opens_its_subscriptions(self):
        if not self.package:
            self.skipTest("no billing package on this database")
        self.assertIn(self.sub, self.env["wahy.subscription"].search(
            self.package.action_wahy_subscriptions()["domain"]))
        self.assertEqual(self.package.wahy_subscription_count,
                         self.env["wahy.subscription"].search_count([("billing_package_id", "=", self.package.id)]))

    def test_family_student_teacher_open_trials_requests_registrations(self):
        for record in (self.family, self.child, self.teacher):
            self.assertEqual(record.wahy_trial_count, 1)
            self.assert_opens(record.action_wahy_trials(), self.trial)
            self.assertEqual(record.wahy_request_count, 1)
            self.assert_opens(record.action_wahy_requests(), self.request)
        for record in (self.family, self.child):
            self.assertEqual(record.wahy_signup_count, 1)
            self.assert_opens(record.action_wahy_signups(), self.signup)

    def test_registration_and_request_open_each_other(self):
        self.assertEqual(self.signup.wahy_request_count, 1)
        self.assertEqual(self.signup.wahy_trial_count, 1)
        self.assert_opens(self.signup.action_wahy_requests(), self.request)
        self.assert_opens(self.signup.action_wahy_trials(), self.trial)
        self.assertEqual(self.signup.action_wahy_family()["res_id"], self.family.id)
        self.assertEqual(self.request.action_wahy_session()["res_id"], self.trial.id)
        self.assertEqual(self.request.action_wahy_family()["res_id"], self.family.id)
        self.assertEqual(self.request.action_wahy_child()["res_id"], self.child.id)
        self.assert_opens(self.trial.action_wahy_requests(), self.request)

    def test_forms_load_for_each_role(self):
        groups = {
            "coordination": "wahy_core.group_wahy_coordination",
            "sales": "wahy_core.group_wahy_sales",
            "management": "wahy_core.group_wahy_management",
        }
        for login, group in groups.items():
            user = self.env["res.users"].create({
                "name": "Links " + login, "login": "links_" + login,
                "group_ids": [Command.set([self.env.ref("base.group_user").id, self.env.ref(group).id])]})
            for record in (self.family, self.child, self.teacher, self.lesson, self.trial):
                as_user = record.with_user(user)
                if not as_user.has_access("read"):
                    continue
                views = as_user.get_views([(False, "form")])
                readable = views["models"][record._name]["fields"]
                as_user.web_read({name: {} for name in readable if not as_user._fields[name].relational})

    def test_packages_screen_and_form_follow_new_package(self):
        manager = self.env["res.users"].create({
            "name": "Links manager", "login": "links_manager_pkg",
            "group_ids": [Command.set([self.env.ref("base.group_user").id,
                                       self.env.ref("wahy_core.group_wahy_management").id])]})
        package = self.env["wahy.billing.package"].with_user(manager).create({
            "name": "Seven a week", "wahy_list_price": 90.0, "duration_minutes": 30,
            "lessons_per_week": 7, "lessons_per_month": 28})
        product = package.product_id
        self.assertEqual(product.type, "service")
        self.assertEqual(package.price, 90.0)
        package.with_user(manager).wahy_list_price = 95.0
        self.assertEqual(product.list_price, 95.0)
        self.assertIn(7, self.env["wahy.signup"]._wahy_per_week_options())
        package.with_user(manager).active = False
        self.assertNotIn(7, self.env["wahy.signup"]._wahy_per_week_options())
        self.assertTrue(self.env.ref("wahy_links.menu_packages"))


@tagged("post_install", "-at_install")
class TestChatterTopbar(TransactionCase):
    def test_backend_bundle_carries_the_icon_only_rule(self):
        bundle = self.env["ir.qweb"]._get_asset_bundle("web.assets_backend", debug_assets=False)
        self.assertIn("/wahy_links/static/src/chatter_topbar.scss", [a.url for a in bundle.stylesheets])
        self.assertIn("/wahy_links/static/src/chatter_topbar.js", [a.url for a in bundle.javascripts])
        css = bundle.css()
        text = bytes(css.raw).decode()
        self.assertIn("o_ChatterTopbar_button", text)
        self.assertNotIn("SassError", text)


@tagged("post_install", "-at_install")
class TestChatterTopbarBrowser(HttpCase):
    """Opens a teacher in a real browser at a wide screen: the chat top bar must not scroll and View Activities, when
    installed, must have its tooltip. Skipped where no browser is installed."""
    browser_size = "1920x1080"

    def test_teacher_form_chat_bar_fits(self):
        teacher = self.env["wahy.teacher"].search([], limit=1)
        if not teacher:
            teacher = self.env["wahy.teacher"].create({"name": "Bar check"})
        code = """
            let tries = 100;
            const look = () => {
                const bar = document.querySelector('.o-mail-Chatter-topbar');
                if (!bar) { if (--tries < 0) { console.error('no chat bar'); } else { setTimeout(look, 100); } return; }
                setTimeout(() => {
                    const view = bar.querySelector('.o_ChatterTopbar_button');
                    if (view && !view.title) { console.error('View Activities has no tooltip'); return; }
                    if (bar.scrollWidth > bar.clientWidth + 1) {
                        console.error('chat bar scrolls: ' + bar.scrollWidth + ' > ' + bar.clientWidth); return;
                    }
                    console.log('test successful');
                }, 500);
            };
            look();
        """
        self.browser_js("/web#model=wahy.teacher&view_type=form&id=%d" % teacher.id, code, login="admin")
