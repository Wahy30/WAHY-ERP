import os
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import requests
from psycopg2.errors import UniqueViolation

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


def normalized_phone(value):
    value = re.sub(r"[ ().-]", "", value or "")
    return value if re.fullmatch(r"\+[1-9][0-9]{6,14}", value) else False


def object_or_empty(value):
    return value if isinstance(value, dict) else {}


def scalar_id(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return False
    value = str(value).strip()
    return value if 0 < len(value) <= 100 else False


def message_time(value, now):
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            seconds = value / 1000 if value >= 10**12 else value
            parsed = datetime.fromtimestamp(seconds, timezone.utc)
        elif isinstance(value, str):
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is None:
                return now
        else:
            return now
        return min(now, parsed.astimezone(timezone.utc).replace(tzinfo=None))
    except (OverflowError, ValueError, OSError):
        return now


class WahyFamily(models.Model):
    _inherit = "wahy.family"

    respondio_phone = fields.Char(compute="_compute_respondio_phone", store=True, index=True)

    @api.depends("phone")
    def _compute_respondio_phone(self):
        for family in self:
            family.respondio_phone = normalized_phone(family.phone)


class WahyConversation(models.Model):
    _inherit = "wahy.conversation"

    provider_id = fields.Char(copy=False, readonly=True, index=True)
    provider = fields.Selection([("respondio", "Respond.io")], copy=False, readonly=True)
    provider_state = fields.Selection([
        ("queued", "Queued"), ("sending", "Sending"), ("sent", "Accepted by Respond.io"),
        ("blocked", "Blocked"), ("failed", "Rejected"), ("unknown", "Delivery Unconfirmed"),
    ], copy=False, readonly=True, index=True)
    provider_error = fields.Char(copy=False, readonly=True)
    provider_started_at = fields.Datetime(copy=False, readonly=True)
    provider_phone = fields.Char(copy=False, readonly=True, groups="base.group_system")

    _provider_message_unique = models.Constraint(
        "UNIQUE(provider, provider_id)", "This Respond.io message already exists."
    )

    _provider_fields = {
        "provider", "provider_id", "provider_state", "provider_error", "provider_started_at", "provider_phone",
    }
    _queued_content_fields = {"family_id", "channel", "direction", "body", "occurred_at"}

    @api.model_create_multi
    def create(self, vals_list):
        if self._provider_fields.intersection(
            key.removeprefix("default_") for key in self.env.context if key.startswith("default_")
        ) or any(self._provider_fields.intersection(vals) for vals in vals_list):
            raise AccessError(_("Respond.io delivery fields are managed by the integration."))
        return super().create(vals_list)

    def write(self, vals):
        if self._provider_fields.intersection(vals):
            raise AccessError(_("Respond.io delivery fields are managed by the integration."))
        if self._queued_content_fields.intersection(vals) and any(self.mapped("provider")):
            raise UserError(_("Messages recorded or queued by Respond.io cannot be edited."))
        return super().write(vals)

    @api.model
    def _respondio_ingest(self, payload):
        payload = object_or_empty(payload)
        message = object_or_empty(payload.get("message"))
        content = object_or_empty(message.get("message"))
        contact = object_or_empty(payload.get("contact"))
        channel = object_or_empty(payload.get("channel"))
        sender = object_or_empty(message.get("sender") or payload.get("sender"))
        event = payload.get("event_type") or payload.get("eventType")
        traffic = message.get("traffic")
        if event == "message.received" or isinstance(event, str) and event.startswith("message") and traffic == "incoming":
            direction = "in"
        elif event == "message.sent" or isinstance(event, str) and event.startswith("message") and traffic == "outgoing":
            direction = "out"
        else:
            return "ignored"
        if direction == "out" and sender.get("source") == "api":
            return "ignored"
        external_id = scalar_id(message.get("messageId") or message.get("id") or content.get("messageId"))
        event_id = scalar_id(payload.get("event_id") or payload.get("eventId"))
        phone = normalized_phone(contact.get("phone")) if isinstance(contact.get("phone"), str) else False
        if not phone or not (external_id or event_id):
            return "ignored"
        if not external_id:
            external_id = "event:" + event_id
        if self.search_count([("provider", "=", "respondio"), ("provider_id", "=", external_id)], limit=1):
            return "duplicate"
        family = self.env["wahy.family"].search([("respondio_phone", "=", phone)], limit=2)
        if len(family) != 1:
            return "ignored"
        source = str(channel.get("source") or message.get("channelSource") or content.get("channelSource") or "").lower()
        channel_key = next((key for key in ("whatsapp", "instagram", "messenger") if key in source), "other")
        if "facebook" in source:
            channel_key = "messenger"
        body = content.get("text")
        vals = {
            "name": _("Respond.io Conversation"), "family_id": family.id, "channel": channel_key,
            "direction": direction, "occurred_at": message_time(message.get("timestamp") or payload.get("timestamp"), fields.Datetime.now()),
            "body": body.strip()[:4000] if isinstance(body, str) and body.strip() else _("[Non-text message]"),
            "provider": "respondio", "provider_id": external_id, "provider_state": "sent",
            "provider_phone": phone,
        }
        try:
            with self.env.cr.savepoint():
                super(WahyConversation, self.with_context(tracking_disable=True)).create(vals)
        except UniqueViolation as exc:
            if exc.diag.constraint_name != "wahy_conversation_provider_message_unique":
                raise
            return "duplicate"
        return "recorded"

    def _respondio_send_block(self, now):
        self.ensure_one()
        family = self.family_id
        if not family.respondio_phone or family._contact_is_blocked("phone", family.respondio_phone):
            return "family_unavailable"
        if self.provider_phone and self.provider_phone != family.respondio_phone:
            return "phone_changed"
        if self.env["wahy.family"].sudo().search_count([("respondio_phone", "=", family.respondio_phone)], limit=2) != 1:
            return "ambiguous_phone"
        if not self.sudo().search_count([
            ("family_id", "=", family.id), ("provider", "=", "respondio"), ("direction", "=", "in"),
            ("channel", "=", "whatsapp"), ("provider_phone", "=", family.respondio_phone),
            ("occurred_at", ">", now - timedelta(hours=24)), ("occurred_at", "<=", now),
        ], limit=1):
            return "whatsapp_window_closed"
        return False

    def action_queue_respondio(self):
        self.ensure_one()
        self.check_access("write")
        if not self._respondio_settings():
            raise UserError(_("Respond.io sending is disabled or its server credentials are incomplete."))
        if self.provider or self.direction != "out" or self.channel != "whatsapp" or not 0 < len(self.body.strip()) <= 4000:
            raise UserError(_("Only a new outgoing WhatsApp text message can be queued."))
        block = self.sudo()._respondio_send_block(fields.Datetime.now())
        if block:
            raise UserError(_("Sending blocked: %(reason)s", reason=block))
        return super(WahyConversation, self.sudo().with_context({})).write({
            "provider": "respondio", "provider_state": "queued", "provider_phone": self.family_id.respondio_phone,
        })

    @api.model
    def _respondio_settings(self):
        token = os.environ.get("WAHY_RESPONDIO_API_TOKEN")
        channel = os.environ.get("WAHY_RESPONDIO_WHATSAPP_CHANNEL_ID", "")
        if os.environ.get("WAHY_RESPONDIO_SEND_ENABLED") == "1" and token and re.fullmatch("[1-9][0-9]{0,15}", channel):
            return token, int(channel)
        return False

    @api.model
    def _cron_dispatch_respondio(self):
        settings = self._respondio_settings()
        if not settings:
            return
        system = self.sudo()
        cron = self.env["ir.cron"]
        now = fields.Datetime.now()
        stale = system.search([
            ("provider_state", "=", "sending"), ("provider_started_at", "<", now - timedelta(minutes=10)),
        ])
        super(WahyConversation, stale).write({"provider_state": "unknown", "provider_error": "delivery_unconfirmed"})
        to_send = system.search([("provider_state", "=", "queued")], order="id", limit=30)
        cron._commit_progress(remaining=len(to_send))
        for record in to_send:
            # Persist the claim before contacting a service with no verified
            # idempotency key. A crash after this point requires reconciliation.
            record = record.try_lock_for_update().filtered_domain([("provider_state", "=", "queued")])
            if not record:
                cron._commit_progress(1)
                continue
            block = record._respondio_send_block(fields.Datetime.now())
            if block:
                super(WahyConversation, record).write({"provider_state": "blocked", "provider_error": block})
            else:
                super(WahyConversation, record).write({
                    "provider_state": "sending", "provider_started_at": fields.Datetime.now(),
                })
                phone, body = record.provider_phone, record.body
                cron._commit_progress()
                result = record._respondio_post(settings, phone, body)
                super(WahyConversation, record).write(result)
            if not cron._commit_progress(1):
                break

    @api.model
    def _respondio_post(self, settings, phone, body):
        token, channel = settings
        url = "https://api.respond.io/v2/contact/phone:" + quote(phone, safe="") + "/message"
        try:
            response = requests.post(url, json={
                "channelId": channel, "message": {"type": "text", "text": body.strip()},
            }, headers={"Authorization": "Bearer " + token, "Accept": "application/json"},
                timeout=(4, 12), allow_redirects=False)
        except requests.RequestException:
            return {"provider_state": "unknown", "provider_error": "network_unconfirmed"}
        code = response.status_code
        if 400 <= code < 500:
            return {"provider_state": "failed", "provider_error": "http_" + str(code)}
        if not 200 <= code < 300:
            return {"provider_state": "unknown", "provider_error": "http_" + str(code)}
        try:
            provider_id = scalar_id(object_or_empty(response.json()).get("messageId"))
        except ValueError:
            provider_id = False
        return {"provider_state": "sent", "provider_id": provider_id, "provider_error": False}
