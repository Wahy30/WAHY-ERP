from .base import AdPlatformError, NormalizedRow
from .google import GoogleAdsConnector
from .meta import MetaAdsConnector
from .snapchat import SnapchatAdsConnector
from .tiktok import TikTokAdsConnector

CONNECTORS = {
    "meta": MetaAdsConnector,
    "google": GoogleAdsConnector,
    "tiktok": TikTokAdsConnector,
    "snapchat": SnapchatAdsConnector,
}
