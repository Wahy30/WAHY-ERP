from odoo import fields

PLATFORMS = [
    ("meta", "Meta (Facebook / Instagram)"),
    ("google", "Google Ads"),
    ("tiktok", "TikTok Ads"),
    ("snapchat", "Snapchat Ads"),
    ("other", "Other Platform"),
]
TOUCH_PLATFORMS = PLATFORMS + [
    ("organic", "Organic / Social"),
    ("referral", "Referral"),
    ("direct", "Direct / WhatsApp"),
    ("unknown", "Unknown"),
]
EVIDENCE = [
    ("ad", "Exact ad"),
    ("campaign", "Campaign"),
    ("platform", "Platform only"),
    ("none", "No evidence"),
]
EVIDENCE_RANK = {"ad": 3, "campaign": 2, "platform": 1, "none": 0}
CLICK_ID_PLATFORM = {
    "fbclid": "meta", "ctwa_clid": "meta", "gclid": "google", "gbraid": "google", "wbraid": "google",
    "ttclid": "tiktok", "sccid": "snapchat", "scclid": "snapchat",
}
UTM_SOURCE_PLATFORM = {
    "facebook": "meta", "fb": "meta", "instagram": "meta", "ig": "meta", "meta": "meta", "messenger": "meta",
    "google": "google", "adwords": "google", "youtube": "google", "tiktok": "tiktok", "snapchat": "snapchat",
    "snap": "snapchat",
}

P = "wahy_marketing_intelligence."
PARAMS = {
    "attribution_model": (P + "attribution_model", "first"),
    "attribution_window": (P + "attribution_window_days", 30),
    "min_evidence": (P + "min_evidence", "campaign"),
    "lookback_days": (P + "lookback_days", 28),
    "history_days": (P + "history_days", 90),
    "meta_api_version": (P + "meta_api_version", "v27.0"),
    "google_api_version": (P + "google_api_version", "v26"),
    "commission_percent": (P + "commission_percent", 0.0),
    "gateway_fee_percent": (P + "gateway_fee_percent", 0.0),
    "overhead_monthly": (P + "overhead_monthly", 0.0),
    "service_cost_per_student": (P + "service_cost_per_student", 0.0),
    "min_sample": (P + "min_sample", 10),
    "followup_hours": (P + "followup_hours", 24),
    "other_marketing_monthly": (P + "other_marketing_monthly", 0.0),
}


def get_param(env, key):
    name, default = PARAMS[key]
    value = env["ir.config_parameter"].sudo().get_str(name)
    if value in (None, False, ""):
        return default
    if isinstance(default, bool):
        return value in ("1", "True", "true")
    if isinstance(default, int) and not isinstance(default, bool):
        try:
            return int(float(value))
        except ValueError:
            return default
    if isinstance(default, float):
        try:
            return float(value)
        except ValueError:
            return default
    return value


def month_start(value):
    return fields.Date.start_of(fields.Date.to_date(value), "month")


def safe_div(numerator, denominator):
    return numerator / denominator if denominator else None


MI_ALL = ("base.group_system,wahy_marketing_intelligence.group_mi_executive,"
          "wahy_marketing_intelligence.group_mi_marketing_user,wahy_marketing_intelligence.group_mi_sales_user,"
          "wahy_marketing_intelligence.group_mi_accountant")
MI_FINANCE = ("base.group_system,wahy_marketing_intelligence.group_mi_executive,"
              "wahy_marketing_intelligence.group_mi_accountant")
MI_MANAGERS = ("base.group_system,wahy_marketing_intelligence.group_mi_executive,"
               "wahy_marketing_intelligence.group_mi_marketing_manager")
