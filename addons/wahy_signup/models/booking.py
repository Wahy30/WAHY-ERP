"""Trial requests from the form share the chat's request record, approval buttons and confirmation.

What this adds: the request can come from the form (with or without a WhatsApp chat), every pending request holds its
time, the time is read again with the same rule right before booking, the form never books by itself, and the family
always gets an email confirmation; WhatsApp is added when the chat can still take a free message.
"""
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

import uuid

from odoo.addons.wahy_inbox_agents.models.agents import arabic_label
from odoo.addons.wahy_inbox_agents.models.booking_request import (
    DEFAULT_CONFIRM_AR, DEFAULT_CONFIRM_EN, PARAM_CONFIRM_AR, PARAM_CONFIRM_EN, english_label)

from .hold import lock_teachers

SOURCES = [("chat", "الشات"), ("form", "الاستمارة"), ("staff", "الموظف")]
# The confirmation email's own state, read from the outgoing mail: waiting, sent, or failed.
EMAIL_STATES = [("none", "ما اتبعتش"), ("queued", "مستني الإرسال"), ("sent", "اتبعت"), ("failed", "فشل"),
                ("missing", "مفيش إيميل")]
MAIL_TO_EMAIL = {"outgoing": "queued", "sent": "sent", "received": "sent", "exception": "failed",
                 "cancel": "failed"}
# Odoo's own failure types, said in plain Arabic for the staff task. The technical reason stays on the request.
MAIL_FAILURE_AR = {
    "mail_email_invalid": "عنوان إيميل الأسرة غلط",
    "mail_email_missing": "مفيش عنوان إيميل",
    "mail_from_invalid": "عنوان الإيميل اللي بنبعت منه غلط",
    "mail_from_missing": "مفيش عنوان إيميل نبعت منه",
    "mail_smtp": "سيرفر الإيميل ما قبلش الرسالة",
    "mail_bl": "العنوان ده في قايمة الممنوعين من الإيميلات",
    "mail_optout": "الأسرة طالبة ما يوصلهاش إيميلات",
    "mail_dup": "نفس الإيميل اتبعت قبل كده",
    "mail_bounce": "الإيميل رجع",
    "mail_spam": "الإيميل اتعلّم كرسالة مزعجة",
}


def zone_city(zone_name):
    """The city part of a zone, as the family's English messages name it: 'Chicago', 'New York'."""
    return (zone_name or "").split("/")[-1].replace("_", " ") or zone_name


def zone_place(zone_name):
    """'القاهرة' for Cairo, else the city part of the zone: 'Chicago'."""
    if zone_name == "Africa/Cairo":
        return "القاهرة"
    return zone_city(zone_name)


def family_when(utc, zone_name, english=True):
    """The time for the family, with the city of its zone so a wrong zone is easy to spot:
    'Monday 21 December, 6:00 AM (Casablanca time)' or 'الاثنين 21 ديسمبر · 6:00 ص بتوقيت Casablanca'."""
    if english:
        return f"{english_label(utc, zone_name)} ({zone_city(zone_name)} time)"
    return f"{arabic_label(utc, zone_name)} بتوقيت {zone_place(zone_name)}"


class BookingRequest(models.Model):
    _inherit = "wahy.agent.booking.request"

    # A form family may have no WhatsApp chat yet.
    conversation_id = fields.Many2one(required=False)
    source = fields.Selection(SOURCES, string="المصدر", default="chat", required=True, readonly=True, index=True)
    signup_student_id = fields.Many2one("wahy.signup.student", string="من الاستمارة", readonly=True,
                                        ondelete="set null", index=True)
    subject_id = fields.Many2one("wahy.subject", string="المادة", readonly=True)
    teacher_gender = fields.Selection([("male", "Male"), ("female", "Female")], string="نوع المعلم المطلوب",
                                      readonly=True)
    touchpoint_id = fields.Many2one("wahy.mi.touchpoint", string="مصدر الحملة", readonly=True, ondelete="set null")
    timezone = fields.Char(string="توقيت الأسرة للطلب", readonly=True,
                           help="المنطقة الزمنية اللي الأسرة اختارتها في الاستمارة. التأكيد بالإيميل والواتساب بيكتب "
                                "الميعاد بيها، حتى لو ملف الأسرة فيه توقيت تاني.")
    hold_ids = fields.One2many("wahy.trial.hold", "request_id", string="حجز الميعاد المؤقت", readonly=True)
    hold_state = fields.Selection(related="hold_ids.state", string="حالة حجز الميعاد")
    hold_expires_at = fields.Datetime(related="hold_ids.expires_at", string="الحجز المؤقت لحد")
    email_state = fields.Selection(EMAIL_STATES, default="none", readonly=True, string="إيميل التأكيد")
    email_mail_id = fields.Many2one("mail.mail", string="رسالة الإيميل", readonly=True, ondelete="set null",
                                    index="btree_not_null")
    email_note = fields.Char(string="سبب فشل الإيميل", readonly=True)
    # One staff task per request: it changes as the request changes and closes when nothing is left to do.
    family_when = fields.Char(string="الميعاد بتوقيت الأسرة", compute="_compute_family_when",
                              help="نفس الميعاد بالتوقيت اللي الأسرة اختارته. خانة الميعاد فوقها بتوقيتك أنت.")
    owner_activity_id = fields.Many2one("mail.activity", string="مهمة الموظف", readonly=True, copy=False,
                                        ondelete="set null")

    @api.model_create_multi
    def create(self, vals_list):
        requests = super().create(vals_list)
        Hold = self.env["wahy.trial.hold"].sudo()
        now = fields.Datetime.now()
        # A time already past has nothing to hold; approval reads it again and refuses it.
        for request in requests.filtered(lambda r: r.state == "pending" and r.starts_at and r.starts_at > now):
            Hold._wahy_hold(request)
        return requests

    def _live_hold(self):
        return self.hold_ids.filtered(lambda h: h.state == "held")[:1]

    # The chat path: a time that was taken meanwhile is a plain "not free" answer, never a crash.
    @api.model
    def _wahy_from_agent(self, conv, role, booking, assembled):
        # The family's own held times still count as offered here, so a second request for the same student is
        # answered as "already has an open request" and not as "time taken".
        own = self.sudo().search([("family_id", "=", conv.family_id.id), ("state", "=", "pending")]).ids
        if own:
            self = self.with_context(wahy_skip_request_ids=own)
            conv = conv.with_context(wahy_skip_request_ids=own)
        try:
            with self.env.cr.savepoint():
                return super()._wahy_from_agent(conv, role, booking, assembled)
        except UserError:
            return False, "الميعاد اتحجز لحد تاني، اعرض مواعيد تانية"

    def _wahy_book(self, auto=False):
        self.ensure_one()
        request = self.sudo().try_lock_for_update()
        if not request or request.state != "pending":
            raise UserError("الطلب اتقفل بالفعل")
        # Same lock order as every other booking path (the teacher first), so two bookings wait for each other
        # instead of deadlocking.
        lock_teachers(self.env, request.teacher_id.ids)
        if auto and request.source != "chat":
            raise AccessError("الحجز التلقائي للشات بس، وطلبات الاستمارة بتستنى موافقة موظف")
        # Read the time again with the same rule as the offer, ignoring this request's own hold.
        free = self.env["wahy.trial.finder"].with_context(wahy_skip_request_ids=request.ids).wahy_is_free(
            request.teacher_id, request.starts_at, request.minutes or 30, subject=request.subject_id or None,
            gender=request.teacher_gender or None, min_notice_hours=0)
        approver = request.create_uid if auto else self.env.user
        if request.starts_at and request.starts_at <= fields.Datetime.now():
            request.hold_ids._wahy_release()
            request._flow().write({"state": "failed", "failure": "الميعاد فات", "auto": auto,
                                   "approved_by_id": approver.id, "approved_on": fields.Datetime.now()})
            request._wahy_tell_owner(_("الترايل فشل: الميعاد فات"),
                                     _("الأسرة ما اتقالهاش إنه اتحجز. اعرض عليهم مواعيد تانية."))
            return False
        if not free:
            request.hold_ids._wahy_release()
            request._flow().write({"state": "failed", "failure": "الميعاد ما بقاش فاضي وقت الموافقة", "auto": auto,
                                   "approved_by_id": approver.id, "approved_on": fields.Datetime.now()})
            request._wahy_tell_owner(_("الترايل فشل: الميعاد اتحجز"),
                                     _("الأسرة ما اتقالهاش إنه اتحجز. اعرض عليهم مواعيد تانية."))
            return False
        # The hold steps aside for the real booking (same transaction, teacher row locked).
        request.hold_ids._wahy_release("booked")
        if request.conversation_id:
            result = super()._wahy_book(auto=auto)
            # The chat already has the inbox's own note; only a task that exists is brought up to date.
            if request.state == "failed" and request._wahy_open_task():
                request._wahy_tell_owner(_("الترايل فشل: %s") % (request.failure or "")[:60],
                                         _("الأسرة ما اتقالهاش إنه اتحجز."), chat=False)
            return result
        return request._wahy_book_without_chat(approver)

    def _wahy_book_without_chat(self, approver):
        """A form family with no WhatsApp chat: the same checks as the inbox booking screen, then the session."""
        request = self.sudo()
        family = request.family_id
        child = request.child_id
        problem = False
        if not family.active or not request.teacher_id.active:
            problem = "الأسرة أو المدرّس مش نشط"
        elif not child or child.family_id != family or not child.active:
            problem = "الطالب مش تبع الأسرة دي"
        elif request.starts_at <= fields.Datetime.now():
            problem = "الميعاد فات"
        elif self.env["wahy.session"].sudo().search_count([
                ("child_id", "=", child.id), ("kind", "=", "trial"), ("state", "=", "booked"),
                ("starts_at", ">=", fields.Datetime.now())], limit=1):
            problem = "للطالب حجز تجربة قادم"
        session = self.env["wahy.session"]
        if not problem:
            try:
                with self.env.cr.savepoint():
                    session = self.env["wahy.session"].sudo().create({
                        "name": "تجربة · " + child.name, "kind": "trial", "state": "booked",
                        "starts_at": request.starts_at, "duration_minutes": request.minutes or 30,
                        "teacher_id": request.teacher_id.id, "child_id": child.id})
                    if family.stage in ("new_conversation", "qualified"):
                        family.write({"stage": "trial_booked"})
            except Exception as exc:  # noqa: BLE001 - the database refusal is the answer
                problem = str(exc)[:250]
        if problem:
            request._flow().write({"state": "failed", "failure": problem, "approved_by_id": approver.id,
                                   "approved_on": fields.Datetime.now()})
            request._wahy_tell_owner(_("الترايل فشل: %s") % problem[:60],
                                     _("الأسرة ما اتقالهاش إنه اتحجز."))
            return False
        if hasattr(session, "_wahy_create_google_meeting") and not session.join_url:
            try:
                with self.env.cr.savepoint():
                    session._wahy_create_google_meeting()
            except Exception:  # noqa: BLE001 - Google not connected is not a booking error
                pass
        request._flow().write({"state": "booked", "session_id": session.id, "approved_by_id": approver.id,
                               "approved_on": fields.Datetime.now()})
        request._wahy_confirm()
        return True

    def action_reject(self):
        self.ensure_one()
        if self.conversation_id:
            result = super().action_reject()
        else:
            # A form request has no chat to note it in: the same checks and record, and a to-do for the owner.
            self._check_decider()
            if self.state != "pending":
                raise UserError("الطلب اتقفل بالفعل")
            self.sudo()._flow().write({"state": "rejected", "approved_by_id": self.env.uid,
                                       "approved_on": fields.Datetime.now(), "failure": "رفضه الموظف"})
            result = True
        self.hold_ids._wahy_release()
        self.sudo()._wahy_close_task(_("اترفض"))
        return result

    # Confirmation: email always; WhatsApp too when the chat can still take a free message. ---------------
    def _wahy_confirm(self):
        self.ensure_one()
        chat_ok = False
        if self.conversation_id:
            chat_ok = super()._wahy_confirm()
        else:
            chat_ok = self._wahy_confirm_open_chat()
        email_ok = self._wahy_confirm_email()
        if not chat_ok and not email_ok:
            self._wahy_tell_owner(_("الترايل اتحجز وما وصلش تأكيد للأسرة"), _("أكّد لهم بنفسك."))
        else:
            self.sudo()._wahy_close_task(_("اتحجز: %s") % self._wahy_when_for_staff())
        return chat_ok or email_ok

    def _wahy_confirm_open_chat(self):
        """A form request has no chat message of its own: use the family's WhatsApp chat if it can still take a
        free message (the customer wrote in the last 24 hours). The same editable confirmation text as the chat."""
        request = self.sudo()
        family = request.family_id
        Conv = self.env["wahy.conversation"].sudo()
        last_in = Conv.search([("family_id", "=", family.id), ("provider", "=", "meta"), ("direction", "=", "in"),
                               ("occurred_at", ">", fields.Datetime.now() - timedelta(hours=24))],
                              order="occurred_at desc, id desc", limit=1)
        if not last_in:
            return False
        english = family.language != "ar"
        params = self.env["ir.config_parameter"].sudo()
        template = (params.get_str(PARAM_CONFIRM_EN) or DEFAULT_CONFIRM_EN) if english else \
            (params.get_str(PARAM_CONFIRM_AR) or DEFAULT_CONFIRM_AR)
        zone = request._wahy_zone()
        when = family_when(request.starts_at, zone, english)
        try:
            text = template.format(student=request._wahy_student_label(), when=when)
        except (KeyError, IndexError, ValueError):
            text = DEFAULT_CONFIRM_EN.format(student=request._wahy_student_label(), when=when)
        latest = Conv.search(last_in._thread_domain(), order="occurred_at desc, id desc", limit=1)
        try:
            with self.env.cr.savepoint():
                last_in._queue_reply(text, str(uuid.uuid4()), latest.id, plan=f"booking:{request.id}")
        except (UserError, AccessError) as exc:
            request._flow().write({"confirm_state": "blocked", "confirm_note": str(exc)[:250]})
            return False
        request._flow().write({"confirm_state": "queued", "confirm_note": text[:250]})
        return True

    def _wahy_confirm_email(self):
        """Queue the confirmation email. Its real outcome (sent or failed) comes from the mail itself."""
        request = self.sudo()
        family = request.family_id
        if not family.email:
            request._flow().write({"email_state": "missing", "email_mail_id": False, "email_note": False})
            return False
        template = self.env.ref("wahy_signup.mail_trial_confirmed", raise_if_not_found=False)
        if not template:
            return False
        mail_id = template.sudo().send_mail(request.id, force_send=False,
                                            email_values={"email_to": family.email, "recipient_ids": []})
        request._flow().write({"email_state": "queued", "email_mail_id": mail_id, "email_note": False})
        return True

    def _wahy_email_update(self):
        """Called when the outgoing mail changes state. A failure tells the family's owner, once."""
        for request in self.sudo():
            mail = request.email_mail_id
            new = MAIL_TO_EMAIL.get(mail.state) if mail else False
            if not new or new == request.email_state:
                continue
            was = request.email_state
            request._flow().write({"email_state": new,
                                   "email_note": (mail.failure_reason or "")[:250] if new == "failed" else False})
            if new == "failed" and was != "failed":
                why = MAIL_FAILURE_AR.get(mail.failure_type) or _("سبب غير معروف، والتفاصيل في الطلب")
                request._wahy_tell_owner(_("إيميل تأكيد الترايل ما وصلش"),
                                         _("%s. اضغط إعادة الإرسال من الطلب، أو أكّد لهم بنفسك.") % why)
            elif new == "sent" and request.state == "booked":
                request._wahy_close_task(_("إيميل التأكيد اتبعت"))

    def action_wahy_retry_email(self):
        """Staff: send the confirmation email again after a failure or after adding the family's email."""
        self.ensure_one()
        self._check_decider()
        if self.state != "booked":
            raise UserError(_("التأكيد بيتبعت بعد الحجز بس"))
        if self.email_state not in ("failed", "missing"):
            raise UserError(_("الإيميل مش فاشل، مفيش داعي لإعادة الإرسال"))
        return self._wahy_confirm_email()

    def _wahy_zone(self):
        """The zone the family chose for this request in the form, else the family's own."""
        self.ensure_one()
        return self.timezone or self.family_id.timezone or "Africa/Cairo"

    def _wahy_when_label(self):
        self.ensure_one()
        return family_when(self.starts_at, self._wahy_zone())

    @api.depends("starts_at", "timezone", "family_id.timezone")
    def _compute_family_when(self):
        for request in self:
            request.family_when = family_when(request.starts_at, request._wahy_zone(), english=False) \
                if request.starts_at else False

    def _wahy_student_label(self):
        self.ensure_one()
        return self.session_id.child_id.name or self.child_id.name or self.student_name or ""

    # Held times that run out keep the request; the owner is told. ----------------------------------
    def _wahy_hold_expired(self):
        for request in self.filtered(lambda r: r.state == "pending"):
            request._wahy_tell_owner(_("ترايل مستني موافقتك"),
                                     _("الحجز المؤقت خلص والميعاد اتفك. الطلب لسه مفتوح، والميعاد هيتفحص تاني "
                                       "وقت الموافقة."))

    def _wahy_staff_zone(self):
        self.ensure_one()
        return self.sudo().family_id.owner_id.tz or "Africa/Cairo"

    def _wahy_when_for_staff(self):
        """'الاثنين 21 ديسمبر · 6:30 ص بتوقيت القاهرة (الأحد 20 ديسمبر · 10:30 م بتوقيت الأسرة، Chicago)'."""
        self.ensure_one()
        if not self.starts_at:
            return ""
        staff, family = self._wahy_staff_zone(), self._wahy_zone()
        text = _("%(when)s بتوقيت %(place)s", when=arabic_label(self.starts_at, staff), place=zone_place(staff))
        theirs = arabic_label(self.starts_at, family)
        if theirs != arabic_label(self.starts_at, staff):
            text += _(" (%(when)s بتوقيت الأسرة، %(place)s)", when=theirs, place=zone_place(family))
        return text

    def _wahy_open_task(self):
        task = self.sudo().owner_activity_id.exists()
        return task if task and getattr(task, "active", True) and not getattr(task, "date_done", False) else \
            self.env["mail.activity"]

    def _wahy_tell_owner(self, what, detail="", chat=True):
        """One task per request on the family, kept up to date: a short title (student · what), then the time in
        the staff's and the family's zones, the teacher, and what to do. A note in the chat when there is one."""
        self.ensure_one()
        request = self.sudo()
        student = request._wahy_student_label()
        summary = f"{student} · {what}" if student else what
        lines = [request._wahy_when_for_staff(), request.teacher_id.name or "", detail]
        note = "<br/>".join(line for line in lines if line)
        if chat and request.conversation_id:
            request.conversation_id._internal_note(f"{summary}: {' · '.join(l for l in lines if l)}",
                                                   request.family_id.owner_id.id)
        owner = request.family_id.owner_id or self.env.ref("base.user_admin", raise_if_not_found=False)
        if not owner:
            return
        values = {"summary": summary[:120], "note": note, "user_id": owner.id,
                  "date_deadline": fields.Date.context_today(self)}
        task = request._wahy_open_task()
        if task:
            task.write(values)
        else:
            task = request.family_id.activity_schedule("mail.mail_activity_data_todo", **values)
            request._flow().write({"owner_activity_id": task.id})

    def _wahy_close_task(self, outcome):
        """Mark the request's open task done, with what happened, so it leaves the family's to-do list."""
        for request in self.sudo():
            task = request._wahy_open_task()
            if task:
                task.action_feedback(feedback=f"{request._wahy_student_label()} · {outcome}")


class Followup(models.Model):
    _inherit = "wahy.followup"

    @api.model
    def _wahy_callback(self, family, student_name, note):
        return self.sudo().create({
            "name": _("Call back: no suitable trial time for %s") % student_name,
            "scope": "family", "family_id": family.id, "assignee_id": family.owner_id.id or False,
            "due_date": fields.Date.context_today(self) + timedelta(days=1), "description": note,
        })


class MailMail(models.Model):
    _inherit = "mail.mail"

    def write(self, vals):
        result = super().write(vals)
        if "state" in vals and self.ids:
            # Odoo marks a mail failed just before it sends it, then writes the real outcome. Read the state once,
            # right before the transaction commits, so a mail that is sent is never reported as failed.
            pending = self.env.cr.precommit.data.setdefault("wahy_signup.mail_ids", set())
            if not pending:
                env = self.env(su=True)

                def update():
                    ids = env.cr.precommit.data.pop("wahy_signup.mail_ids", set())
                    if ids:
                        env["wahy.agent.booking.request"].search([("email_mail_id", "in", list(ids))]) \
                            ._wahy_email_update()
                self.env.cr.precommit.add(update)
            pending.update(self.ids)
        return result
