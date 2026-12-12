import json

from odoo.tests import BaseCase, tagged

from ..services import AdPlatformError, GoogleAdsConnector, MetaAdsConnector, TikTokAdsConnector


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload, self.status_code, self.reason = payload, status, "status %s" % status

    def json(self):
        return self._payload


class FakeSession:
    """Answers requests from a list of (matcher, response) pairs and records every call."""

    def __init__(self, routes):
        self.routes, self.calls = list(routes), []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        for index, (matcher, response) in enumerate(self.routes):
            if matcher(method, url, kwargs):
                if isinstance(response, list):
                    item = response.pop(0)
                    if not response:
                        self.routes.pop(index)
                    return item
                return response
        raise AssertionError("Unexpected request %s %s" % (method, url))


@tagged("post_install", "-at_install")
class TestConnectors(BaseCase):

    def test_meta_reads_insights_with_paging_and_actions(self):
        page2 = FakeResponse({"data": [{
            "date_start": "2026-12-02", "campaign_id": "C1", "campaign_name": "Quran Kids", "adset_id": "S1",
            "adset_name": "Egypt parents", "ad_id": "A2", "ad_name": "Video 2", "country": "EG",
            "spend": "12.50", "impressions": "900", "reach": "700", "clicks": "30", "account_currency": "USD",
            "actions": [{"action_type": "lead", "value": "2"}],
        }]})
        page1 = FakeResponse({"data": [{
            "date_start": "2026-12-01", "campaign_id": "C1", "campaign_name": "Quran Kids", "adset_id": "S1",
            "adset_name": "Egypt parents", "ad_id": "A1", "ad_name": "Video 1", "country": "SA",
            "spend": "20", "impressions": "1000", "reach": "800", "clicks": "40", "account_currency": "USD",
            "actions": [{"action_type": "onsite_conversion.messaging_conversation_started_7d", "value": "5"},
                        {"action_type": "offsite_conversion.fb_pixel_complete_registration", "value": "1"}],
        }], "paging": {"next": "https://graph.facebook.com/v27.0/next-page"}})
        session = FakeSession([
            (lambda m, u, k: u.endswith("/insights"), page1),
            (lambda m, u, k: u.endswith("next-page"), page2),
        ])
        connector = MetaAdsConnector({"access_token": "secret-token", "account_external_id": "123"}, session=session,
                                     sleep=lambda s: None)
        rows = list(connector.fetch_insights("2026-12-01", "2026-12-02"))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["messages"], 5)
        self.assertEqual(rows[0]["conversions"], 1)
        self.assertEqual(rows[1]["leads"], 2)
        self.assertEqual(rows[1]["country_code"], "EG")
        method, url, kwargs = session.calls[0]
        self.assertIn("/v27.0/act_123/insights", url)
        self.assertEqual(kwargs["params"]["level"], "ad")
        self.assertEqual(json.loads(kwargs["params"]["time_range"]), {"since": "2026-12-01", "until": "2026-12-02"})
        self.assertEqual(method, "GET", "Wahy only reads from Meta")

    def test_meta_retries_rate_limit_then_classifies_expired_token(self):
        waits = []
        session = FakeSession([(lambda m, u, k: True, [
            FakeResponse({"error": {"code": 17, "message": "User request limit reached"}}, 400),
            FakeResponse({"error": {"code": 190, "message": "Session has expired"}}, 400),
        ])])
        connector = MetaAdsConnector({"access_token": "x", "account_external_id": "act_9"}, session=session,
                                     sleep=waits.append)
        with self.assertRaises(AdPlatformError) as error:
            connector.check_connection()
        self.assertEqual(error.exception.kind, "auth")
        self.assertEqual(waits, [60])
        self.assertNotIn("x", str(error.exception).split(":")[0])

    def test_google_refreshes_token_and_converts_micros(self):
        stream = FakeResponse([{"results": [{
            "segments": {"date": "2026-12-01"}, "campaign": {"id": "11", "name": "Search AR", "status": "ENABLED"},
            "adGroup": {"id": "22", "name": "Quran"}, "adGroupAd": {"ad": {"id": "33", "name": "RSA"}},
            "metrics": {"costMicros": "15500000", "impressions": "100", "clicks": "7", "conversions": 1.5},
        }]}])
        session = FakeSession([
            (lambda m, u, k: "oauth2" in u, FakeResponse({"access_token": "fresh"})),
            (lambda m, u, k: "searchStream" in u, stream),
        ])
        connector = GoogleAdsConnector({
            "client_id": "cid", "client_secret": "cs", "refresh_token": "rt", "developer_token": "dt",
            "account_external_id": "123-456-7890", "login_customer_id": "111-222-3333", "currency": "USD",
        }, session=session)
        rows = list(connector.fetch_insights("2026-12-01", "2026-12-01"))
        self.assertEqual(rows[0]["spend"], 15.5)
        self.assertEqual(rows[0]["conversions"], 1.5)
        _method, url, kwargs = session.calls[1]
        self.assertIn("/v26/customers/1234567890/googleAds:searchStream", url)
        self.assertEqual(kwargs["headers"]["login-customer-id"], "1112223333")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer fresh")
        self.assertIn("FROM ad_group_ad", kwargs["json"]["query"])

    def test_google_permission_error_is_not_retried(self):
        session = FakeSession([
            (lambda m, u, k: "oauth2" in u, FakeResponse({"access_token": "t"})),
            (lambda m, u, k: True, FakeResponse({"error": {"status": "PERMISSION_DENIED", "message": "no"}}, 403)),
        ])
        connector = GoogleAdsConnector({"client_id": "a", "client_secret": "b", "refresh_token": "c",
                                        "developer_token": "d", "account_external_id": "1"}, session=session)
        with self.assertRaises(AdPlatformError) as error:
            connector.check_connection()
        self.assertEqual(error.exception.kind, "permission")
        self.assertEqual(len(session.calls), 2)

    def test_missing_settings_are_reported_without_network(self):
        connector = TikTokAdsConnector({"account_external_id": "1"}, session=FakeSession([]))
        with self.assertRaises(AdPlatformError) as error:
            connector.check_connection()
        self.assertEqual(error.exception.kind, "config")
