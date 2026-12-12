import io
from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tools.binary import BinaryBytes
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from .test_connectors import FakeResponse, FakeSession

META_CSV = """Reporting starts,Reporting ends,Campaign name,Ad set name,Ad name,Country,Amount spent (USD),Impressions,Reach,Link clicks,Results
2026-12-01,2026-12-01,Quran Kids,Egypt parents,Video 1,EG,"1,250.50",10000,8000,300,12
2026-12-01,2026-12-01,Quran Kids,Saudi parents,Video 1,SA,40,900,700,20,1
2026-12-02,2026-12-02,Arabic Adults,All,Image A,EG,10.00,500,400,5,0
,,,,,,"1,300.50",11400,,325,13
"""


@tagged("post_install", "-at_install")
class TestImportAndAttribution(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        usd = cls.env.ref("base.USD")
        usd.active = True
        cls.account = cls.env["wahy.mi.ad.account"].create({
            "name": "Meta test", "platform": "meta", "external_id": "act_1", "currency_id": usd.id,
        })

    def _import(self, content, name="meta.csv", account=None):
        wizard = self.env["wahy.mi.import.wizard"].create({
            "account_id": (account or self.account).id, "file": BinaryBytes(content), "file_name": name,
        })
        action = wizard.action_import()
        return self.env["wahy.mi.import.batch"].browse(action["res_id"])

    def test_csv_import_is_idempotent(self):
        batch = self._import(META_CSV.encode())
        spend = self.env["wahy.mi.spend"].search([("account_id", "=", self.account.id)])
        self.assertEqual(batch.rows_created, 3)
        self.assertAlmostEqual(sum(spend.mapped("spend")), 1300.50)
        self.assertEqual(len(spend.campaign_id), 2)
        self.assertEqual(spend.filtered(lambda s: s.country_id.code == "EG" and s.date == fields.Date.to_date("2026-12-01")).clicks, 300)
        again = self._import(META_CSV.encode())
        self.assertEqual((again.rows_created, again.rows_skipped), (0, 3))
        self.assertEqual(self.env["wahy.mi.spend"].search_count([("account_id", "=", self.account.id)]), 3)
        corrected = META_CSV.replace("10.00,500", "11.00,500").encode()
        third = self._import(corrected)
        self.assertEqual(third.rows_updated, 1)
        self.assertAlmostEqual(sum(spend.mapped("spend")), 1301.50)

    def test_currency_mismatch_is_refused(self):
        content = META_CSV.replace("Amount spent (USD)", "Amount spent (EUR)").replace("Country,", "Country,").encode()
        content = content.replace(b"Amount spent (EUR)", b"Amount spent (EUR)")
        csv_with_currency = "Day,Campaign name,Currency,Amount spent\n2026-12-01,X,EUR,5\n".encode()
        with self.assertRaises(UserError):
            self._import(csv_with_currency)

    def test_excel_import_with_arabic_headers(self):
        import openpyxl
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.append(["اليوم", "اسم الحملة", "اسم الإعلان", "المبلغ المنفق", "مرات الظهور", "النقرات"])
        sheet.append([datetime(2026, 11, 30), "حملة القرآن", "فيديو", 25.5, 1000, 40])
        stream = io.BytesIO()
        book.save(stream)
        batch = self._import(stream.getvalue(), name="report.xlsx")
        self.assertEqual(batch.rows_created, 1)
        row = self.env["wahy.mi.spend"].search([("batch_id", "=", batch.id)])
        self.assertEqual(row.campaign_id.name, "حملة القرآن")
        self.assertEqual(row.spend, 25.5)

    def test_api_sync_marks_restated_rows_and_failed_token(self):
        self.account.write({"connection_mode": "api", "access_token": "tok"})
        insights = {"data": [{"date_start": "2026-12-01", "campaign_id": "C9", "campaign_name": "Live", "ad_id": "A9",
                              "ad_name": "Ad", "adset_id": "S9", "adset_name": "Set", "spend": "5", "impressions": "1",
                              "clicks": "0", "country": "EG", "account_currency": "USD"}]}
        empty = {"data": []}
        session = FakeSession([
            (lambda m, u, k: u.endswith("/campaigns"), FakeResponse({"data": [{"id": "C9", "name": "Live", "status": "ACTIVE"}]})),
            (lambda m, u, k: u.endswith("/adsets"), FakeResponse(empty)),
            (lambda m, u, k: u.endswith("/ads"), FakeResponse(empty)),
            (lambda m, u, k: u.endswith("/insights"), FakeResponse(insights)),
        ])
        messages = self.account._sync("2026-12-01", "2026-12-01", session=session)
        self.assertEqual(self.account.connection_state, "ok", messages)
        self.assertEqual(self.env["wahy.mi.spend"].search_count([("account_id", "=", self.account.id)]), 1)
        session = FakeSession([
            (lambda m, u, k: u.endswith("/campaigns"), FakeResponse(empty)),
            (lambda m, u, k: u.endswith("/adsets"), FakeResponse(empty)),
            (lambda m, u, k: u.endswith("/ads"), FakeResponse(empty)),
            (lambda m, u, k: u.endswith("/insights"), FakeResponse(empty)),
        ])
        self.account._sync("2026-12-01", "2026-12-01", session=session)
        row = self.env["wahy.mi.spend"].search([("account_id", "=", self.account.id)])
        self.assertTrue(row.is_stale, "A row the platform stopped reporting is kept but no longer counted")
        session = FakeSession([(lambda m, u, k: True, FakeResponse({"error": {"code": 190, "message": "expired"}}, 400))])
        self.account._sync("2026-12-01", "2026-12-01", session=session)
        self.assertEqual(self.account.connection_state, "expired")
        alerts = self.env["wahy.mi.alert"]._evaluate_all()
        self.assertTrue(alerts.filtered(lambda a: a.alert_type == "connection_expired"))

    def test_attribution_first_last_window_and_evidence(self):
        self._import(META_CSV.encode())
        campaign = self.env["wahy.mi.campaign"].search([("name", "=", "Quran Kids")])
        campaign.utm_name = "quran_kids_dec"
        other = self.env["wahy.mi.campaign"].search([("name", "=", "Arabic Adults")])
        family = self.env["wahy.family"].create({"name": "Synthetic MI family"})
        Touch = self.env["wahy.mi.touchpoint"]
        now = fields.Datetime.now()
        first = Touch.create({"family_id": family.id, "occurred_at": now - timedelta(days=2),
                              "utm_source": "facebook", "utm_campaign": "quran_kids_dec"})
        weak = Touch.create({"family_id": family.id, "occurred_at": now - timedelta(days=1), "utm_source": "tiktok"})
        last = Touch.create({"family_id": family.id, "occurred_at": now - timedelta(hours=1),
                             "ext_campaign_id": other.external_id})
        self.assertEqual(first.evidence, "campaign")
        self.assertEqual(first.campaign_id, campaign)
        self.assertEqual(weak.evidence, "platform")
        attributions = {a.model: a for a in family.mi_attribution_ids}
        self.assertEqual(attributions["first"].campaign_id, campaign)
        self.assertEqual(attributions["last"].campaign_id, other, "The platform-only touch is not strong enough")
        old = self.env["wahy.family"].create({"name": "Synthetic old touch"})
        Touch.create({"family_id": old.id, "occurred_at": now - timedelta(days=200), "utm_campaign": "quran_kids_dec"})
        old.with_context(skip=True)._mi_recompute_attribution()
        self.assertEqual(old.mi_attribution_ids.filtered(lambda a: a.model == "first").status, "attributed",
                         "The touch is the first contact, so it is inside the window")
        unknown = self.env["wahy.family"].create({"name": "Synthetic unknown"})
        self.assertEqual(unknown.mi_attribution_ids.mapped("status"), ["unknown", "unknown"])

    def test_respondio_referral_creates_touchpoint(self):
        family = self.env["wahy.family"].create({"name": "Synthetic WhatsApp", "phone": "+201000000111"})
        payload = {"event_type": "message.received", "event_id": "ev-1",
                   "contact": {"phone": "+201000000111"},
                   "channel": {"source": "whatsapp"},
                   "message": {"messageId": "m-1", "traffic": "incoming", "timestamp": 1765500000,
                               "message": {"type": "text", "text": "Hello",
                                           "referral": {"source_type": "ad", "source_id": "AD-77",
                                                        "headline": "Learn Quran", "ctwa_clid": "clid-1"}}}}
        status = self.env["wahy.conversation"]._respondio_ingest(payload)
        self.assertEqual(status, "recorded")
        touch = family.mi_touchpoint_ids
        self.assertEqual(touch.ext_ad_id, "AD-77")
        self.assertEqual(touch.platform, "meta")
        self.assertEqual(touch.source_type, "respondio")
        self.env["wahy.conversation"]._respondio_ingest(dict(payload, event_id="ev-2",
                                                             message=dict(payload["message"], messageId="m-2")))
        self.assertEqual(len(family.mi_touchpoint_ids), 1, "The same click is stored once")

    def test_sales_staff_see_only_their_customers(self):
        seller = new_test_user(self.env, "mi_seller", groups="base.group_user,wahy_core.group_wahy_sales")
        colleague = new_test_user(self.env, "mi_colleague", groups="base.group_user,wahy_core.group_wahy_sales")
        mine = self.env["wahy.family"].create({"name": "Mine", "owner_id": seller.id})
        self.env["wahy.family"].create({"name": "Theirs", "owner_id": colleague.id})
        journeys = self.env["wahy.mi.journey"].with_user(seller).search([])
        self.assertEqual(journeys.family_id, mine)
        with self.assertRaises(AccessError):
            self.env["wahy.mi.spend"].with_user(seller).search([])
        data = self.env["wahy.mi.dashboard"].with_user(seller).get_data({})
        self.assertNotIn("roas", data["kpis"])
        self.assertEqual(data["kpis"]["total_ad_spend"]["status"], "missing")
        self.assertFalse(data["can_finance"])

    def test_marketing_staff_cannot_read_tokens(self):
        marketer = new_test_user(self.env, "mi_marketer", groups="base.group_user,wahy_core.group_wahy_marketing")
        self.account.access_token = "very-secret"
        with self.assertRaises(AccessError):
            self.account.with_user(marketer).read(["access_token"])
        data = self.env["wahy.mi.dashboard"].with_user(marketer).get_data({})
        self.assertIn("total_ad_spend", data["kpis"])
        self.assertNotIn("net_profit", data["kpis"], "Profit figures are for managers and finance")

    def test_lead_form_file(self):
        self._import(META_CSV.encode())
        campaign = self.env["wahy.mi.campaign"].search([("name", "=", "Quran Kids")])
        existing = self.env["wahy.family"].create({"name": "Known parent", "phone": "+201011112222"})
        content = ("full_name,phone_number,campaign_id,campaign_name,ad_id,created_time\n"
                   "Known parent,p:+201011112222,%s,Quran Kids,,2026-12-01\n"
                   "New parent,+201033334444,,Quran Kids,,2026-12-02\n"
                   "No phone,,,,,2026-12-02\n" % campaign.external_id).encode()
        wizard = self.env["wahy.mi.lead.import.wizard"].create({"platform": "meta", "file": BinaryBytes(content),
                                                                "file_name": "leads.csv"})
        wizard.action_import()
        new = self.env["wahy.family"].search([("name", "=", "New parent")])
        self.assertTrue(new)
        self.assertEqual(existing.mi_touchpoint_ids.campaign_id, campaign)
        self.assertEqual(existing.mi_touchpoint_ids.source_type, "lead_form")
        self.assertEqual(new.mi_touchpoint_ids.evidence, "campaign", "Matched by the campaign name")
