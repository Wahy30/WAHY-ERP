"""Phase 5 acceptance tests: each chat number has an exact expected value on fixed test data."""
from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestAgentKpi(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cr = cls.env.cr
        # A copied real database already holds chats, trials and logs: move them out of every window,
        # so only this test's records are counted (the transaction is rolled back afterwards).
        cr.execute("UPDATE wahy_conversation SET occurred_at = occurred_at - interval '800 days'")
        cr.execute("UPDATE wahy_session SET create_date = create_date - interval '800 days', "
                   "starts_at = starts_at - interval '800 days'")
        cr.execute("UPDATE wahy_agent_context_log SET create_date = create_date - interval '800 days', "
                   "staff_at = staff_at - interval '800 days'")
        cls.env.invalidate_all()
        cls.now = fields.Datetime.now()
        cls.teacher = cls.env["wahy.teacher"].create({"name": "KPI teacher"})
        cls.income = cls.company_data["default_account_revenue"]
        cls.env["ir.config_parameter"].sudo().set_int("wahy_agent_kpi.attribution_days", 30)

    def family(self, name, stage="new_conversation", chats=()):
        family = self.env["wahy.family"].create({"name": name, "stage": stage})
        for days in chats:
            self.env["wahy.conversation"].create({
                "name": "chat", "family_id": family.id, "direction": "in", "channel": "whatsapp",
                "body": "السلام عليكم", "occurred_at": self.now - timedelta(days=days)})
        return family

    def sub(self, family):
        child = self.env["wahy.child"].create({"name": "Kid " + family.name, "family_id": family.id})
        return self.env["wahy.subscription"].create({
            "name": "Sub " + family.name, "child_id": child.id, "teacher_id": self.teacher.id,
            "start_date": fields.Date.today(), "lessons_per_week": 2, "duration_minutes": "30"})

    def invoice(self, sub, amount, month, paid=False, cancel=False):
        move = self.env["account.move"].create({
            "move_type": "out_invoice", "partner_id": sub.family_id.partner_id.id,
            "invoice_date": month, "invoice_line_ids": [Command.create({
                "name": "Lessons", "quantity": 1, "price_unit": amount, "tax_ids": [],
                "account_id": self.income.id, "wahy_subscription_id": sub.id, "wahy_billing_month": month})]})
        move.action_post()
        if cancel:
            move.button_draft()
            move.button_cancel()
        if paid:
            self.env["account.payment.register"].with_context(
                active_model="account.move", active_ids=move.ids).create(
                {"payment_date": fields.Date.today()})._create_payments()
        return move

    def trial(self, family, state, days_ago):
        child = self.env["wahy.child"].create({"name": "Trial kid " + family.name, "family_id": family.id})
        return self.env["wahy.session"].create({
            "name": "تجربة", "kind": "trial", "child_id": child.id,
            "teacher_id": self.env["wahy.teacher"].create({"name": "Trial teacher " + family.name}).id,
            "starts_at": self.now - timedelta(days=days_ago), "duration_minutes": 30, "state": state})

    def measure(self, metric):
        kpi = self.env["wahy.decision.kpi"].search([("metric", "=", metric)])
        self.assertEqual(len(kpi), 1)
        kpi.action_refresh()
        return kpi.value

    def log(self, family, outcome, days_ago=0):
        log = self.env["wahy.agent.context.log"].sudo().with_context(wahy_context_log=True).create(
            {"family_id": family.id, "role_code": "reception", "status": "ok", "sources": "{}"})
        log.wahy_outcome(outcome)
        if days_ago:
            self.env.cr.execute("UPDATE wahy_agent_context_log SET create_date = %s WHERE id = %s",
                                (self.now - timedelta(days=days_ago), log.id))
            log.invalidate_recordset()
        return log

    # K1-K3: revenue and paid subscriptions within the 30-day attribution window ------------------------
    def test_k1_paid_first_invoice_after_a_chat_counts_once(self):
        a = self.family("A", chats=(2, 1))                     # two chats: the subscription counts once
        self.invoice(self.sub(a), 64, fields.Date.today(), paid=True)
        self.assertEqual(self.measure("chat_paid_subs_30d"), 1)
        self.assertEqual(self.measure("chat_revenue_30d"), 64)

    def test_k2_chat_older_than_the_window_is_not_counted_until_the_window_grows(self):
        b = self.family("B", chats=(40,))
        self.invoice(self.sub(b), 48, fields.Date.today(), paid=True)
        self.assertEqual(self.measure("chat_paid_subs_30d"), 0)
        self.assertEqual(self.measure("chat_revenue_30d"), 0)
        self.env["ir.config_parameter"].sudo().set_int("wahy_agent_kpi.attribution_days", 60)
        self.assertEqual(self.measure("chat_paid_subs_30d"), 1)
        self.assertEqual(self.measure("chat_revenue_30d"), 48)

    def test_k3_cancelled_or_unpaid_first_invoice_is_not_counted(self):
        c = self.family("C", chats=(1,))
        self.invoice(self.sub(c), 70, fields.Date.today(), paid=False, cancel=True)
        d = self.family("D", chats=(1,))
        sub_d = self.sub(d)
        self.invoice(sub_d, 84, fields.Date.today() - timedelta(days=40))     # first invoice, never paid
        self.invoice(sub_d, 84, fields.Date.today(), paid=True)              # a later month, paid
        self.assertEqual(self.measure("chat_paid_subs_30d"), 0)
        self.assertEqual(self.measure("chat_revenue_30d"), 0)

    # K4-K5: trial bookings and attendance that followed a chat ---------------------------------------
    def test_k4_trials_after_a_chat(self):
        a = self.family("TA", chats=(2,))
        self.trial(a, "attended", 1)
        f = self.family("TF", chats=(3,))
        self.trial(f, "no_show", 2)
        e = self.family("TE")                                    # no chat: not from the chat
        self.trial(e, "attended", 1)
        self.assertEqual(self.measure("chat_trial_bookings_30d"), 2)
        self.assertEqual(self.measure("chat_trial_attendance_30d"), 50)

    # K6: qualified families among those who wrote on WhatsApp -----------------------------------------
    def test_k6_qualified_families(self):
        self.sub(self.family("QA", chats=(2,)))                  # has a subscription
        self.trial(self.family("QF", chats=(3,)), "booked", -2)  # has a trial
        self.family("QH", stage="qualified", chats=(1,))         # stage says qualified
        self.family("QG", chats=(1,))                            # only a first message: not qualified
        self.family("QB", stage="qualified", chats=(40,))        # wrote before the period
        self.family("QN", stage="qualified")                     # never wrote on WhatsApp
        self.assertEqual(self.measure("chat_qualified_30d"), 3)

    # K7-K9: what the agent did, and what staff did with its drafts -----------------------------------
    def test_k7_handoff_held_and_accuracy(self):
        fam = self.family("L")
        self.log(fam, "sent")
        self.log(fam, "sent")
        held = self.log(fam, "held")
        self.log(fam, "handoff_human")
        draft = self.log(fam, "draft")                           # a staff request is not an automatic run
        self.log(fam, "handoff_human", days_ago=40)              # outside the period
        held.wahy_staff(True)
        draft.wahy_staff(False)
        self.assertEqual(self.measure("agent_handoff_rate_30d"), 25)
        self.assertEqual(self.measure("agent_held_rate_30d"), 25)
        self.assertEqual(self.measure("agent_accuracy_30d"), 50)

    def test_k8_no_data_gives_zero_not_an_error(self):
        for metric in ("chat_trial_attendance_30d", "agent_handoff_rate_30d", "agent_held_rate_30d",
                       "agent_accuracy_30d", "chat_revenue_30d"):
            self.assertEqual(self.measure(metric), 0)

    def test_k9_window_must_be_sensible_and_old_numbers_still_work(self):
        settings = self.env["res.config.settings"].create({"wahy_agent_kpi_attribution_days": 30})
        with self.assertRaises(ValidationError):
            settings.wahy_agent_kpi_attribution_days = 0
        # The engine's own numbers are untouched.
        self.assertIn("active_subscriptions", dict(self.env["wahy.decision.kpi"]._fields["metric"].selection))
        self.measure("active_subscriptions")
