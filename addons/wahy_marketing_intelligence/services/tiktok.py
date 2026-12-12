"""TikTok API for Business reporting (v1.3), read only. Built from the official
documentation; it has not been tried against a live TikTok account yet."""
import json

from .base import AdPlatformError, BaseConnector, NormalizedRow

DEFAULT_VERSION = "v1.3"
AUTH_CODES = {40001, 40100, 40102, 40104, 40105}
RATE_CODES = {40016, 40133, 51021, 61000}


def _classify(response):
    if response.status_code >= 500:
        return AdPlatformError("TikTok error %s" % response.status_code, kind="transient")
    try:
        payload = response.json()
    except ValueError:
        return AdPlatformError("TikTok returned an unreadable answer.", kind="transient")
    code = payload.get("code")
    if code in (0, None) and response.status_code < 400:
        return None
    message = "TikTok error %s: %s" % (code, payload.get("message"))
    if code in AUTH_CODES or response.status_code == 401:
        return AdPlatformError(message, kind="auth")
    if code in RATE_CODES or response.status_code == 429:
        return AdPlatformError(message, kind="rate_limit", retry_after=60)
    return AdPlatformError(message, kind="data")


class TikTokAdsConnector(BaseConnector):
    platform = "tiktok"

    def _get(self, path, params):
        self._require("access_token", "account_external_id")
        url = "https://business-api.tiktok.com/open_api/%s/%s" % (self.config.get("api_version") or DEFAULT_VERSION, path)
        params = {key: json.dumps(value) if isinstance(value, (list, dict)) else value for key, value in params.items()}
        response = self._request("GET", url, _classify, params=params,
                                 headers={"Access-Token": self.config["access_token"]})
        return response.json().get("data") or {}

    def check_connection(self):
        data = self._get("advertiser/info/", {"advertiser_ids": [str(self.config["account_external_id"])]})
        info = (data.get("list") or [{}])[0]
        return {"name": info.get("name"), "currency": info.get("currency"), "timezone": info.get("timezone")}

    def fetch_insights(self, date_from, date_to):
        for start, end in self.date_chunks(self.as_date(date_from), self.as_date(date_to), days=30):
            page = 1
            while True:
                data = self._get("report/integrated/get/", {
                    "advertiser_id": str(self.config["account_external_id"]), "report_type": "BASIC",
                    "data_level": "AUCTION_AD", "dimensions": ["ad_id", "stat_time_day"],
                    "metrics": ["campaign_id", "campaign_name", "adgroup_id", "adgroup_name", "ad_name", "spend",
                                "impressions", "reach", "clicks", "conversion", "currency"],
                    "start_date": start.isoformat(), "end_date": end.isoformat(),
                    "page": page, "page_size": 1000,
                })
                for item in data.get("list", []):
                    dims, metrics = item.get("dimensions", {}), item.get("metrics", {})
                    yield NormalizedRow(
                        date=str(dims.get("stat_time_day"))[:10], ad_id=dims.get("ad_id"),
                        campaign_id=metrics.get("campaign_id"), campaign_name=metrics.get("campaign_name"),
                        adset_id=metrics.get("adgroup_id"), adset_name=metrics.get("adgroup_name"),
                        ad_name=metrics.get("ad_name"), currency=metrics.get("currency") or self.config.get("currency"),
                        spend=metrics.get("spend"), impressions=metrics.get("impressions"), reach=metrics.get("reach"),
                        clicks=metrics.get("clicks"), conversions=metrics.get("conversion"),
                    )
                info = data.get("page_info") or {}
                if page >= (info.get("total_page") or 1):
                    break
                page += 1
