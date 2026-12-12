from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestFinanceAndKpis(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.today = fields.Date.context_today(cls.env.user)
        currency = cls.env.company.currency_id
        cls.account = cls.env["wahy.mi.ad.account"].create({
            "name": "Meta finance", "platform": "meta", "external_id": "act_fin", "currency_id": currency.id,
            "vendor_partner_id": cls.partner_b.id,
            "expense_account_id": cls.company_data["default_account_expense"].id,
        })
        batch = cls.env["wahy.mi.import.batch"].create({"name": "t", "source": "file", "account_id": cls.account.id})
        rows = [
            {"date": cls.today.isoformat(), "campaign_id": "C1", "campaign_name": "Quran Kids", "ad_id": "A1",
             "ad_name": "Video", "country_code": "EG", "spend": 60.0, "impressions": 1000, "clicks": 50, "messages": 10},
            {"date": (cls.today - timedelta(days=1)).isoformat(), "campaign_id": "C1", "campaign_name": "Quran Kids",
             "ad_id": "A1", "ad_name": "Video", "country_code": "EG", "spend": 40.0, "impressions": 800, "clicks": 30,
             "messages": 10},
        ]
        from ..services.base import NormalizedRow
        cls.env["wahy.mi.spend"]._upsert_rows(cls.account, [NormalizedRow(**r) for r in rows], batch, source="file")
        cls.campaign = cls.env["wahy.mi.campaign"].search([("account_id", "=", cls.account.id)])
        cls.teacher = cls.env["wahy.teacher"].create({"name": "Synthetic MI teacher", "hourly_rate": 10})
        Family, Child, Session = cls.env["wahy.family"], cls.env["wahy.child"], cls.env["wahy.session"]
        cls.paying = Family.create({"name": "Synthetic paying family"})
        cls.lead = Family.create({"name": "Synthetic lead family"})
        for family in (cls.paying, cls.lead):
            cls.env["wahy.mi.touchpoint"].create({"family_id": family.id, "ext_campaign_id": "C1",
                                                  "occurred_at": fields.Datetime.now() - timedelta(hours=3)})
        kid1 = Child.create({"name": "Kid one", "family_id": cls.paying.id})
        kid2 = Child.create({"name": "Kid two", "family_id": cls.paying.id})
        kid3 = Child.create({"name": "Lead kid", "family_id": cls.lead.id})
        start = fields.Datetime.now() - timedelta(days=1)
        trial = Session.create({"name": "Trial", "kind": "trial", "child_id": kid1.id, "teacher_id": cls.teacher.id,
                                "starts_at": start, "duration_minutes": 30, "state": "booked"})
        trial.write({"state": "attended"})
        no_show = Session.create({"name": "Trial", "kind": "trial", "child_id": kid3.id, "teacher_id": cls.teacher.id,
                                  "starts_at": start + timedelta(hours=2), "duration_minutes": 30, "state": "booked"})
        no_show.write({"state": "no_show"})
        Subscription = cls.env["wahy.subscription"]
        for kid in (kid1, kid1, kid2):
            Subscription.create({"name": "Plan", "child_id": kid.id, "teacher_id": cls.teacher.id,
                                 "start_date": cls.today, "timezone": "UTC"})
        invoice = cls.init_invoice("out_invoice", partner=cls.paying.partner_id, invoice_date=cls.today,
                                   amounts=[300.0], post=True)
        cls.env["account.payment.register"].with_context(active_model="account.move", active_ids=invoice.ids).create(
            {"payment_date": cls.today})._create_payments()
        (cls.paying | cls.lead)._mi_recompute_attribution()

    def _filters(self):
        return {"date_from": self.today - timedelta(days=6), "date_to": self.today}

    def test_kpis_count_families_and_students_once(self):
        data = self.env["wahy.mi.kpi.engine"].compute(self._filters())
        kpis = data["kpis"]
        self.assertEqual(kpis["total_ad_spend"]["value"], 100.0)
        self.assertEqual(kpis["new_leads"]["value"], 2)
        self.assertEqual(kpis["paying_families"]["value"], 1)
        self.assertEqual(kpis["paying_students"]["value"], 2, "Two students, three subscriptions")
        self.assertEqual(kpis["cac_family"]["value"], 100.0)
        self.assertEqual(kpis["cac_student"]["value"], 50.0)
        self.assertEqual(kpis["trial_attendance_rate"]["value"], 0.5)
        self.assertEqual(kpis["lead_to_paid"]["value"], 0.5)
        self.assertAlmostEqual(kpis["roas"]["value"], self.paying_collected() / 100.0)
        self.assertEqual(kpis["cost_per_message"]["value"], 5.0)
        self.assertEqual(kpis["cac_family"]["status"], "insufficient", "One paying family is a small sample")
        self.assertEqual(kpis["service_cost"]["value"], 10.0, "Two half-hour trials (attended and no-show) at 10 per hour")
        self.assertNotIn("value", {k: v for k, v in kpis["net_profit"].items() if v is not None and k == "value"})
        self.assertEqual(kpis["net_profit"]["status"], "missing", "No operating costs configured")
        rows = self.env["wahy.mi.kpi.engine"].breakdown(self._filters(), "campaign")
        self.assertEqual(rows[0]["key"], self.campaign.id)
        self.assertEqual(rows[0]["paying"], 1)
        self.assertEqual(rows[0]["spend"], 100.0)
        cohorts = self.env["wahy.mi.kpi.engine"].cohorts(self._filters())
        self.assertEqual(cohorts[-1]["d30"], self.paying_collected())
        data = self.env["wahy.mi.dashboard"].get_data({k: v.isoformat() for k, v in self._filters().items()})
        self.assertEqual(data["funnel"][0]["value"], 2)

    def paying_collected(self):
        journey = self.env["wahy.mi.journey"].search([("family_id", "=", self.paying.id)])
        self.assertTrue(journey.is_paying)
        return journey.net_collected_amount

    def test_draft_vendor_bill_and_reconciliation(self):
        period = self.env["wahy.mi.accounting.period"].create({"account_id": self.account.id,
                                                               "month": self.today.replace(day=1)})
        period.action_create_draft_bill()
        bill = period.bill_ids
        self.assertEqual(bill.state, "draft", "Bills are never posted automatically")
        self.assertEqual(bill.amount_untaxed, 100.0)
        self.assertTrue(bill.invoice_line_ids.analytic_distribution)
        with self.assertRaises(UserError):
            period.action_create_draft_bill()
        rows = self.env["wahy.mi.spend"].search([("account_id", "=", self.account.id)])
        with self.assertRaises(UserError):
            rows.with_user(self.env.user).sudo(False).unlink()
        period.action_recheck()
        self.assertEqual(period.difference, 100.0, "A draft bill does not count yet")
        bill.action_post()
        period.action_recheck()
        self.assertEqual(period.difference, 0.0)
        period.action_approve()
        self.assertEqual(period.state, "approved")

    def test_budget_alert(self):
        budget = self.env["wahy.mi.budget"].create({"name": "Daily cap", "period": "daily", "amount": 50,
                                                    "date_from": self.today - timedelta(days=1), "date_to": self.today,
                                                    "campaign_id": self.campaign.id})
        self.assertEqual(budget.actual, 100.0)
        self.assertEqual(budget.over_period_count, 1)
        alerts = self.env["wahy.mi.alert"]._evaluate_all()
        self.assertIn("budget_over", alerts.mapped("alert_type"))
        again = self.env["wahy.mi.alert"]._evaluate_all()
        self.assertNotIn("budget_over", again.mapped("alert_type"), "The same alert is raised once a day")
