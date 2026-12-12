import logging

from odoo import api, models
from odoo.addons.wahy_respondio.models.conversation import normalized_phone

from .touchpoint import CLICK_ID_PLATFORM

_logger = logging.getLogger(__name__)


def _dig(payload, *path):
    value = payload
    for key in path:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


class WahyConversation(models.Model):
    _inherit = "wahy.conversation"

    @api.model
    def _respondio_ingest(self, payload):
        """After the message is stored, keep the ad referral that WhatsApp click-to-chat
        ads attach to the first message (ad id, headline, click id), when present."""
        status = super()._respondio_ingest(payload)
        if status == "recorded":
            try:
                with self.env.cr.savepoint():
                    self._mi_store_referral(payload)
            except Exception:  # noqa: BLE001 - marketing data must never block message intake
                _logger.warning("Respond.io referral could not be stored", exc_info=True)
        return status

    @api.model
    def _mi_store_referral(self, payload):
        if not isinstance(payload, dict):
            return
        message = payload.get("message") if isinstance(payload.get("message"), dict) else {}
        referral = (_dig(message, "message", "referral") or message.get("referral") or payload.get("referral")
                    or _dig(payload, "contact", "referral"))
        contact = payload.get("contact") if isinstance(payload.get("contact"), dict) else {}
        custom = {}
        for field in contact.get("custom_fields") or contact.get("customFields") or []:
            if isinstance(field, dict) and field.get("name"):
                custom[str(field["name"]).lower()] = field.get("value")
        params = {}
        if isinstance(referral, dict):
            params.update({
                "source_id": referral.get("source_id") or referral.get("sourceId") or referral.get("ad_id"),
                "headline": referral.get("headline"),
                "source_url": referral.get("source_url") or referral.get("sourceUrl"),
                "ctwa_clid": referral.get("ctwa_clid") or referral.get("ctwaClid"),
            })
            source_type = str(referral.get("source_type") or referral.get("sourceType") or "").lower()
            if source_type and source_type not in ("ad", "ads"):
                params.pop("source_id")
        for key in ("utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term", "campaign_id", "ad_id",
                    *CLICK_ID_PLATFORM):
            if custom.get(key):
                params[key] = custom[key]
        if not any(params.values()):
            return
        phone = normalized_phone(contact.get("phone")) if isinstance(contact.get("phone"), str) else False
        family = self.env["wahy.family"].sudo().search([("respondio_phone", "=", phone)], limit=2) if phone else None
        if not family or len(family) != 1:
            return
        if params.get("source_id") and not params.get("utm_source"):
            params["utm_source"] = "facebook"
        Touch = self.env["wahy.mi.touchpoint"].sudo()
        click = params.get("ctwa_clid")
        if click and Touch.search_count([("family_id", "=", family.id), ("click_id", "=", click)], limit=1):
            return
        Touch._from_params(family, params, "respondio")
