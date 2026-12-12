"""Meta (Facebook and Instagram) Marketing API, read only.

Needs a token with the ``ads_read`` permission only (a System User token from
Business Settings is recommended because it does not expire every 60 days).
"""
import json

from .base import AdPlatformError, BaseConnector, NormalizedRow

DEFAULT_VERSION = "v27.0"
AUTH_CODES = {102, 190, 463, 467}
PERMISSION_CODES = {10, 200, 270, 294}
RATE_CODES = {4, 17, 32, 613, 80000, 80001, 80002, 80003, 80004, 80005, 80006, 80008, 80014}
MESSAGE_ACTIONS = (
    "onsite_conversion.messaging_conversation_started_7d",
    "onsite_conversion.total_messaging_connection",
)
LEAD_ACTIONS = ("lead", "onsite_conversion.lead_grouped", "offsite_conversion.fb_pixel_lead", "leadgen_grouped")
DEFAULT_CONVERSION_ACTIONS = (
    "offsite_conversion.fb_pixel_complete_registration",
    "offsite_conversion.fb_pixel_purchase",
    "complete_registration",
)
INSIGHT_FIELDS = (
    "date_start,campaign_id,campaign_name,adset_id,adset_name,ad_id,ad_name,"
    "spend,impressions,reach,clicks,actions,account_currency"
)


def _classify(response):
    if response.status_code < 400:
        return None
    try:
        error = response.json().get("error", {})
    except ValueError:
        error = {}
    code = error.get("code")
    message = "Meta error %s: %s" % (code or response.status_code, error.get("message") or response.reason)
    if code in AUTH_CODES or response.status_code == 401:
        return AdPlatformError(message, kind="auth")
    if code in PERMISSION_CODES or response.status_code == 403:
        return AdPlatformError(message, kind="permission")
    if code in RATE_CODES or response.status_code == 429:
        return AdPlatformError(message, kind="rate_limit", retry_after=60)
    if response.status_code >= 500 or error.get("is_transient"):
        return AdPlatformError(message, kind="transient")
    return AdPlatformError(message, kind="data")


def _action_total(actions, names):
    total = 0.0
    for action in actions or []:
        if action.get("action_type") in names:
            try:
                total += float(action.get("value") or 0)
            except (TypeError, ValueError):
                continue
    return total


def targeting_summary(targeting):
    targeting = targeting or {}
    parts = []
    geo = targeting.get("geo_locations") or {}
    if geo.get("countries"):
        parts.append("Countries: " + ", ".join(geo["countries"]))
    if targeting.get("age_min") or targeting.get("age_max"):
        parts.append("Age: %s-%s" % (targeting.get("age_min") or "", targeting.get("age_max") or ""))
    genders = {1: "Men", 2: "Women"}
    if targeting.get("genders"):
        parts.append("Gender: " + ", ".join(genders.get(g, str(g)) for g in targeting["genders"]))
    if targeting.get("locales"):
        parts.append("Languages: %s" % len(targeting["locales"]))
    return "; ".join(parts)


class MetaAdsConnector(BaseConnector):
    platform = "meta"

    @property
    def base_url(self):
        return "https://graph.facebook.com/%s" % (self.config.get("api_version") or DEFAULT_VERSION)

    @property
    def account_node(self):
        account = str(self.config.get("account_external_id") or "").strip()
        return account if account.startswith("act_") else "act_" + account

    def _get(self, path, params):
        self._require("access_token", "account_external_id")
        params = dict(params, access_token=self.config["access_token"])
        return self._request("GET", "%s/%s" % (self.base_url, path), _classify, params=params).json()

    def _paged(self, path, params):
        payload = self._get(path, params)
        while True:
            yield from payload.get("data", [])
            next_url = (payload.get("paging") or {}).get("next")
            if not next_url:
                return
            # The next link already holds the query, including the token.
            payload = self._request("GET", next_url, _classify).json()

    def check_connection(self):
        data = self._get(self.account_node, {"fields": "name,currency,timezone_name,account_status"})
        return {"name": data.get("name"), "currency": data.get("currency"),
                "timezone": data.get("timezone_name"), "status": data.get("account_status")}

    def fetch_structure(self):
        campaigns = [
            {"id": c["id"], "name": c.get("name"), "status": c.get("effective_status") or c.get("status"),
             "objective": c.get("objective")}
            for c in self._paged(self.account_node + "/campaigns",
                                 {"fields": "id,name,status,effective_status,objective", "limit": 500})
        ]
        adsets = [
            {"id": a["id"], "name": a.get("name"), "campaign_id": a.get("campaign_id"),
             "status": a.get("effective_status") or a.get("status"),
             "targeting_summary": targeting_summary(a.get("targeting"))}
            for a in self._paged(self.account_node + "/adsets",
                                 {"fields": "id,name,campaign_id,status,effective_status,targeting", "limit": 500})
        ]
        ads = []
        for ad in self._paged(self.account_node + "/ads",
                              {"fields": "id,name,adset_id,campaign_id,status,effective_status,creative{name,title,body}",
                               "limit": 500}):
            creative = ad.get("creative") or {}
            ads.append({"id": ad["id"], "name": ad.get("name"), "adset_id": ad.get("adset_id"),
                        "campaign_id": ad.get("campaign_id"), "status": ad.get("effective_status") or ad.get("status"),
                        "creative_name": creative.get("name") or creative.get("title"),
                        "creative_body": (creative.get("body") or "")[:1000]})
        return {"campaigns": campaigns, "adsets": adsets, "ads": ads}

    def fetch_insights(self, date_from, date_to):
        conversion_actions = tuple(self.config.get("conversion_actions") or DEFAULT_CONVERSION_ACTIONS)
        for start, end in self.date_chunks(self.as_date(date_from), self.as_date(date_to), days=7):
            params = {
                "level": "ad", "time_increment": 1, "breakdowns": "country", "limit": 500,
                "fields": INSIGHT_FIELDS,
                "time_range": json.dumps({"since": start.isoformat(), "until": end.isoformat()}),
            }
            for item in self._paged(self.account_node + "/insights", params):
                actions = item.get("actions")
                yield NormalizedRow(
                    date=item.get("date_start"),
                    campaign_id=item.get("campaign_id"), campaign_name=item.get("campaign_name"),
                    adset_id=item.get("adset_id"), adset_name=item.get("adset_name"),
                    ad_id=item.get("ad_id"), ad_name=item.get("ad_name"),
                    country_code=item.get("country"), currency=item.get("account_currency"),
                    spend=item.get("spend"), impressions=item.get("impressions"), reach=item.get("reach"),
                    clicks=item.get("clicks"),
                    messages=max(_action_total(actions, (name,)) for name in MESSAGE_ACTIONS),
                    leads=max(_action_total(actions, (name,)) for name in LEAD_ACTIONS),
                    conversions=_action_total(actions, conversion_actions),
                )
