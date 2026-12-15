"""Phase 1 of the Wahy AI agents spec, section 14: live system data for the agents.

Every agent reply reads the data it may use straight from the records that own it, never from text
kept somewhere else. Each read comes back with its model, its fields, when it was read and one of
these results, and each result is handled differently:

    ok          data was found and may be used
    empty       nothing there, and that is a true answer (no subscription yet)
    incomplete  the record is there but a field it needs is missing (a subscription with no package)
    failed      the read itself broke; the value is not sent at all and the automatic reply stops
    withheld    held back on purpose: the family has several children and the message names none
    denied      the role may not read this source; the reader is not even called

Which sources a role reads is decided here, on the server, whatever the AI instructions say.
"""
import hashlib
import json
import logging
import re

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import format_amount

from odoo.addons.wahy_inbox.advice import clean

_logger = logging.getLogger(__name__)

OK, EMPTY, INCOMPLETE, FAILED, WITHHELD, DENIED = "ok", "empty", "incomplete", "failed", "withheld", "denied"
STATUSES = [(OK, "موجودة"), (EMPTY, "فاضية"), (INCOMPLETE, "ناقصة"), (FAILED, "فشل"),
            (WITHHELD, "محجوزة لحد تحديد الطالب"), (DENIED, "مش مسموحة للدور")]

# Source: (model, fields, needs a chosen student, sensitive: read again right before sending)
SOURCES = {
    "family": ("wahy.family", "stage, language, timezone, country_id, child_ids", False, False),
    "trials": ("wahy.session", "kind=trial, state, starts_at, child_id", True, False),
    "trial_slots": ("wahy.teacher + wahy.availability - wahy.session",
                    "teacher: active, timezone; availability: weekday, start_hour, end_hour; "
                    "session: teacher_id, starts_at, ends_at, state", False, True),
    "packages": ("wahy.billing.package", "name, duration_minutes, lessons_per_week, lessons_per_month, "
                 "currency_id, price (product_id.list_price), active, product_id.active", False, True),
    "subscription_state": ("wahy.subscription", "state", True, False),
    "subscriptions": ("wahy.subscription + wahy.subscription.slot",
                      "state, teacher_id, subject_id, duration_minutes, lessons_per_week, timezone, "
                      "start_date, pause_return_date, month_remaining, credit_balance; slot: weekday, start_hour",
                      True, True),
    "subscription_package": ("wahy.subscription.billing_package_id",
                             "name, price (product_id.list_price), currency_id, product_id.active", True, True),
    "next_lessons": ("wahy.session", "subscription_id, kind=lesson, state=scheduled, starts_at", True, True),
    "balance": ("wahy.family.amount_due + account.move", "amount_due; out_invoice posted: payment_state, "
                "invoice_date_due, amount_residual", False, True),
}
# Least privilege, enforced here: reception reads no prices; sales reads packages and prices;
# after-sales reads the family's own subscription package, schedules and balance, not the price list.
ROLE_SOURCES = {
    "reception": ("family", "trials", "trial_slots"),
    "sales": ("family", "trials", "trial_slots", "packages", "subscription_state"),
    "aftersales": ("family", "subscriptions", "subscription_package", "next_lessons", "balance"),
}


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
                          .encode()).hexdigest()[:16]


class AgentContext(models.AbstractModel):
    _name = "wahy.agent.context"
    _description = "Wahy agents: live data assembly"

    # Choosing the student ------------------------------------------------------------
    @api.model
    def _wahy_student(self, conversation, text):
        """(student, how): the one child the data may be about, or none."""
        children = conversation.family_id.sudo().child_ids.filtered("active")
        if len(children) <= 1:
            return children, "single" if children else "none"
        words = set(re.findall(r"\w{2,}", clean(text or "")))
        named = children.filtered(lambda c: (clean(c.name or "").split() or [""])[0] in words)
        if len(named) == 1:
            return named, "named"
        return children.browse(), "ask"

    # The readers. Each returns (status, value, missing) and reads only this family. ---------------
    def _read_family(self, conv, student):
        family = conv.family_id.sudo()
        return OK, {"stage": family.stage, "language": family.language or False,
                    "timezone": family.timezone or False, "country": family.country_id.name or False,
                    "children": len(family.child_ids.filtered("active"))}, []

    def _read_trials(self, conv, student):
        trials = self.env["wahy.session"].sudo().search(
            [("family_id", "=", conv.family_id.id), ("child_id", "=", student.id), ("kind", "=", "trial")],
            order="starts_at desc", limit=3)
        if not trials:
            return EMPTY, [], []
        return OK, [{"state": t.state, "starts_at": fields.Datetime.to_string(t.starts_at)} for t in trials], []

    def _read_trial_slots(self, conv, student):
        # Trial times are offered only to a family with no running subscription.
        running = self.env["wahy.subscription"].sudo().search_count(
            [("family_id", "=", conv.family_id.id), ("state", "=", "active")])
        if running:
            return EMPTY, [], []
        slots = conv._wahy_trial_slots(limit=3)
        if not slots:
            return EMPTY, [], []
        return OK, [{"label": s["label"], "starts_at": s["startsAt"], "teacher_id": s["teacherId"]} for s in slots], []

    def _package_value(self, package):
        product = package.product_id
        if not product or not product.active:
            return None
        return {"name": package.name, "minutes": package.duration_minutes, "per_week": package.lessons_per_week,
                "per_month": package.lessons_per_month, "price": package.price, "currency": package.currency_id.name,
                "price_text": format_amount(self.env, package.price, package.currency_id)}

    def _read_packages(self, conv, student):
        values = [v for v in (self._package_value(p) for p in self.env["wahy.billing.package"].sudo().search(
            [("active", "=", True)])) if v]
        return (OK, values, []) if values else (EMPTY, [], [])

    def _student_subscriptions(self, conv, student):
        return self.env["wahy.subscription"].sudo().search(
            [("family_id", "=", conv.family_id.id), ("child_id", "=", student.id), ("state", "!=", "stopped")],
            order="state, start_date desc")

    def _read_subscription_state(self, conv, student):
        subs = self._student_subscriptions(conv, student)
        return (OK, [s.state for s in subs], []) if subs else (EMPTY, [], [])

    def _read_subscriptions(self, conv, student):
        subs = self._student_subscriptions(conv, student)
        if not subs:
            return EMPTY, [], []
        values, missing = [], []
        for sub in subs:
            schedule = conv._wahy_schedule_text(sub) or False
            if not schedule:
                missing.append("schedule")
            values.append({"state": sub.state, "teacher": sub.teacher_id.name, "subject": sub.subject_id.name or False,
                           "minutes": int(sub.duration_minutes or 0) or False, "per_week": sub.lessons_per_week,
                           "timezone": sub.timezone, "schedule": schedule,
                           "start_date": fields.Date.to_string(sub.start_date),
                           "pause_return_date": fields.Date.to_string(sub.pause_return_date) or False,
                           "remaining_this_month": sub.month_remaining, "lesson_balance": sub.credit_balance})
        return (INCOMPLETE if missing else OK), values, sorted(set(missing))

    def _read_subscription_package(self, conv, student):
        subs = self._student_subscriptions(conv, student)
        if not subs:
            return EMPTY, [], []
        values, missing = [], []
        for sub in subs:
            value = sub.billing_package_id and self._package_value(sub.billing_package_id)
            if not value:
                missing.append("billing_package_id")
            values.append(value or {"package": None})
        return (INCOMPLETE if missing else OK), values, sorted(set(missing))

    def _read_next_lessons(self, conv, student):
        subs = self._student_subscriptions(conv, student).filtered(lambda s: s.state == "active")
        values = [v for v in (conv._wahy_next_lesson(s) for s in subs) if v]
        return (OK, values, []) if values else (EMPTY, [], [])

    def _read_balance(self, conv, student):
        family = conv.family_id.sudo()
        if "amount_due" not in family._fields:
            raise UserError("amount_due field is not installed")
        moves = self.env["account.move"].sudo().search(
            [("partner_id", "child_of", family.partner_id.commercial_partner_id.id), ("move_type", "=", "out_invoice"),
             ("state", "=", "posted"), ("payment_state", "in", ("not_paid", "partial"))])
        if not moves and family.amount_due <= 0:
            return EMPTY, {"due": 0}, []
        today = fields.Date.context_today(self)
        late = moves.filtered(lambda m: m.invoice_date_due and m.invoice_date_due < today)
        return OK, {"due": family.amount_due,
                    "due_text": format_amount(self.env, family.amount_due, family.company_currency_id),
                    "open_invoices": len(moves), "late_invoices": len(late)}, []

    # Assembly ------------------------------------------------------------------------
    @api.model
    def _wahy_read(self, conv, name, role_code, student, how):
        """One source, read now, with its result. Never raises."""
        model, field_list, per_student, sensitive = SOURCES[name]
        entry = {"source": name, "model": model, "fields": field_list, "sensitive": sensitive,
                 "read_at": fields.Datetime.to_string(fields.Datetime.now()), "missing": []}
        if name not in ROLE_SOURCES.get(role_code, ()):
            entry.update(status=DENIED, value=None)
            return entry
        if per_student and how == "ask":
            entry.update(status=WITHHELD, value=None)
            return entry
        try:
            with self.env.cr.savepoint():
                status, value, missing = getattr(self, "_read_" + name)(conv, student)
            entry.update(status=status, value=value, missing=missing)
        except Exception as exc:  # any failure is a failed read; nothing stands in for the value
            _logger.warning("Wahy agent source %s failed: %s", name, exc)
            entry.update(status=FAILED, value=None, error=str(exc)[:200])
        entry["fingerprint"] = _fingerprint(entry.get("value"))
        return entry

    @api.model
    def wahy_assemble(self, conv, role_code, text):
        student, how = self._wahy_student(conv, text)
        sources = {name: self._wahy_read(conv, name, role_code, student, how)
                   for name in ROLE_SOURCES.get(role_code, ())}
        return {"role": role_code, "student": how, "student_id": student.id or False, "sources": sources}

    @api.model
    def wahy_recheck(self, conv, assembled):
        """Read every sensitive source again. Returns a list of what changed or failed; empty means safe."""
        problems = []
        student = self.env["wahy.child"].sudo().browse(assembled.get("student_id") or [])
        for name, old in assembled["sources"].items():
            if not old.get("sensitive") or old["status"] in (DENIED, WITHHELD):
                continue
            new = self._wahy_read(conv, name, assembled["role"], student, assembled["student"])
            if new["status"] == FAILED:
                problems.append({"source": name, "kind": "failed", "old": old.get("value"), "new": None})
            elif new["fingerprint"] != old["fingerprint"] or new["status"] != old["status"]:
                problems.append({"source": name, "kind": "changed", "old": old.get("value"), "new": new.get("value")})
        return problems

    @staticmethod
    def wahy_for_agent(assembled):
        """What the AI sees: each source's result and value, with no model internals."""
        data = {}
        for name, entry in assembled["sources"].items():
            item = {"status": entry["status"]}
            if entry["status"] in (OK, INCOMPLETE, EMPTY):
                item["value"] = entry["value"]
            if entry["status"] == INCOMPLETE:
                item["missing"] = entry["missing"]
            data[name] = item
        return {"student": assembled["student"], "data": data}


OUTCOMES = [("sent", "رد اتبعت"), ("held", "مسودة اتحجزت للمراجعة"), ("recheck_held", "اتحجزت: البيانات اتغيرت"),
            ("handoff_human", "حوّل لموظف"), ("booking_request", "طلب حجز"), ("booking_problem", "طلب حجز ما اتعملش"),
            ("booking_auto", "حجز تلقائي"), ("draft", "مسودة طلبها موظف")]


class AgentContextLog(models.Model):
    _name = "wahy.agent.context.log"
    _description = "Wahy agents: record of each data read"
    _order = "id desc"

    conversation_id = fields.Many2one("wahy.conversation", string="الرسالة", readonly=True, index=True,
                                      ondelete="cascade")
    family_id = fields.Many2one("wahy.family", string="الأسرة", readonly=True, index=True, ondelete="cascade")
    role_code = fields.Char(string="الدور", readonly=True)
    student_id = fields.Many2one("wahy.child", string="الطالب المختار", readonly=True, ondelete="set null")
    student = fields.Selection([("single", "طالب واحد"), ("named", "اتحدد من الرسالة"), ("ask", "لازم يسأل"),
                                ("none", "مفيش طلاب")], string="الطالب", readonly=True)
    sources = fields.Text(string="المصادر", readonly=True)
    status = fields.Selection([("ok", "سليمة"), ("incomplete", "فيها بيانات ناقصة"), ("failed", "مصدر فشل")],
                              string="الحالة", readonly=True, index=True)
    incomplete_sources = fields.Char(string="بيانات ناقصة", readonly=True)
    failed_sources = fields.Char(string="مصادر فشلت", readonly=True)
    knowledge_ids = fields.Many2many("wahy.inbox.resource", "wahy_agent_context_log_knowledge_rel", "log_id",
                                     "resource_id", string="المعرفة المستخدمة", readonly=True)
    recheck = fields.Text(string="التحقق الأخير قبل الإرسال", readonly=True)
    # What the agent run ended in, and what a person did with a held draft. Quality numbers read these.
    outcome = fields.Selection(OUTCOMES, string="نتيجة المساعد", readonly=True, index=True)
    staff_result = fields.Selection([("sent_as_is", "اتبعتت زي ما هي"), ("edited", "الموظف عدّلها")],
                                    string="الموظف عمل إيه في المسودة", readonly=True, index=True)
    staff_at = fields.Datetime(string="وقت قرار الموظف", readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get("wahy_context_log"):
            raise AccessError("سجل البيانات بيتكتب من المساعدين بس")
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.context.get("wahy_context_log") or set(vals) - {"recheck", "outcome", "staff_result", "staff_at"}:
            raise AccessError("سجل البيانات ما يتعدّلش")
        return super().write(vals)

    def unlink(self):
        if not self.env.su or not self.env.context.get("wahy_context_log"):
            raise AccessError("سجل البيانات ما يتمسحش")
        return super().unlink()

    @api.model
    def wahy_record(self, conv, assembled, knowledge_ids):
        sources = assembled["sources"]
        failed = [n for n, e in sources.items() if e["status"] == FAILED]
        incomplete = [n for n, e in sources.items() if e["status"] == INCOMPLETE]
        return self.sudo().with_context(wahy_context_log=True).create({
            "conversation_id": conv.id, "family_id": conv.family_id.id, "role_code": assembled["role"],
            "student": assembled["student"], "student_id": assembled.get("student_id") or False,
            "sources": json.dumps(sources, ensure_ascii=False, default=str, indent=1),
            "status": "failed" if failed else ("incomplete" if incomplete else "ok"),
            "failed_sources": ", ".join(failed) or False, "incomplete_sources": ", ".join(incomplete) or False,
            "knowledge_ids": [(6, 0, knowledge_ids)]})

    def wahy_outcome(self, outcome):
        if self:
            self.sudo().with_context(wahy_context_log=True).write({"outcome": outcome})

    def wahy_staff(self, sent_as_is):
        if self and self.outcome in ("held", "recheck_held", "booking_problem", "draft") and not self.staff_result:
            self.sudo().with_context(wahy_context_log=True).write(
                {"staff_result": "sent_as_is" if sent_as_is else "edited", "staff_at": fields.Datetime.now()})

    def wahy_assembled(self):
        self.ensure_one()
        return {"role": self.role_code, "student": self.student,
                "student_id": self.student_id.id, "sources": json.loads(self.sources or "{}")}


class Conversation(models.Model):
    _inherit = "wahy.conversation"

    wahy_context_log_id = fields.Many2one("wahy.agent.context.log", string="البيانات اللي اتبنى عليها الرد",
                                          readonly=True, copy=False, index="btree_not_null", ondelete="set null")
