import base64
import hashlib
import hmac
from unittest.mock import patch

import requests

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged

from ..controllers.inbound import valid_signature


@tagged("post_install", "-at_install")
class TestWahyRespondio(TransactionCase):
    def setUp(self):
        super().setUp()
        self.family = self.env["wahy.family"].create({"name": "Synthetic family", "phone": "+1 202-555-0123"})
        self.messages = self.env["wahy.conversation"]
        self.payload = {
            "event_type": "message.received",
            "event_id": "synthetic-event",
            "contact": {"phone": "+12025550123"},
            "channel": {"source": "whatsapp"},
            "message": {"messageId": "synthetic-message", "message": {"type": "text", "text": "Synthetic message"}},
        }

    def test_signature_uses_exact_body_and_rejects_invalid_values(self):
        raw = b'{"event_type":"message.received"}'
        mac = hmac.digest(b"synthetic secret", raw, hashlib.sha256)
        for signature in (mac.hex(), base64.b64encode(mac).decode()):
            self.assertTrue(valid_signature(raw, signature, "synthetic secret"))
            self.assertFalse(valid_signature(raw + b" ", signature, "synthetic secret"))
        self.assertFalse(valid_signature(raw, "invalid", "synthetic secret"))

    def test_ingestion_deduplicates_and_rejects_ambiguous_recipients(self):
        self.assertEqual(self.messages._respondio_ingest(self.payload), "recorded")
        self.assertEqual(self.messages._respondio_ingest(self.payload), "duplicate")
        row = self.messages.search([("provider_id", "=", "synthetic-message")])
        self.assertEqual(row.family_id, self.family)
        self.assertEqual(row.direction, "in")
        self.env["wahy.family"].create({"name": "Duplicate family", "phone": "+12025550123"})
        second = {**self.payload, "message": {**self.payload["message"], "messageId": "second-id"}}
        self.assertEqual(self.messages._respondio_ingest(second), "ignored")

    def test_queue_checks_consent_window_and_prevents_payload_mutation(self):
        outgoing = self.messages.create({
            "name": "Synthetic draft", "family_id": self.family.id,
            "channel": "whatsapp", "direction": "out", "body": "Test reply",
        })
        with patch.dict("os.environ", WAHY_RESPONDIO_SEND_ENABLED="1", WAHY_RESPONDIO_API_TOKEN="fake",
                        WAHY_RESPONDIO_WHATSAPP_CHANNEL_ID="123"):
            with self.assertRaises(UserError):
                outgoing.action_queue_respondio()
            self.messages._respondio_ingest(self.payload)
            self.family.contact_opt_out = True
            with self.assertRaises(UserError):
                outgoing.action_queue_respondio()
            self.family.contact_opt_out = False
            outgoing.action_queue_respondio()
        self.assertEqual(outgoing.provider_state, "queued")
        with self.assertRaises(UserError):
            outgoing.write({"body": "Another reply"})
        with self.assertRaises(AccessError):
            outgoing.write({"provider_state": "sent"})
        self.family.phone = "+12025550124"
        self.assertEqual(outgoing._respondio_send_block(fields.Datetime.now()), "phone_changed")

    def test_sender_has_no_automatic_retry_on_uncertain_delivery(self):
        phone = "+12025550123"
        with patch("requests.post", side_effect=requests.Timeout()) as mock:
            result = self.messages._respondio_post(("fake", 123), phone, "Test reply")
        mock.assert_called_once()
        self.assertEqual(result["provider_state"], "unknown")
        with patch("requests.post") as mock:
            mock.return_value.status_code = 200
            mock.return_value.json.return_value = {"messageId": "external-id"}
            result = self.messages._respondio_post(("fake", 123), phone, "Test reply")
        self.assertEqual(result["provider_id"], "external-id")
        self.assertFalse(mock.call_args.kwargs["allow_redirects"])
