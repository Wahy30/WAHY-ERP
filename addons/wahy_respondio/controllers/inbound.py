import base64
import hashlib
import hmac
import json
import os
import re

from odoo import http
from odoo.http import request


MAX_PAYLOAD = 256 * 1024


def valid_signature(raw, signature, secret):
    if not signature or len(signature) > 200:
        return False
    signature = signature.strip()
    expected = hmac.digest(secret.encode(), raw, hashlib.sha256)
    if re.fullmatch("[0-9a-fA-F]{64}", signature):
        given = bytes.fromhex(signature)
    else:
        try:
            given = base64.b64decode(signature + "=" * (-len(signature) % 4), altchars=b"-_", validate=True)
        except ValueError:
            return False
    return hmac.compare_digest(given, expected)


class WahyRespondio(http.Controller):
    @http.route("/wahy/respondio/webhook", type="http", auth="public", methods=["POST"],
                csrf=False, max_content_length=MAX_PAYLOAD)
    def respondio_webhook(self):
        secret = os.environ.get("WAHY_RESPONDIO_WEBHOOK_SECRET")
        if not secret:
            raise request.not_found()
        http_request = request.httprequest
        if http_request.content_length is not None and http_request.content_length > MAX_PAYLOAD:
            return request.make_json_response({"status": "too_large"}, status=413)
        raw = http_request.get_data()
        if len(raw) > MAX_PAYLOAD:
            return request.make_json_response({"status": "too_large"}, status=413)
        if not valid_signature(raw, http_request.headers.get("X-Webhook-Signature"), secret):
            return request.make_json_response({"status": "unauthorized"}, status=401)
        try:
            payload = json.loads(raw)
        except (ValueError, RecursionError):
            return request.make_json_response({"status": "invalid_json"}, status=400)
        status = request.env["wahy.conversation"].sudo()._respondio_ingest(payload)
        return request.make_json_response({"status": status})
