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
        if not free:
            request.hold_ids._wahy_release()
            request._flow().write({"state": "failed", "failure": "الميعاد ما بقاش فاضي وقت الموافقة", "auto": auto,
                                   "approved_by_id": approver.id, "approved_on": fields.Datetime.now()})
            request._wahy_tell_owner(_("طلب التجربة %s فشل: الميعاد ما بقاش فاضي. اعرض على الأسرة مواعيد تانية.")
                                     % request.name)
            return False
        # The hold steps aside for the real booking (same transaction, teacher row locked).
        request.hold_ids._wahy_release("booked")
        if request.conversation_id:
            return super()._wahy_book(auto=auto)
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
            request._wahy_tell_owner(_("طلب التجربة %(name)s فشل (%(why)s). الأسرة ما اتقالهاش إنه اتحجز.",
                                       name=request.name, why=problem))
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
            self._wahy_tell_owner(_("الحصة اتحجزت (%s) بس ما وصلش للأسرة أي تأكيد. أكّد لهم بنفسك.") % self.name)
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
        when = english_label(request.starts_at, zone) if english else arabic_label(request.starts_at, zone)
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
                request._wahy_tell_owner(_("إيميل تأكيد التجربة %(name)s ما وصلش للأسرة (%(why)s). اضغط إعادة الإرسال "
                                           "أو أكّد لهم بنفسك.", name=request.name,
                                           why=(mail.failure_reason or "سبب غير معروف")[:120]))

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
        return english_label(self.starts_at, self._wahy_zone())

    def _wahy_student_label(self):
        self.ensure_one()
        return self.session_id.child_id.name or self.child_id.name or self.student_name or ""

    # Held times that run out keep the request; the owner is told. ----------------------------------
    def _wahy_hold_expired(self):
        for request in self.filtered(lambda r: r.state == "pending"):
            request._wahy_tell_owner(_("الميعاد المحجوز مؤقتًا لطلب %s خلصت مدته واتفك. الطلب لسه مفتوح، والميعاد "
                                       "هيتفحص تاني وقت الموافقة.") % request.name)

    def _wahy_tell_owner(self, text):
        """A note in the chat when there is one; always a to-do for the family's owner."""
        self.ensure_one()
        request = self.sudo()
        if request.conversation_id:
            request.conversation_id._internal_note(text, request.family_id.owner_id.id)
        owner = request.family_id.owner_id or self.env.ref("base.user_admin", raise_if_not_found=False)
        if owner:
            request.family_id.activity_schedule("mail.mail_activity_data_todo", summary=text[:120], note=text,
                                                user_id=owner.id,
                                                date_deadline=fields.Date.context_today(self))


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
            requests = self.env["wahy.agent.booking.request"].sudo().search([("email_mail_id", "in", self.ids)])
            requests._wahy_email_update()
        return result
