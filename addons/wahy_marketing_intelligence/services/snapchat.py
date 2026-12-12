"""Snapchat Marketing API (v1), read only. Built from the official documentation;
it has not been tried against a live Snapchat account yet."""
from datetime import datetime, time, timedelta

import pytz

from .base import AdPlatformError, BaseConnector, NormalizedRow

TOKEN_URL = "https://accounts.snapchat.com/login/oauth2/access_token"
API = "https://adsapi.snapchat.com/v1"


def _classify(response):
    if response.status_code < 400:
        return None
    message = "Snapchat error %s" % response.status_code
    if response.status_code == 401:
        return AdPlatformError(message, kind="auth")
    if response.status_code == 403:
        return AdPlatformError(message, kind="permission")
    if response.status_code == 429:
        return AdPlatformError(message, kind="rate_limit", retry_after=60)
    if response.status_code >= 500:
        return AdPlatformError(message, kind="transient")
    return AdPlatformError(message, kind="data")


class SnapchatAdsConnector(BaseConnector):
    platform = "snapchat"

    def _token(self):
        if not self.config.get("_access_token"):
            self._require("client_id", "client_secret", "refresh_token")
            response = self._request("POST", TOKEN_URL, _classify, data={
                "grant_type": "refresh_token", "client_id": self.config["client_id"],
                "client_secret": self.config["client_secret"], "refresh_token": self.config["refresh_token"],
            })
            self.config["_access_token"] = response.json()["access_token"]
        return self.config["_access_token"]

    def _get(self, path, params=None):
        self._require("account_external_id")
        return self._request("GET", "%s/%s" % (API, path), _classify, params=params or {},
                             headers={"Authorization": "Bearer %s" % self._token()}).json()

    def check_connection(self):
        account = (self._get("adaccounts/%s" % self.config["account_external_id"]).get("adaccounts") or [{}])[0]
        account = account.get("adaccount", {})
        return {"name": account.get("name"), "currency": account.get("currency"), "timezone": account.get("timezone")}

    def fetch_structure(self):
        campaigns = [{"id": c["campaign"]["id"], "name": c["campaign"].get("name"), "status": c["campaign"].get("status"),
                      "objective": c["campaign"].get("objective")}
                     for c in self._get("adaccounts/%s/campaigns" % self.config["account_external_id"]).get("campaigns", [])]
        ads = []
        for item in self._get("adaccounts/%s/ads" % self.config["account_external_id"]).get("ads", []):
            ad = item["ad"]
            ads.append({"id": ad["id"], "name": ad.get("name"), "adset_id": ad.get("ad_squad_id"),
                        "status": ad.get("status")})
        return {"campaigns": campaigns, "adsets": [], "ads": ads}

    def fetch_insights(self, date_from, date_to):
        zone = pytz.timezone(self.config.get("timezone") or "UTC")
        for start, end in self.date_chunks(self.as_date(date_from), self.as_date(date_to), days=7):
            begin = zone.localize(datetime.combine(start, time.min))
            finish = zone.localize(datetime.combine(end + timedelta(days=1), time.min))
            payload = self._get("adaccounts/%s/stats" % self.config["account_external_id"], {
                "granularity": "DAY", "breakdown": "ad", "fields": "impressions,swipes,spend,conversion_sign_ups",
                "start_time": begin.isoformat(), "end_time": finish.isoformat(),
            })
            for stat in payload.get("timeseries_stats", []):
                for breakdown in (stat.get("timeseries_stat", {}).get("breakdown_stats", {}) or {}).get("ad", []):
                    for point in breakdown.get("timeseries", []):
                        stats = point.get("stats", {})
                        yield NormalizedRow(
                            date=str(point.get("start_time"))[:10], ad_id=breakdown.get("id"),
                            currency=self.config.get("currency"), spend=(stats.get("spend") or 0) / 1_000_000,
                            impressions=stats.get("impressions"), clicks=stats.get("swipes"),
                            conversions=stats.get("conversion_sign_ups"),
                        )
