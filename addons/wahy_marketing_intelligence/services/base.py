"""Read-only clients for the advertising platforms.

The clients never write to an ad platform: they only read account details, the
campaign structure and daily insights. They return plain dictionaries so they can
be tested without Odoo and without network access (a fake ``session`` is injected).
Secrets are passed in ``config`` and are never included in error messages.
"""
import logging
import time
from datetime import date, timedelta

import requests

_logger = logging.getLogger(__name__)

# Fields of one normalized daily row, shared by every platform and the CSV import.
ROW_FIELDS = (
    "date", "campaign_id", "campaign_name", "campaign_status", "objective",
    "adset_id", "adset_name", "ad_id", "ad_name", "creative_name", "country_code",
    "currency", "spend", "impressions", "reach", "clicks", "messages", "leads", "conversions",
)
NUMERIC_FIELDS = ("spend", "impressions", "reach", "clicks", "messages", "leads", "conversions")


def NormalizedRow(**values):
    row = {field: values.get(field) for field in ROW_FIELDS}
    for field in NUMERIC_FIELDS:
        row[field] = float(row[field] or 0.0)
    for field in ("campaign_id", "adset_id", "ad_id"):
        row[field] = str(row[field]) if row[field] not in (None, "", False) else False
    row["country_code"] = (row["country_code"] or "").strip().upper()[:2] or False
    return row


class AdPlatformError(Exception):
    """kind: auth (token expired or revoked), permission, rate_limit, transient, config, data."""

    def __init__(self, message, kind="transient", retry_after=None):
        super().__init__(message)
        self.kind = kind
        self.retry_after = retry_after


class BaseConnector:
    platform = None
    timeout = 60
    max_retries = 3

    def __init__(self, config, session=None, sleep=time.sleep):
        self.config = dict(config or {})
        self.session = session or requests.Session()
        self.sleep = sleep

    # -- helpers ---------------------------------------------------------
    def _require(self, *keys):
        missing = [key for key in keys if not self.config.get(key)]
        if missing:
            raise AdPlatformError("Missing connection settings: %s" % ", ".join(missing), kind="config")

    def _request(self, method, url, classify, **kwargs):
        """Send a request with retries on rate limits and transient errors.

        ``classify(response)`` returns None when the response is usable, or an
        AdPlatformError describing it.
        """
        kwargs.setdefault("timeout", self.timeout)
        last_error = None
        for attempt in range(self.max_retries + 1):
            try:
                response = self.session.request(method, url, **kwargs)
            except requests.RequestException as exc:
                last_error = AdPlatformError("Network error: %s" % type(exc).__name__, kind="transient")
            else:
                error = classify(response)
                if error is None:
                    return response
                last_error = error
                if error.kind not in ("rate_limit", "transient"):
                    raise error
            if attempt < self.max_retries:
                wait = last_error.retry_after or min(60, 5 * (2 ** attempt))
                _logger.info("%s: %s, retrying in %ss", self.platform, last_error.kind, wait)
                self.sleep(wait)
        raise last_error

    @staticmethod
    def date_chunks(date_from, date_to, days=7):
        start = date_from
        while start <= date_to:
            end = min(date_to, start + timedelta(days=days - 1))
            yield start, end
            start = end + timedelta(days=1)

    @staticmethod
    def as_date(value):
        return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])

    # -- interface -------------------------------------------------------
    def check_connection(self):
        """Return {'name', 'currency', 'timezone'} for the ad account."""
        raise NotImplementedError

    def fetch_structure(self):
        """Return {'campaigns': [...], 'adsets': [...], 'ads': [...]} with platform ids."""
        return {"campaigns": [], "adsets": [], "ads": []}

    def fetch_insights(self, date_from, date_to):
        """Yield normalized daily rows between the two dates (inclusive, account time zone)."""
        raise NotImplementedError
