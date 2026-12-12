"""Google Ads API (REST, GAQL), read only.

Needs a developer token, an OAuth client and a refresh token authorized with the
``https://www.googleapis.com/auth/adwords`` scope (Google offers no narrower
read-only scope; Wahy only sends search requests).
"""
from .base import AdPlatformError, BaseConnector, NormalizedRow

DEFAULT_VERSION = "v26"
TOKEN_URL = "https://oauth2.googleapis.com/token"
STATUS_NAMES = {"ENABLED": "active", "PAUSED": "paused", "REMOVED": "removed"}


def _classify(response):
    if response.status_code < 400:
        return None
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if isinstance(payload, list):
        payload = payload[0] if payload else {}
    error = payload.get("error") if isinstance(payload.get("error"), dict) else {}
    status = error.get("status") or payload.get("error") or ""
    message = "Google Ads error %s: %s" % (response.status_code, error.get("message") or status or response.reason)
    if response.status_code == 401 or status in ("UNAUTHENTICATED", "invalid_grant"):
        return AdPlatformError(message, kind="auth")
    if response.status_code == 403 or status == "PERMISSION_DENIED":
        return AdPlatformError(message, kind="permission")
    if response.status_code == 429 or status == "RESOURCE_EXHAUSTED":
        return AdPlatformError(message, kind="rate_limit", retry_after=30)
    if response.status_code >= 500:
        return AdPlatformError(message, kind="transient")
    return AdPlatformError(message, kind="data")


class GoogleAdsConnector(BaseConnector):
    platform = "google"

    @property
    def customer_id(self):
        return str(self.config.get("account_external_id") or "").replace("-", "").strip()

    def _access_token(self):
        if self.config.get("_access_token"):
            return self.config["_access_token"]
        self._require("client_id", "client_secret", "refresh_token")
        response = self._request("POST", TOKEN_URL, _classify, data={
            "grant_type": "refresh_token", "client_id": self.config["client_id"],
            "client_secret": self.config["client_secret"], "refresh_token": self.config["refresh_token"],
        })
        self.config["_access_token"] = response.json()["access_token"]
        return self.config["_access_token"]

    def search(self, query):
        self._require("developer_token", "account_external_id")
        headers = {
            "Authorization": "Bearer %s" % self._access_token(),
            "developer-token": self.config["developer_token"],
            "Content-Type": "application/json",
        }
        if self.config.get("login_customer_id"):
            headers["login-customer-id"] = str(self.config["login_customer_id"]).replace("-", "")
        url = "https://googleads.googleapis.com/%s/customers/%s/googleAds:searchStream" % (
            self.config.get("api_version") or DEFAULT_VERSION, self.customer_id)
        response = self._request("POST", url, _classify, json={"query": query}, headers=headers)
        for batch in response.json() or []:
            yield from batch.get("results", [])

    def check_connection(self):
        for row in self.search("SELECT customer.descriptive_name, customer.currency_code, customer.time_zone "
                               "FROM customer LIMIT 1"):
            customer = row.get("customer", {})
            return {"name": customer.get("descriptiveName"), "currency": customer.get("currencyCode"),
                    "timezone": customer.get("timeZone")}
        raise AdPlatformError("Google Ads returned no customer details.", kind="data")

    def fetch_structure(self):
        campaigns = [{
            "id": row["campaign"]["id"], "name": row["campaign"].get("name"),
            "status": STATUS_NAMES.get(row["campaign"].get("status"), row["campaign"].get("status")),
            "objective": row["campaign"].get("advertisingChannelType"),
        } for row in self.search("SELECT campaign.id, campaign.name, campaign.status, "
                                 "campaign.advertising_channel_type FROM campaign")]
        adsets = [{
            "id": row["adGroup"]["id"], "name": row["adGroup"].get("name"), "campaign_id": row["campaign"]["id"],
            "status": STATUS_NAMES.get(row["adGroup"].get("status"), row["adGroup"].get("status")),
        } for row in self.search("SELECT ad_group.id, ad_group.name, ad_group.status, campaign.id FROM ad_group")]
        ads = [{
            "id": row["adGroupAd"]["ad"]["id"], "name": row["adGroupAd"]["ad"].get("name"),
            "adset_id": row["adGroup"]["id"], "campaign_id": row["campaign"]["id"],
            "status": STATUS_NAMES.get(row["adGroupAd"].get("status"), row["adGroupAd"].get("status")),
        } for row in self.search("SELECT ad_group_ad.ad.id, ad_group_ad.ad.name, ad_group_ad.status, "
                                 "ad_group.id, campaign.id FROM ad_group_ad")]
        return {"campaigns": campaigns, "adsets": adsets, "ads": ads}

    def fetch_insights(self, date_from, date_to):
        date_from, date_to = self.as_date(date_from), self.as_date(date_to)
        currency = self.config.get("currency")
        between = "segments.date BETWEEN '%s' AND '%s'" % (date_from.isoformat(), date_to.isoformat())
        if self.config.get("google_granularity") == "geo":
            yield from self._geo_rows(between, currency)
            return
        query = (
            "SELECT segments.date, campaign.id, campaign.name, campaign.status, ad_group.id, ad_group.name, "
            "ad_group_ad.ad.id, ad_group_ad.ad.name, metrics.cost_micros, metrics.impressions, "
            "metrics.clicks, metrics.conversions FROM ad_group_ad WHERE " + between
        )
        for row in self.search(query):
            metrics = row.get("metrics", {})
            yield NormalizedRow(
                date=row["segments"]["date"], campaign_id=row["campaign"]["id"],
                campaign_name=row["campaign"].get("name"),
                campaign_status=STATUS_NAMES.get(row["campaign"].get("status")),
                adset_id=row["adGroup"]["id"], adset_name=row["adGroup"].get("name"),
                ad_id=row["adGroupAd"]["ad"]["id"], ad_name=row["adGroupAd"]["ad"].get("name"),
                currency=currency, spend=int(metrics.get("costMicros") or 0) / 1_000_000,
                impressions=metrics.get("impressions"), clicks=metrics.get("clicks"),
                conversions=metrics.get("conversions"),
            )

    def _geo_rows(self, between, currency):
        rows = list(self.search(
            "SELECT segments.date, campaign.id, campaign.name, ad_group.id, ad_group.name, "
            "geographic_view.country_criterion_id, metrics.cost_micros, metrics.impressions, metrics.clicks, "
            "metrics.conversions FROM geographic_view WHERE geographic_view.location_type = 'LOCATION_OF_PRESENCE' "
            "AND " + between))
        criteria = sorted({str(r["geographicView"].get("countryCriterionId")) for r in rows
                           if r.get("geographicView", {}).get("countryCriterionId")})
        codes = {}
        if criteria:
            for row in self.search("SELECT geo_target_constant.id, geo_target_constant.country_code "
                                   "FROM geo_target_constant WHERE geo_target_constant.id IN (%s)" % ",".join(criteria)):
                constant = row["geoTargetConstant"]
                codes[str(constant["id"])] = constant.get("countryCode")
        for row in rows:
            metrics = row.get("metrics", {})
            yield NormalizedRow(
                date=row["segments"]["date"], campaign_id=row["campaign"]["id"],
                campaign_name=row["campaign"].get("name"), adset_id=row["adGroup"]["id"],
                adset_name=row["adGroup"].get("name"),
                country_code=codes.get(str(row["geographicView"].get("countryCriterionId"))),
                currency=currency, spend=int(metrics.get("costMicros") or 0) / 1_000_000,
                impressions=metrics.get("impressions"), clicks=metrics.get("clicks"),
                conversions=metrics.get("conversions"),
            )
