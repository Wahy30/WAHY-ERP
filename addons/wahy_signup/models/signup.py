"""One place that turns a registration into the family, its students and their trial requests.

The public form, the link sent in the chat and the staff draft all end here, so there is one rule for who the
family is, which students are new, and which times are requested:

- A link from the chat completes that chat's family. It never changes the family's number or name.
- The public form with a new number makes a new family, verified because the parent sent it themselves.
- The public form with a number that already belongs to a family changes nothing and shows nothing; staff review it.
- A staff draft gathers the details from the chat; the family stays "waiting for confirmation" and staff can't give
  the parent's consent.
- Every chosen time is checked again and held; a family with no suitable time gets a call-back task.
"""
import hashlib
import re


import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from odoo.addons.wahy_inbox.advice import clean
from odoo.addons.wahy_inbox_agents.models.agents import arabic_label
from odoo.addons.wahy_respondio.models.conversation import normalized_phone

try:  # Odoo's own phone tools, built on the phonenumbers library
    from odoo.addons.phone_validation.tools.phone_validation import phone_parse, phonenumbers
except ImportError:  # pragma: no cover
    phone_parse = phonenumbers = None

from .preferred import clean_prefs, describe

PARAM_CLOSED = "wahy_signup.closed"
PARAM_RATE = "wahy_signup.rate_limit"
PARAM_CONSENT = "wahy_signup.consent_text"
PARAM_COUNTRY = "wahy_signup.default_country_id"
PARAM_MAX_STUDENTS = "wahy_signup.max_students"
PARAM_CONSENT_AGE = "wahy_signup.consent_age"
DEFAULT_CONSENT = ("I am the parent or legal guardian of the students under 18 listed above. I agree that Wahy "
                   "Academy may "
                   "use these details to arrange and run their lessons, as described in the academy's privacy "
                   "policy.")
# Academy policy: a parent or guardian agrees for every student under 18 (changeable in Settings).
CONSENT_AGE = 18
ADULT_AGE = 18
MAX_STUDENTS = 5
# Old registrations only: the form now takes reading levels from wahy.reading.level and sources from utm.source.
LEVELS = [("new", "Just starting"), ("letters", "Knows the letters"), ("reads_help", "Reads with help"),
          ("reads", "Reads well"), ("fluent", "Fluent, wants tajweed or memorisation")]
HEARD = [("facebook", "Facebook"), ("instagram", "Instagram"), ("google", "Google"), ("youtube", "YouTube"),
         ("tiktok", "TikTok"), ("friend", "A friend or family"), ("other", "Other")]
PREFS = [("any", "No preference"), ("male", "Male teacher"), ("female", "Female teacher")]


def _pref_selection(model):
    """'No preference' plus one entry for each teacher gender the system knows (wahy.teacher.gender)."""
    env = model.with_context(lang="en_US").env
    genders = env["wahy.teacher"]._fields["gender"]._description_selection(env)
    return [("any", "No preference")] + [(key, f"{label} teacher") for key, label in genders]
STATES = [("draft", "مسودة موظف"), ("submitted", "اتبعتت"), ("needs_review", "محتاجة مراجعة"),
          ("verified", "مؤكَّدة"), ("superseded", "اتلغت باستمارة أحدث")]
SOURCES = [("public", "الاستمارة العامة"), ("chat_link", "رابط من الشات"), ("staff", "موظف من الشات")]
UTM_KEYS = ("utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term", "campaign_id", "adset_id",
            "ad_id", "fbclid", "gclid", "gbraid", "wbraid", "ttclid", "sccid", "landing_page")
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[A-Za-z]{2,}$")

_logger = logging.getLogger(__name__)



def phone_lengths(region):
    """(most digits a mobile number has in this country, its trunk prefix such as "0"), from phonenumbers' own
    country data, so the form never keeps a list of its own. (0, "") when phonenumbers has no data."""
    if not (phonenumbers and region):
        return 0, ""
    try:
        meta = phonenumbers.PhoneMetadata.metadata_for_region(region.upper())
    except Exception:  # noqa: BLE001 - an unknown region just means no limit
        meta = None
    if not meta:
        return 0, ""
    lengths = [n for n in (meta.mobile.possible_length if meta.mobile else ()) if n > 0] or \
        [n for n in (meta.general_desc.possible_length if meta.general_desc else ()) if n > 0]
    return (max(lengths) if lengths else 0), (meta.national_prefix or "")

class SignupError(UserError):
    """A problem the family fixes on the form. code tells the page what to show."""

    def __init__(self, message, code="invalid", slots=None):
        super().__init__(message)
        self.code = code
        self.slots = slots or []


class Signup(models.Model):
    _name = "wahy.signup"
    _description = "Wahy: registration and trial request"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"

    name = fields.Char(string="التسجيل", readonly=True, copy=False)
    state = fields.Selection(STATES, default="submitted", required=True, tracking=True, index=True,
                             string="الحالة")
    source = fields.Selection(SOURCES, required=True, default="public", readonly=True, index=True, string="المصدر")
    family_id = fields.Many2one("wahy.family", string="الأسرة", index=True, ondelete="restrict", tracking=True)
    link_id = fields.Many2one("wahy.signup.link", string="الرابط", readonly=True, ondelete="set null")
    review_reason = fields.Char(string="سبب المراجعة", readonly=True)

    parent_name = fields.Char(string="الاسم", required=True)
    email = fields.Char(string="الإيميل")
    phone = fields.Char(string="رقم الواتساب", help="بالصيغة الدولية E.164، زي +12025550123")
    phone_country_id = fields.Many2one("res.country", string="دولة مفتاح الرقم", readonly=True)
    country_id = fields.Many2one("res.country", string="الدولة")
    state_id = fields.Many2one("res.country.state", string="الولاية / المحافظة",
                               domain="[('country_id', '=?', country_id)]")
    timezone = fields.Char(string="المنطقة الزمنية")
    heard_source_id = fields.Many2one("utm.source", string="عرفونا منين", readonly=True)
    heard_from = fields.Selection(HEARD, string="عرفونا منين (قديم)")
    conflict_note = fields.Text(string="اختلافات مع ملف الأسرة", readonly=True)
    heard_other = fields.Char(string="منين بالظبط")
    self_student = fields.Boolean(string="الطالب بيسجّل لنفسه")

    consent_given = fields.Boolean(string="موافقة ولي الأمر", readonly=True)
    consent_text = fields.Text(string="نص الموافقة", readonly=True)
    consent_version = fields.Char(string="نسخة الموافقة", readonly=True)
    consent_at = fields.Datetime(string="وقت الموافقة", readonly=True)
    marketing_opt_in = fields.Boolean(string="موافق على رسائل تسويقية", readonly=True)

    utm = fields.Json(string="مصدر الحملة", readonly=True)
    touchpoint_id = fields.Many2one("wahy.mi.touchpoint", string="نقطة التواصل", readonly=True, ondelete="set null")
    submission_key = fields.Char(readonly=True, copy=False, index=True)
    ip_hash = fields.Char(readonly=True, index=True, groups="base.group_system")
    student_ids = fields.One2many("wahy.signup.student", "signup_id", string="الطلاب")
    request_ids = fields.Many2many("wahy.agent.booking.request", string="طلبات الحجز", compute="_compute_requests")

    _key_unique = models.Constraint("UNIQUE(submission_key)", "This form was already sent.")

    @api.constrains("country_id", "state_id")
    def _check_state_country(self):
        for signup in self:
            if signup.state_id and signup.state_id.country_id != signup.country_id:
                raise ValidationError(_("The state must belong to the chosen country."))

    def _compute_requests(self):
        for signup in self:
            signup.request_ids = signup.student_ids.request_id

    @api.model_create_multi
    def create(self, vals_list):
        signups = super().create(vals_list)
        for signup in signups:
            signup.name = f"REG-{signup.id:05d}"
        return signups

    # Shared checks ------------------------------------------------------------------------
    @api.model
    def _wahy_enabled(self):
        return not self.env["ir.config_parameter"].sudo().get_bool(PARAM_CLOSED)

    @api.model
    def _wahy_param_int(self, key, default):
        value = self.env["ir.config_parameter"].sudo().get_int(key)
        return value if value > 0 else default

    @api.model
    def _wahy_max_students(self):
        return self._wahy_param_int(PARAM_MAX_STUDENTS, MAX_STUDENTS)

    @api.model
    def _wahy_consent_age(self):
        return self._wahy_param_int(PARAM_CONSENT_AGE, CONSENT_AGE)

    @api.model
    def _wahy_default_country(self):
        country = self.env["res.country"].sudo().browse(
            self.env["ir.config_parameter"].sudo().get_int(PARAM_COUNTRY)).exists()
        return country or self.env.ref("base.us", raise_if_not_found=False) or self.env["res.country"]

    @api.model
    def _wahy_per_week_options(self):
        """Lessons a week the academy sells: the active packages' numbers (wahy.billing.package)."""
        packages = self.env["wahy.billing.package"].sudo().search([("active", "=", True)])
        return sorted({n for n in packages.mapped("lessons_per_week") if n and n > 0}) or list(range(1, 8))

    @api.model
    def _wahy_form_choices(self):
        """Everything the form offers, read from the system each time the page opens."""
        env = self.env(su=True)
        Country = env["res.country"].with_context(lang="en_US")
        countries = Country.search([])
        subjects = env["wahy.subject"].with_context(lang="en_US").search(
            [("active", "=", True), ("wahy_signup_visible", "=", True)])
        sources = env["utm.source"].with_context(lang="en_US").search(
            [("wahy_signup_visible", "=", True)], order="wahy_signup_sequence, id")
        levels = env["wahy.reading.level"].with_context(lang="en_US").search([])
        return {
            "countries": [{"id": c.id, "name": c.name, "code": c.code, "dial": c.phone_code or 0,
                           "phoneMax": phone_lengths(c.code)[0], "trunk": phone_lengths(c.code)[1],
                           "flag": c.image_url or "", "states": bool(c.state_ids),
                           "stateRequired": bool(c.state_required and c.state_ids),
                           "stateLabel": c.wahy_state_label or "State / Province"} for c in countries],
            "defaultCountry": self._wahy_default_country().id or False,
            "subjects": [{"id": s.id, "name": s.name, "memorized": s.wahy_signup_memorized_label or "",
                          "memorizedHint": s.wahy_signup_memorized_hint or ""} for s in subjects],
            "levels": [{"id": lv.id, "name": lv.name, "subjects": lv.subject_ids.ids} for lv in levels],
            "prefs": [{"id": k, "name": v} for k, v in _pref_selection(self)],
            "heard": [{"id": src.id, "name": src.name, "detail": src.wahy_signup_detail} for src in sources],
            "perWeek": self._wahy_per_week_options(),
            "maxStudents": self._wahy_max_students(),
            "consentAge": self._wahy_consent_age(),
            "zones": env["wahy.state.timezone"].wahy_all_zones(),
        }

    @api.model
    def wahy_parse_phone(self, number, dial_country=None):
        """(E.164 number, country of its dialing code) or raises SignupError.

        A number pasted with its + or 00 code is read as written; otherwise the chosen dialing code is used.
        Checked with Odoo's phone tools (phonenumbers). This checks the format only, not who owns the number.
        """
        raw = " ".join(str(number or "").split())[:40]
        digits = re.sub(r"[^\d+]", "", raw)
        if digits.startswith("00"):
            digits = "+" + digits[2:]
        if not re.search(r"\d{4}", digits):
            raise SignupError(_("Please enter your WhatsApp number."), code="phone")
        Country = self.env["res.country"].sudo()
        if phone_parse and phonenumbers:
            region = dial_country.code if dial_country and not digits.startswith("+") else None
            try:
                parsed = phone_parse(digits, region)
            except UserError:
                parsed = None
            if not parsed or not phonenumbers.is_valid_number(parsed):
                raise SignupError(_("This WhatsApp number doesn't look right. Please check it and the country "
                                    "code."), code="phone")
            e164 = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
            code = phonenumbers.region_code_for_number(parsed)
            country = Country.search([("code", "=", code)], limit=1) if code else Country
            if dial_country and dial_country.phone_code == parsed.country_code:
                country = dial_country
            return e164, country
        prefix = "" if digits.startswith("+") else f"+{dial_country.phone_code}" if dial_country else ""
        e164 = normalized_phone(prefix + digits)
        if not e164:
            raise SignupError(_("This WhatsApp number doesn't look right. Please check it and the country "
                                "code."), code="phone")
        return e164, dial_country or Country

    @api.model
    def _wahy_families_with_phone(self, e164):
        """Families already on this number, however it was typed on their contact (E.164 match)."""
        return self.env["wahy.family"].sudo().with_context(active_test=False).search(
            ["|", ("respondio_phone", "=", e164), ("partner_id.phone_sanitized", "=", e164)], limit=2)

    @api.model
    def _wahy_families_with_email(self, email):
        """Active families already on this email (the same rule that stops a second family with it)."""
        email = (email or "").strip()
        if not email:
            return self.env["wahy.family"]
        return self.env["wahy.family"].sudo().search([("email", "=ilike", email)], limit=2)

    @api.model
    def _wahy_consent_text(self):
        return self.env["ir.config_parameter"].sudo().get_str(PARAM_CONSENT) or DEFAULT_CONSENT

    @api.model
    def _wahy_consent_version(self, text):
        return hashlib.sha256(text.encode()).hexdigest()[:12]

    @api.model
    def _wahy_rate_ok(self, ip_hash, phone):
        limit = self.env["ir.config_parameter"].sudo().get_int(PARAM_RATE) or 5
        since = fields.Datetime.subtract(fields.Datetime.now(), hours=1)
        Signup = self.sudo().with_context(active_test=False)
        if ip_hash and Signup.search_count([("ip_hash", "=", ip_hash), ("create_date", ">", since)]) >= limit:
            return False
        if phone and Signup.search_count([("phone", "=", phone), ("create_date", ">", since)]) >= limit:
            return False
        return True

    @api.model
    def _wahy_clean_payload(self, payload, link=None):
        """Validate the form. Returns clean values or raises SignupError with the first problem."""
        def text(key, size=120):
            return " ".join(str(payload.get(key) or "").split())[:size]

        parent = text("parent_name")
        if len(parent) < 2:
            raise SignupError(_("Please enter your full name."))
        email = text("email", 120).lower()
        if not EMAIL.match(email):
            raise SignupError(_("Please enter a valid email address."))
        Country = self.env["res.country"].sudo()

        def record(model, key):
            value = payload.get(key)
            return self.env[model].sudo().browse(int(value)).exists() if str(value or "").isdigit() \
                else self.env[model].sudo()
        country = record("res.country", "country_id")
        if not country:
            raise SignupError(_("Please choose the country you live in."), code="country")
        state = record("res.country.state", "state_id")
        if state and state.country_id != country:
            raise SignupError(_("Please choose a state or province in %s.") % country.name, code="state")
        if not state and country.state_required and country.state_ids:
            raise SignupError(_("Please choose your %s.") % (country.wahy_state_label or "state").lower(),
                              code="state")
        phone, dial = False, Country
        if not link:
            phone, dial = self.wahy_parse_phone(text("phone", 40), record("res.country", "phone_country_id")
                                                or country)
        zone = text("timezone", 64)
        if not self.env["wahy.state.timezone"].wahy_is_zone(zone):
            # Never fall back quietly to another zone: the trial times depend on it.
            raise SignupError(_("Please choose your time zone."), code="timezone")
        self_student = bool(payload.get("self_student"))
        students = payload.get("students") or []
        most = self._wahy_max_students()
        if not isinstance(students, list) or not 1 <= len(students) <= most:
            raise SignupError(_("Please add between one and %s students.") % most)
        consent_age = self._wahy_consent_age()
        per_week_ok = self._wahy_per_week_options()
        prefs_ok = dict(_pref_selection(self))
        Level = self.env["wahy.reading.level"].sudo()
        Subject = self.env["wahy.subject"].sudo()
        rows, minors = [], False
        for index, item in enumerate(students):
            if not isinstance(item, dict):
                raise SignupError(_("Please check the student details."))
            name = " ".join(str(item.get("name") or "").split())[:80]
            try:
                age = int(item.get("age"))
            except (TypeError, ValueError):
                age = 0
            if len(name) < 2 or not 3 <= age <= 99:
                raise SignupError(_("Please enter each student's name and age."))
            if self_student and (index or len(students) > 1 or age < ADULT_AGE):
                raise SignupError(_("Only an adult student can register for themselves, one at a time. "
                                    "A parent registers children."))
            minors = minors or age < ADULT_AGE
            subject = Subject.browse(int(item.get("subject_id") or 0)).exists() if str(
                item.get("subject_id") or "").isdigit() else Subject.browse()
            if not subject or not subject.active or not subject.wahy_signup_visible:
                raise SignupError(_("Please choose what %s wants to learn.") % name)
            pref = item.get("teacher_pref") if item.get("teacher_pref") in prefs_ok else "any"
            level = Level.browse(int(item.get("level"))).exists() if str(item.get("level") or "").isdigit() \
                else Level
            if level and not level.wahy_fits(subject):
                level = Level
            try:
                per_week = int(item.get("per_week") or 0)
            except (TypeError, ValueError):
                per_week = 0
            if per_week not in per_week_ok:
                raise SignupError(_("Please choose how many classes a week %s would like.") % name)
            flexible = bool(item.get("flexible"))
            try:
                prefs = [] if flexible else clean_prefs(item.get("prefs") or [])
            except ValueError:
                raise SignupError(_("Please check the days and times for %s.") % name) from None
            slot = item.get("slot") if isinstance(item.get("slot"), dict) else {}
            callback = bool(item.get("callback"))
            if not callback and not slot:
                raise SignupError(_("Please choose a trial time for %s, or ask us to call you.") % name)
            if callback and slot:
                raise SignupError(_("For %s, please either pick a trial time or ask us to call you, not both.")
                                  % name)
            row = {"name": name, "age": age, "subject_id": subject.id, "teacher_pref": pref,
                   "level_id": level.id or False, "level": level.code if level.code in dict(LEVELS) else False,
                   "memorized": str(item.get("memorized") or "")[:200] if subject.wahy_signup_memorized_label
                   else "", "per_week": per_week,
                   "preferred_times": describe(prefs, flexible) if (prefs or flexible)
                   else str(item.get("preferred_times") or "")[:300],
                   "flexible": flexible, "callback": callback,
                   "preferred_time_ids": [(0, 0, {"weekday": d, "start_hour": s, "end_hour": e, "timezone": zone})
                                          for d, s, e in prefs]}
            if not callback:
                try:
                    teacher_id = int(slot.get("teacherId"))
                    starts_at = fields.Datetime.to_datetime(str(slot.get("startsAt") or "")[:19])
                except (TypeError, ValueError):
                    raise SignupError(_("Please choose a trial time again.")) from None
                if not starts_at:
                    raise SignupError(_("Please choose a trial time again."))
                row.update(slot_teacher_id=teacher_id, slot_starts_at=starts_at)
            rows.append(row)
        consent_needed = any(r["age"] < consent_age for r in rows)
        if consent_needed and not payload.get("consent"):
            raise SignupError(_("A parent or guardian must agree before we can register a student under %s.")
                              % consent_age, code="consent")
        heard = record("utm.source", "heard_source_id")
        if heard and not heard.wahy_signup_visible:
            heard = heard.browse()
        utm = {key: str(payload.get(key))[:300] for key in UTM_KEYS if payload.get(key)}
        consent_text = self._wahy_consent_text() if payload.get("consent") else False
        return {
            "parent_name": parent, "email": email, "phone": phone, "timezone": zone,
            "country_id": country.id, "state_id": state.id or False, "phone_country_id": dial.id or False,
            "heard_source_id": heard.id or False,
            "heard_other": text("heard_other", 120) if heard.wahy_signup_detail else False,
            "self_student": self_student, "students": rows, "utm": utm or False,
            "consent_given": bool(payload.get("consent")), "consent_text": consent_text,
            "consent_version": self._wahy_consent_version(consent_text) if consent_text else False,
            "consent_at": fields.Datetime.now() if payload.get("consent") else False,
            "marketing_opt_in": bool(payload.get("marketing")), "minors": minors,
        }

    # The one entry point for the form and the chat link ----------------------------------------
    @api.model
    def wahy_submit(self, payload, ip_hash=False, link=None):
        """Returns the signup. Raises SignupError (nothing saved) when the family must fix something."""
        key = str(payload.get("submission_key") or "")[:64] or False
        if key:
            done = self.sudo().search([("submission_key", "=", key)], limit=1)
            if done:
                return done
        values = self._wahy_clean_payload(payload, link=link)
        students = values.pop("students")
        values.pop("minors")
        Signup = self.sudo()
        family = self.env["wahy.family"]
        state, reason, source = "verified", False, "public"
        if link:
            family = link.family_id.sudo()
            source = "chat_link"
            values["phone"] = family.respondio_phone or family.phone or False
        else:
            # Never change or show an existing family from the public form: a match goes to staff review.
            matches = self._wahy_families_with_phone(values["phone"])
            if matches:
                state, reason = "needs_review", _("الرقم ده تبع أسرة موجودة، والاستمارة جت من الرابط العام")
            else:
                matches = self._wahy_families_with_email(values.get("email"))
                if matches:
                    state, reason = "needs_review", _("الإيميل ده تبع أسرة موجودة، والاستمارة جت من الرابط العام")
            if matches:
                family = matches if len(matches) == 1 else self.env["wahy.family"]

        def save(family, state, reason):
            with self.env.cr.savepoint():
                signup = Signup.create(dict(values, family_id=family.id or False, source=source, state=state,
                                            review_reason=reason, submission_key=key, ip_hash=ip_hash,
                                            link_id=link.id if link else False,
                                            student_ids=[(0, 0, row) for row in students]))
                if state == "needs_review":
                    signup._wahy_ask_review()
                else:
                    if not family:
                        family = signup._wahy_new_family()
                    signup.family_id = family
                    signup._wahy_apply(family)
                if link:
                    link.sudo().write({"used_at": fields.Datetime.now(), "signup_id": signup.id})
            return signup

        try:
            try:
                signup = save(family, state, reason)
            except ValidationError as exc:
                if family or state != "verified":
                    raise
                # The new family clashes with one already in the system (a duplicate phone or email that the
                # checks above didn't catch): keep the form and let staff match it, rather than lose it.
                _logger.info("Wahy sign-up sent to review instead of a new family: %s", exc)
                signup = save(self.env["wahy.family"], "needs_review",
                              _("بيانات التواصل دي تبع أسرة موجودة: %s") % str(exc)[:300])
        except SignupError:
            raise
        except ValidationError as exc:
            raise SignupError(str(exc)) from exc
        signup._wahy_receipt_email()
        return signup

    def _wahy_new_family(self):
        self.ensure_one()
        family = self.env["wahy.family"].sudo().create({
            "name": self.parent_name, "phone": self.phone, "email": self.email, "language": "en",
            "timezone": self.timezone, "country_id": self.country_id.id or False, "registration_state": "verified",
            "marketing_opt_out": not self.marketing_opt_in, "notes": _("Sign-up form %s") % self.name})
        if self.state_id:
            family.partner_id.state_id = self.state_id
        return family

    def _wahy_apply(self, family, from_staff=False):
        """Students, trial requests, call-backs, campaign source and the family's registration state."""
        self.ensure_one()
        family = family.sudo()
        # Fill only what the family record doesn't have; never its number or name.
        fill, differ = {}, []
        partner = family.partner_id
        for label, mine, theirs, key in (
                (_("الإيميل"), self.email, family.email, "email"),
                (_("المنطقة الزمنية"), self.timezone, family.timezone, "timezone"),
                (_("الدولة"), self.country_id, family.country_id, "country_id")):
            if mine and not theirs:
                fill[key] = mine.id if hasattr(mine, "id") else mine
            elif mine and theirs and mine != theirs and not (key == "email" and mine.lower() == theirs.lower()):
                differ.append(f"{label}: {getattr(theirs, 'name', theirs)} ← {getattr(mine, 'name', mine)}")
        if not family.language:
            fill["language"] = "en"
        if fill:
            family.write(fill)
        if self.state_id and not partner.state_id and (partner.country_id or self.country_id) == self.country_id:
            partner.state_id = self.state_id
        elif self.state_id and partner.state_id and partner.state_id != self.state_id:
            differ.append(f"{_('الولاية')}: {partner.state_id.name} ← {self.state_id.name}")
        if differ and not from_staff:
            # The family's file stays as it is; staff decide which is right.
            self.conflict_note = "\n".join(differ)
            owner = family.owner_id or self.env.ref("base.user_admin")
            text = _("%(reg)s: بيانات في الاستمارة مختلفة عن ملف الأسرة، والملف ما اتغيرش.\n%(diff)s",
                     reg=self.name, diff=self.conflict_note)
            self.activity_schedule("mail.mail_activity_data_todo", summary=text[:120], note=text, user_id=owner.id)
        # A newer form replaces any open staff draft for this family.
        drafts = self.sudo().search([("family_id", "=", family.id), ("state", "=", "draft"), ("id", "!=", self.id)])
        if drafts and not from_staff:
            drafts.write({"state": "superseded"})
        touch = self.env["wahy.mi.touchpoint"]
        if self.utm and not from_staff:
            touch = self.env["wahy.mi.touchpoint"].sudo()._from_params(family, dict(self.utm), "website") or touch
            touch = touch[:1] if touch else touch
            self.touchpoint_id = touch.id if touch else False
        needs_review = []
        for line in self.student_ids:
            child = line._wahy_child(family, self.self_student)
            if not child:
                needs_review.append(line.name)
                continue
            line.child_id = child
            if line.preferred_time_ids or line.flexible:
                child._wahy_set_preferences([(t.weekday, t.start_hour, t.end_hour) for t in line.preferred_time_ids],
                                            line.preferred_time_ids[:1].timezone or self.timezone or family.timezone,
                                            line.flexible)
            if line.callback or from_staff:
                if line.callback:
                    line.followup_id = self.env["wahy.followup"]._wahy_callback(
                        family, line.name, line._wahy_callback_note())
                continue
            line._wahy_request(family, touch)
        if needs_review:
            self.write({"state": "needs_review",
                        "review_reason": _("أسماء قريبة من طلاب موجودين: %s") % "، ".join(needs_review)})
            self._wahy_ask_review()
        if from_staff:
            # Staff can't give the parent's agreement: a student under 18 added by staff waits for the parent.
            minors = any(line.age < self._wahy_consent_age() for line in self.student_ids)
            family.registration_state = "pending" if minors or family.registration_state != "verified" \
                else "verified"
        elif self.consent_given or not any(line.age < self._wahy_consent_age() for line in self.student_ids):
            family.registration_state = "verified"
        else:
            family.registration_state = "pending"

    def _wahy_ask_review(self):
        for signup in self:
            owner = signup.family_id.owner_id
            text = _("تسجيل %(name)s محتاج مراجعة: %(why)s", name=signup.name, why=signup.review_reason or "")
            signup.activity_schedule("mail.mail_activity_data_todo", summary=text[:120], note=text,
                                     user_id=(owner or self.env.ref("base.user_admin")).id)

    def _wahy_receipt_email(self):
        template = self.env.ref("wahy_signup.mail_signup_received", raise_if_not_found=False)
        for signup in self.filtered("email"):
            if template:
                template.sudo().send_mail(signup.id, force_send=False,
                                          email_values={"email_to": signup.email, "recipient_ids": []})

    # Staff ------------------------------------------------------------------------------------
    @api.model
    def _wahy_staff_draft(self, family):
        family = family.sudo()
        open_draft = self.sudo().search([("family_id", "=", family.id), ("state", "=", "draft")], limit=1)
        if open_draft:
            return open_draft
        analysis = False
        conv = self.env["wahy.conversation"].sudo().search([("family_id", "=", family.id)],
                                                           order="occurred_at desc, id desc", limit=1)
        if conv and "wahy_analysis_ids" in conv._fields:
            analysis = conv.wahy_analysis_ids[:1]
        # Only what is known: a student the chat already pointed to, and names the assistant took down in this chat.
        # No age, subject or time is filled in; staff ask the family for what's missing.
        names = []
        if analysis and analysis.student_id:
            names.append(analysis.student_id.name)
        if conv:
            names += self.env["wahy.signup.link"]._wahy_chat_names(conv)
        lines = [(0, 0, {"name": n, "callback": True}) for n in dict.fromkeys(n for n in names if n)]
        return self.sudo().create({
            "family_id": family.id, "source": "staff", "state": "draft", "parent_name": family.name,
            "email": family.email, "phone": family.respondio_phone or family.phone,
            "timezone": family.timezone, "student_ids": lines})

    def action_wahy_staff_confirm(self):
        """Staff: add the students to the family. Consent stays empty; the parent confirms by the form."""
        self.ensure_one()
        if self.state != "draft" or self.source != "staff":
            raise UserError(_("دي مش مسودة موظف مفتوحة"))
        self.check_access("write")
        if not self.student_ids:
            raise UserError(_("ضيف طالب واحد على الأقل"))
        missing = self.student_ids.filtered(lambda line: not line.age or not line.subject_id)
        if missing:
            raise UserError(_("اكتب السن والمادة لكل طالب: %s") % "، ".join(missing.mapped("name")))
        signup = self.sudo()
        signup._wahy_apply(signup.family_id, from_staff=True)
        if signup.state == "draft":
            signup.state = "submitted"
        return True

    def action_wahy_link_family(self):
        """Staff: a reviewed public form belongs to this existing family after all."""
        self.ensure_one()
        if self.state != "needs_review" or not self.family_id:
            raise UserError(_("اختار الأسرة الأول"))
        self.check_access("write")
        signup = self.sudo()
        signup.write({"state": "verified", "review_reason": False})
        signup._wahy_apply(signup.family_id)
        return True

    def write(self, vals):
        # The parent's consent is theirs alone: staff can't tick it.
        locked = {"consent_given", "consent_text", "consent_version", "consent_at", "marketing_opt_in"} & set(vals)
        if locked and not self.env.su:
            raise UserError(_("موافقة ولي الأمر بيدّيها ولي الأمر بنفسه من الاستمارة"))
        return super().write(vals)


class SignupStudent(models.Model):
    _name = "wahy.signup.student"
    _description = "Wahy: student on a registration"
    _order = "id"

    signup_id = fields.Many2one("wahy.signup", required=True, ondelete="cascade", index=True)
    name = fields.Char(required=True, string="الاسم")
    age = fields.Integer(string="السن")
    subject_id = fields.Many2one("wahy.subject", string="المادة")
    level_id = fields.Many2one("wahy.reading.level", string="مستوى القراءة")
    level = fields.Selection(LEVELS, string="المستوى (قديم)")
    memorized = fields.Char(string="المحفوظ")
    per_week = fields.Integer(string="حصص في الأسبوع", default=2)
    teacher_pref = fields.Selection(_pref_selection, string="المعلم", default="any")
    preferred_times = fields.Char(string="أوقات مناسبة")
    flexible = fields.Boolean(string="أي وقت مناسب")
    preferred_time_ids = fields.One2many("wahy.preferred.time", "signup_student_id", string="الأوقات المناسبة")
    slot_teacher_id = fields.Many2one("wahy.teacher", string="مدرّس التجربة")
    slot_starts_at = fields.Datetime(string="ميعاد التجربة")
    slot_family_when = fields.Char(string="الميعاد بتوقيت الأسرة", compute="_compute_slot_family_when")
    callback = fields.Boolean(string="اطلب نكلمه")
    child_id = fields.Many2one("wahy.child", string="الطالب في النظام", readonly=True, ondelete="set null")
    request_id = fields.Many2one("wahy.agent.booking.request", string="طلب الحجز", readonly=True,
                                 ondelete="set null")
    followup_id = fields.Many2one("wahy.followup", string="مهمة المتابعة", readonly=True, ondelete="set null")

    @api.depends("slot_starts_at", "signup_id.timezone")
    def _compute_slot_family_when(self):
        from .booking import family_when
        for line in self:
            zone = line.signup_id.timezone or line.signup_id.family_id.timezone or "Africa/Cairo"
            line.slot_family_when = family_when(line.slot_starts_at, zone, english=False) \
                if line.slot_starts_at else False

    def _wahy_child(self, family, self_student):
        """The family's student for this line: the same name reused, a new one created, or none when a name is
        close to an existing student's and only a person can tell."""
        self.ensure_one()
        Child = self.env["wahy.child"].sudo().with_context(active_test=False)
        if self_student:
            child = Child.search([("family_id", "=", family.id), ("is_self_paying", "=", True)], limit=1)
            return child or Child.create({"family_id": family.id, "is_self_paying": True})
        mine = clean(self.name)
        existing = family.child_ids.filtered("active")
        same = existing.filtered(lambda c: clean(c.name) == mine)
        if same:
            return same[:1]
        first = mine.split()[:1]
        if first and existing.filtered(lambda c: clean(c.name).split()[:1] == first):
            return False
        return Child.create({"name": self.name, "family_id": family.id})

    def _wahy_gender(self):
        return self.teacher_pref if self.teacher_pref in ("male", "female") else None

    def _wahy_request(self, family, touch):
        """Check the chosen time again with the shared rule, then make the held request."""
        self.ensure_one()
        Request = self.env["wahy.agent.booking.request"].sudo()
        if Request.search_count([("child_id", "=", self.child_id.id), ("state", "=", "pending")], limit=1):
            return Request
        free = self.env["wahy.trial.finder"].wahy_is_free(
            self.slot_teacher_id, self.slot_starts_at, subject=self.subject_id, gender=self._wahy_gender())
        if not free:
            raise SignupError(_("Sorry, the time you chose for %s was just taken. Please choose another.")
                              % self.name, code="slot_taken")
        zone = self.signup_id.timezone or family.timezone
        if not zone:
            raise SignupError(_("Please choose your time zone."), code="timezone")
        try:
            request = Request._flow().create({
                "name": f"تجربة · {self.child_id.name} · {arabic_label(self.slot_starts_at, 'Africa/Cairo')}",
                "family_id": family.id, "child_id": self.child_id.id, "teacher_id": self.slot_teacher_id.id,
                "starts_at": self.slot_starts_at, "role_code": "form", "source": "form",
                "signup_student_id": self.id, "subject_id": self.subject_id.id,
                "teacher_gender": self._wahy_gender(), "touchpoint_id": touch.id if touch else False,
                "timezone": zone})
        except UserError as exc:
            raise SignupError(_("Sorry, the time you chose for %s was just taken. Please choose another.")
                              % self.name, code="slot_taken") from exc
        self.request_id = request
        request._wahy_tell_owner(_("ترايل مستني موافقتك"), _("من الاستمارة. وافق أو ارفض من الطلب."))
        return request

    def _wahy_callback_note(self):
        self.ensure_one()
        parts = [_("Subject: %s") % (self.subject_id.name or "-"), _("Age: %s") % self.age]
        if self.preferred_times:
            parts.append(_("Times that suit them: %s") % self.preferred_times)
        if self.teacher_pref in ("male", "female"):
            parts.append(dict(_pref_selection(self))[self.teacher_pref])
        return "\n".join(parts)
