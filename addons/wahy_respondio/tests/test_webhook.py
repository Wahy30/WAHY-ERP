import hashlib
import hmac
import json
from unittest.mock import patch

from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestWahyRespondioWebhook(HttpCase):
    def test_signed_raw_body_is_stored_once(self):
        path = "/wahy/respondio/webhook"
        self.env["wahy.family"].create({"name": "Synthetic family", "phone": "+12025550123"})
        payload = {
            "event_type": "message.received",
            "contact": {"phone": "+12025550123"},
            "channel": {"source": "whatsapp"},
            "message": {"messageId": "synthetic-http-webhook", "message": {"text": "Synthetic text"}},
        }
        body = json.dumps(payload).encode()
        signature = hmac.new(b"synthetic test secret", body, hashlib.sha256).hexdigest()
        with patch.dict("os.environ", WAHY_RESPONDIO_WEBHOOK_SECRET="synthetic test secret"):
            headers = {"Content-Type": "application/json", "X-Webhook-Signature": signature}
            self.assertEqual(self.url_open(path, data=body + b" ", headers=headers).status_code, 401)
            self.assertEqual(self.url_open(path, data=body, headers=headers).json(), {"status": "recorded"})
            self.assertEqual(self.url_open(path, data=body, headers=headers).json(), {"status": "duplicate"})
        with patch.dict("os.environ", WAHY_RESPONDIO_WEBHOOK_SECRET=""):
            self.assertEqual(self.url_open(path, data=body, headers=headers).status_code, 404)
