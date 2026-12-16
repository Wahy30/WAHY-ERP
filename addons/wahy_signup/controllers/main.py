import hashlib
import json
import logging

from odoo import fields, http
from odoo.http import request

from odoo.addons.wahy_inbox_agents.models.booking_request import english_label

from ..models.preferred import clean_prefs
from ..models.signup import SignupError

_logger = logging.getLogger(__name__)
MAX_BODY = 64 * 1024


def _ip_hash():
    secret = request.env["ir.config_parameter"].sudo().get_str("database.secret") or ""
    ip = request.httprequest.remote_addr or ""
    return hashlib.sha256((secret + "|" + ip).encode()).hexdigest()[:32]


class SignupController(http.Controller):

    def _page(self, link=None, expired=False):
        env = request.env(su=True)
        Signup = env["wahy.signup"]
        if not Signup._wahy_enabled():
            return request.render("wahy_signup.page_closed")
        masked = False
        if link:
            phone = link.family_id.respondio_phone or link.family_id.phone or ""
            masked = ("•••• " + phone[-4:]) if len(phone) >= 4 else False
        # Every choice comes from the system each time the page opens (countries, states, zones, subjects...).
        config = dict(Signup._wahy_form_choices(), **{
            "token": link.sudo().token if link else False,
            "maskedPhone": masked,
            "expired": expired,
            "prefill": link._wahy_prefill() if link else {},
            "consent": Signup._wahy_consent_text(),
            "whatsapp": "".join(ch for ch in (env["ir.config_parameter"].get_str("wahy_signup.whatsapp_number") or "")
                                if ch.isdigit())[:15] or False,
        })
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
        zone = tz if env["wahy.state.timezone"].wahy_is_zone(tz) else False
        if not zone:
            # No quiet fall back: the times shown depend on the zone.
            return request.make_json_response({"status": "timezone", "message": "Please choose your time zone.",
                                               "slots": []})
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

    @http.route("/join/geo", type="http", auth="public", website=True, methods=["POST"], csrf=True)
    def geo(self, country_id=None, state_id=None, device=None, **kw):
        """States of a country and the time zones that fit, with the one to suggest. Public reference data only."""
        env = request.env(su=True)
        country = env["res.country"].browse(int(country_id)).exists() if str(country_id or "").isdigit() \
            else env["res.country"]
        state = env["res.country.state"].browse(int(state_id)).exists() if str(state_id or "").isdigit() \
            else env["res.country.state"]
        if state and state.country_id != country:
            state = state.browse()
        Zone = env["wahy.state.timezone"]
        found = Zone.wahy_zones_for(country, state)
        pick, why = Zone.wahy_pick_zone(country, state, str(device or "")[:64] or None)
        states = env["res.country.state"].with_context(lang="en_US").search(
            [("country_id", "=", country.id)], order="name") if country else []
        return request.make_json_response({
            "status": "ok", "states": [{"id": st.id, "name": st.name, "code": st.code} for st in states],
            "stateLabel": (country.wahy_state_label or "State / Province") if country else "State / Province",
            "stateRequired": bool(country and country.state_required and states),
            "scope": found["scope"], "zones": found["zones"], "pick": pick or False, "why": why or False})

    @http.route("/join/phone", type="http", auth="public", website=True, methods=["POST"], csrf=True)
    def phone(self, phone=None, phone_country_id=None, **kw):
        """Check the number's format (not who owns it) and answer the international form."""
        env = request.env(su=True)
        dial = env["res.country"].browse(int(phone_country_id)).exists() if str(phone_country_id or "").isdigit() \
            else env["res.country"]
        try:
            e164, country = env["wahy.signup"].wahy_parse_phone(str(phone or "")[:40], dial)
        except SignupError as exc:
            return request.make_json_response({"status": "invalid", "message": str(exc.args[0])})
        return request.make_json_response({"status": "ok", "e164": e164, "countryId": country.id or False})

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
            return request.make_json_response({"status": "invalid", "message": "Please check the form."}, status=400)
        try:
            data = json.loads(payload)
        except ValueError:
            return request.make_json_response({"status": "invalid", "message": "Please check the form."}, status=400)
        if not isinstance(data, dict):
            return request.make_json_response({"status": "invalid", "message": "Please check the form."}, status=400)
        link = None
        if data.get("token"):
            link = env["wahy.signup.link"]._wahy_from_token(str(data["token"]))
            if not link:
                return request.make_json_response(
                    {"status": "expired", "message": "This link has expired. Please fill in the form below."})
        ip_hash = _ip_hash()
        phone = False
        if not link:
            try:
                dial = str(data.get("phone_country_id") or "")
                phone = Signup.wahy_parse_phone(str(data.get("phone") or "")[:40], env["res.country"].browse(
                    int(dial)).exists() if dial.isdigit() else env["res.country"])[0]
            except SignupError:
                phone = False
        if not Signup._wahy_rate_ok(ip_hash, phone):
            return request.make_json_response(
                {"status": "busy", "message": "We received several forms already. Please try again in an hour, "
                                              "or message us on WhatsApp."}, status=429)
        try:
            Signup.wahy_submit(data, ip_hash=ip_hash, link=link)
        except SignupError as exc:
            result = {"status": exc.code, "message": str(exc.args[0]) if exc.args else "Please check the form."}
            if exc.code == "slot_taken":
                result["message"] = exc.args[0]
            return request.make_json_response(result, status=409 if exc.code == "slot_taken" else 422)
        except Exception:  # noqa: BLE001 - the family sees a plain message, the log keeps the detail
            _logger.exception("Wahy sign-up failed")
            return request.make_json_response(
                {"status": "error", "message": "Something went wrong on our side. Please try again."}, status=500)
        return request.make_json_response({"status": "ok", "at": fields.Datetime.to_string(fields.Datetime.now())})
