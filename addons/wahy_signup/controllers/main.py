import hashlib
import json
import logging

import pytz

from odoo import fields, http
from odoo.http import request

from odoo.addons.wahy_inbox_agents.models.booking_request import english_label

from ..models.preferred import clean_prefs
from ..models.signup import CONSENT_AGE, HEARD, LEVELS, PREFS, SignupError

_logger = logging.getLogger(__name__)
MAX_BODY = 64 * 1024


def _ip_hash():
    secret = request.env["ir.config_parameter"].sudo().get_str("database.secret") or ""
    ip = request.httprequest.remote_addr or ""
    return hashlib.sha256((secret + "|" + ip).encode()).hexdigest()[:32]


# Time zones offered in the form, families' usual places first. The browser's own zone is added when it isn't here.
ZONES = [
    ("America/New_York", "US Eastern (New York)"), ("America/Chicago", "US Central (Chicago, Houston)"),
    ("America/Denver", "US Mountain (Denver)"), ("America/Phoenix", "Arizona (Phoenix)"),
    ("America/Los_Angeles", "US Pacific (Los Angeles)"), ("America/Anchorage", "Alaska"),
    ("Pacific/Honolulu", "Hawaii"), ("America/Toronto", "Canada Eastern (Toronto)"),
    ("America/Vancouver", "Canada Pacific (Vancouver)"), ("Europe/London", "UK (London)"),
    ("Europe/Dublin", "Ireland (Dublin)"), ("Europe/Paris", "Central Europe (Paris, Berlin)"),
    ("Europe/Istanbul", "Turkey (Istanbul)"), ("Africa/Cairo", "Egypt (Cairo)"),
    ("Asia/Riyadh", "Saudi Arabia, Kuwait, Qatar"), ("Asia/Dubai", "UAE (Dubai)"),
    ("Asia/Karachi", "Pakistan (Karachi)"), ("Asia/Kolkata", "India"),
    ("Asia/Kuala_Lumpur", "Malaysia, Singapore"), ("Australia/Sydney", "Australia Eastern (Sydney)"),
    ("Australia/Perth", "Australia Western (Perth)"), ("Pacific/Auckland", "New Zealand"),
    ("Africa/Johannesburg", "South Africa"), ("Africa/Lagos", "Nigeria"),
]


def _zone(name):
    return name if name in pytz.all_timezones_set else "America/New_York"


class SignupController(http.Controller):

    def _page(self, link=None, expired=False):
        env = request.env(su=True)
        Signup = env["wahy.signup"]
        if not Signup._wahy_enabled():
            return request.render("wahy_signup.page_closed")
        subjects = env["wahy.subject"].search([("active", "=", True)])
        masked = False
        if link:
            phone = link.family_id.respondio_phone or link.family_id.phone or ""
            masked = ("•••• " + phone[-4:]) if len(phone) >= 4 else False
        config = {
            "subjects": [{"id": s.id, "name": s.with_context(lang="en_US").name} for s in subjects],
            "levels": [{"id": k, "name": v} for k, v in LEVELS],
            "prefs": [{"id": k, "name": v} for k, v in PREFS],
            "heard": [{"id": k, "name": v} for k, v in HEARD],
            "token": link.sudo().token if link else False,
            "maskedPhone": masked,
            "expired": expired,
            "zones": [{"id": k, "name": v} for k, v in ZONES],
            "prefill": link._wahy_prefill() if link else {},
            "consentAge": CONSENT_AGE,
            "consent": Signup._wahy_consent_text(),
            "whatsapp": "".join(ch for ch in (env["ir.config_parameter"].get_str("wahy_signup.whatsapp_number") or "")
                                if ch.isdigit())[:15] or False,
        }
        return request.render("wahy_signup.page_join", {"wahy_config": json.dumps(config)})

    @http.route("/join", type="http", auth="public", website=True, methods=["GET"], sitemap=True)
    def join(self, **kw):
        return self._page()

    @http.route("/join/t/<string:token>", type="http", auth="public", website=True, methods=["GET"],
                sitemap=False)
    def join_link(self, token, **kw):
        link = request.env["wahy.signup.link"].sudo()._wahy_from_token(token)
        return self._page(link=link or None, expired=not link)

    @http.route("/join/slots", type="http", auth="public", website=True, methods=["POST"], csrf=True)
    def slots(self, subject_id=None, pref=None, tz=None, prefs=None, flexible=None, **kw):
        env = request.env(su=True)
        if not env["wahy.signup"]._wahy_enabled():
            return request.make_json_response({"status": "closed", "slots": []})
        subject = env["wahy.subject"].browse(int(subject_id)).exists() if str(subject_id or "").isdigit() \
            else env["wahy.subject"]
        zone = _zone(tz)
        gender = pref if pref in ("male", "female") else None
        try:
            ranges = clean_prefs(json.loads(prefs)) if prefs and len(prefs) < 4096 else []
        except ValueError:
            ranges = []
        found = env["wahy.trial.finder"].wahy_match(lambda utc: english_label(utc, zone), ranges, zone,
                                                    flexible=flexible in ("1", "true", "True"), days=10,
                                                    subject=subject or None, gender=gender)

        def out(slots):
            return [{"teacherId": s["teacherId"], "startsAt": s["startsAt"], "label": s["label"]} for s in slots]
        return request.make_json_response({"status": "ok", "recommended": out(found["recommended"]),
                                           "other": out(found["other"]), "matched": found["matched"],
                                           "slots": out(found["recommended"] + found["other"])})

    @http.route("/join/submit", type="http", auth="public", website=True, methods=["POST"], csrf=True)
    def submit(self, payload=None, website_url=None, **kw):
        env = request.env(su=True)
        Signup = env["wahy.signup"]
        if not Signup._wahy_enabled():
            return request.make_json_response({"status": "closed"})
        # A filled hidden field is a bot: answer as if it worked and save nothing.
        if website_url:
            return request.make_json_response({"status": "ok"})
        if not payload or len(payload) > MAX_BODY:
            return request.make_json_response({"status": "invalid", "message": "Please check the form."}, 400)
        try:
            data = json.loads(payload)
        except ValueError:
            return request.make_json_response({"status": "invalid", "message": "Please check the form."}, 400)
        if not isinstance(data, dict):
            return request.make_json_response({"status": "invalid", "message": "Please check the form."}, 400)
        link = None
        if data.get("token"):
            link = env["wahy.signup.link"]._wahy_from_token(str(data["token"]))
            if not link:
                return request.make_json_response(
                    {"status": "expired", "message": "This link has expired. Please fill in the form below."})
        ip_hash = _ip_hash()
        from odoo.addons.wahy_respondio.models.conversation import normalized_phone
        phone = normalized_phone(str(data.get("phone") or "")) if not link else False
        if not Signup._wahy_rate_ok(ip_hash, phone):
            return request.make_json_response(
                {"status": "busy", "message": "We received several forms already. Please try again in an hour, "
                                              "or message us on WhatsApp."}, 429)
        try:
            Signup.wahy_submit(data, ip_hash=ip_hash, link=link)
        except SignupError as exc:
            result = {"status": exc.code, "message": str(exc.args[0]) if exc.args else "Please check the form."}
            if exc.code == "slot_taken":
                result["message"] = exc.args[0]
            return request.make_json_response(result, 409 if exc.code == "slot_taken" else 422)
        except Exception:  # noqa: BLE001 - the family sees a plain message, the log keeps the detail
            _logger.exception("Wahy sign-up failed")
            return request.make_json_response(
                {"status": "error", "message": "Something went wrong on our side. Please try again."}, 500)
        return request.make_json_response({"status": "ok", "at": fields.Datetime.to_string(fields.Datetime.now())})
