import hashlib
import hmac
import json
import logging
import time

from odoo import _, http
from odoo.http import request

_logger = logging.getLogger(__name__)
EVENTS = {"meeting.participant_joined", "meeting.participant_left", "meeting.ended"}


class WahyZoomWebhook(http.Controller):
    """Receives Zoom's join and leave notices for lesson meetings."""

    @http.route("/wahy/zoom/webhook", type="http", auth="public", methods=["POST"], csrf=False, save_session=False)
    def zoom_webhook(self, **_kwargs):
        raw = request.httprequest.get_data()
        companies = request.env["res.company"].sudo().search([("wahy_zoom_webhook_secret", "!=", False)])
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            return request.make_json_response({}, status=400)
        if body.get("event") == "endpoint.url_validation":
            plain = (body.get("payload") or {}).get("plainToken") or ""
            for company in companies:
                secret = company.wahy_zoom_webhook_secret.encode()
                return request.make_json_response({
                    "plainToken": plain,
                    "encryptedToken": hmac.new(secret, plain.encode(), hashlib.sha256).hexdigest(),
                })
            return request.make_json_response({}, status=403)
        stamp = request.httprequest.headers.get("x-zm-request-timestamp", "")
        signature = request.httprequest.headers.get("x-zm-signature", "")
        try:
            fresh = abs(time.time() - int(stamp)) < 300
        except ValueError:
            fresh = False
        message = b"v0:" + stamp.encode() + b":" + raw
        valid = fresh and any(
            hmac.compare_digest(signature, "v0=" + hmac.new(c.wahy_zoom_webhook_secret.encode(), message,
                                                             hashlib.sha256).hexdigest())
            for c in companies)
        if not valid:
            return request.make_json_response({}, status=401)
        if body.get("event") in EVENTS:
            try:
                request.env["wahy.meeting.event"].sudo()._wahy_record_zoom(body)
            except Exception:  # noqa: BLE001 - always answer Zoom, keep the error in the log
                _logger.exception("Could not record a Zoom meeting notice")
        return request.make_json_response({})

    @http.route("/wahy/zoom/teacher", type="http", auth="user", methods=["GET"])
    def zoom_teacher_connected(self, code=None, state=None, **_kwargs):
        """Zoom sends the teacher back here after they allow the academy's app on their own account."""
        teacher_id, _sep, _digest = (state or "").partition(".")
        teacher = request.env["wahy.teacher"].sudo().browse(int(teacher_id)) if teacher_id.isdigit() else None
        if not teacher or not teacher.exists() or not code or not hmac.compare_digest(
                state, teacher._wahy_zoom_state()):
            return request.make_response(_("This Zoom link is not valid."), status=400)
        teacher.with_user(request.env.user)._wahy_check_own_or_manager()
        teacher._wahy_zoom_finish_connect(code)
        return request.redirect(f"/odoo/wahy.teacher/{teacher.id}")
