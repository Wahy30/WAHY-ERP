from collections import defaultdict
from datetime import datetime, time, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import SQL, format_datetime

from .sales import CUSTOMER_GROUPS


DERIVED_LINKS = {"teacher_user_id", "family_id", "customer_partner_id"}


def _check_derived_links(vals):
    if DERIVED_LINKS.intersection(vals):
        raise AccessError(_("Teacher access and the paying contact are derived from the linked records."))


def _mark_scheduling_change(records):
    if not records:
        return
    # A row version makes concurrent validation retry under REPEATABLE READ,
    # including changes on different sessions for the same teacher or student.
    records.flush_recordset(["schedule_revision"])
    records.env.cr.execute(SQL(
        "UPDATE %s SET schedule_revision = schedule_revision + 1 WHERE id IN %s",
        SQL.identifier(records._table), tuple(records.ids),
    ))
    records.invalidate_recordset(["schedule_revision"], flush=False)


def _local_week_bounds(instant, zone):
    local_date = pytz.UTC.localize(instant).astimezone(zone).date()
    monday = local_date - timedelta(days=local_date.weekday())
    return tuple(
        zone.localize(datetime.combine(day, time.min), is_dst=False).astimezone(pytz.UTC).replace(tzinfo=None)
        for day in (monday, monday + timedelta(days=7))
    )


class WahyTeacher(models.Model):
    _inherit = "wahy.teacher"

    schedule_revision = fields.Integer(default=0, required=True, readonly=True, copy=False, groups="base.group_system")
    legacy_ref = fields.Char(string="Legacy Reference", copy=False)
    _legacy_ref_unique = models.Constraint("UNIQUE(legacy_ref)", "The legacy reference must be unique.")

    user_id = fields.Many2one(
        "res.users", string="Teacher Login", ondelete="set null",
        domain="[('share', '=', False)]", copy=False,
        groups="base.group_system,wahy_core.group_wahy_owner,wahy_core.group_wahy_management",
    )
    _unique_login = models.Constraint("UNIQUE(user_id)", "A login can only be linked to one teacher.")

    @api.constrains("user_id")
    def _check_teacher_login(self):
        for teacher in self:
            if teacher.user_id and not teacher.user_id.has_group("wahy_core.group_wahy_teacher"):
                raise ValidationError(_("Assign the Wahy Teacher role to the linked login first."))

    gender = fields.Selection([("male", "Male"), ("female", "Female")], tracking=True)
    timezone = fields.Selection(selection="_get_wahy_timezones", default="Africa/Cairo")
    subject_ids = fields.Many2many("wahy.subject", string="Subjects")
    availability_ids = fields.One2many("wahy.availability", "teacher_id")

    @api.model
    def _get_wahy_timezones(self):
        return self.env["res.partner"]._fields["tz"]._description_selection(self.env)


class WahyChild(models.Model):
    _inherit = "wahy.child"

    schedule_revision = fields.Integer(default=0, required=True, readonly=True, copy=False, groups="base.group_system")


class WahySubject(models.Model):
    _name = "wahy.subject"
    _description = "Wahy Subject"
    _order = "name"

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)


class WahyAvailability(models.Model):
    _name = "wahy.availability"
    _description = "Wahy Teacher Availability"
    _order = "weekday, start_hour"

    legacy_ref = fields.Char(string="Legacy Reference", copy=False)
    _legacy_ref_unique = models.Constraint("UNIQUE(legacy_ref)", "The legacy reference must be unique.")

    teacher_id = fields.Many2one("wahy.teacher", required=True, ondelete="cascade", index=True)
    weekday = fields.Selection(
        [("0", "Monday"), ("1", "Tuesday"), ("2", "Wednesday"), ("3", "Thursday"),
         ("4", "Friday"), ("5", "Saturday"), ("6", "Sunday")],
        required=True,
    )
    start_hour = fields.Float(required=True)
    end_hour = fields.Float(required=True)

    _valid_hours = models.Constraint(
        "CHECK(start_hour >= 0 AND end_hour <= 24 AND end_hour > start_hour)",
        "Availability must start and end within the same day.",
    )


class WahySubscription(models.Model):
    _name = "wahy.subscription"
    _description = "Wahy Subscription"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "start_date desc, id desc"

    name = fields.Char(required=True, tracking=True)
    legacy_ref = fields.Char(string="Legacy Reference", copy=False)
    child_id = fields.Many2one("wahy.child", required=True, ondelete="restrict", index=True, tracking=True)
    family_id = fields.Many2one(related="child_id.family_id", store=True, index=True)
    customer_partner_id = fields.Many2one(related="family_id.partner_id", string="Paying Contact",
                                          store=True, index=True, groups=CUSTOMER_GROUPS)
    teacher_id = fields.Many2one("wahy.teacher", required=True, ondelete="restrict", index=True, tracking=True)
    teacher_user_id = fields.Many2one(related="teacher_id.user_id", store=True, index=True, groups=False)
    subject_id = fields.Many2one("wahy.subject", ondelete="restrict")
    start_date = fields.Date(required=True, tracking=True)
    end_date = fields.Date(tracking=True)
    pause_return_date = fields.Date(tracking=True)
    stop_reason = fields.Char(tracking=True)
    duration_minutes = fields.Selection(
        [("30", "30 minutes"), ("45", "45 minutes"), ("60", "60 minutes")],
        required=True, default="30",
    )
    lessons_per_week = fields.Integer(required=True, default=2)
    state = fields.Selection(
        [("active", "Active"), ("paused", "Paused"), ("stopped", "Stopped")],
        required=True, default="active", tracking=True,
    )
    session_ids = fields.One2many("wahy.session", "subscription_id")
    slot_ids = fields.One2many("wahy.subscription.slot", "subscription_id")
    timezone = fields.Selection(selection="_get_wahy_timezones", required=True, default="Africa/Cairo")

    @api.model
    def _get_wahy_timezones(self):
        return self.env["wahy.teacher"]._get_wahy_timezones()

    _legacy_ref_unique = models.Constraint("UNIQUE(legacy_ref)", "The legacy subscription reference must be unique.")
    _valid_frequency = models.Constraint("CHECK(lessons_per_week BETWEEN 1 AND 7)", "Set one to seven lessons per week.")
    _valid_dates = models.Constraint("CHECK(end_date IS NULL OR end_date >= start_date)", "The end date precedes the start date.")
    _pause_requires_date = models.Constraint("CHECK(state <> 'paused' OR pause_return_date IS NOT NULL)", "A paused subscription needs a return date.")
    _stop_requires_details = models.Constraint(
        "CHECK(state <> 'stopped' OR (end_date IS NOT NULL AND NULLIF(btrim(stop_reason), '') IS NOT NULL))",
        "A stopped subscription needs an end date and reason.",
    )


    @api.model_create_multi
    def create(self, vals_list):
        _check_derived_links(key[8:] for key in self.env.context if key.startswith("default_"))
        for vals in vals_list:
            _check_derived_links(vals)
        return super().create(vals_list)

    def write(self, vals):
        _check_derived_links(vals)
        if "child_id" in vals:
            changed = self.filtered(lambda subscription: subscription.child_id.id != vals["child_id"])
            if changed.session_ids or self.env["wahy.progress"].search_count(
                [("subscription_id", "in", changed.ids)], limit=1
            ):
                raise ValidationError(_("The student cannot change after lessons or progress reports are recorded."))
        return super().write(vals)

    def action_open_monthly_progress(self):
        self.ensure_one()
        self.check_access("read")
        if not self.env.su and not self._wahy_staff_can_edit():
            if not self.env.user.has_group("wahy_core.group_wahy_teacher") or self.teacher_id.sudo().user_id.id != self.env.uid:
                raise AccessError(_("You can prepare reports only for your own subscriptions."))
        if self.state == "stopped":
            raise UserError(_("The subscription has stopped. Open its existing progress reports instead."))
        month = fields.Date.context_today(self.with_context(tz=self.timezone)).replace(day=1)
        reports = self.env["wahy.progress"]
        existing = reports.sudo().search([
            ("subscription_id", "=", self.id), ("month", "=", month), ("current", "=", True),
        ], limit=1)
        if existing:
            report = existing.with_env(self.env)
            report.check_access("read")
        else:
            report = reports.sudo().with_context({}).create({
                "name": _("Progress Report %(month)s", month=month.strftime("%Y-%m")),
                "subscription_id": self.id,
                "month": month,
            }).with_env(self.env)
        return report._open_form()

    def _wahy_staff_can_edit(self):
        return self.env.user.has_groups(
            "base.group_system,wahy_core.group_wahy_owner,wahy_core.group_wahy_management,wahy_core.group_wahy_coordination"
        )

    def action_generate_lessons(self):
        self.ensure_one()
        self.check_access("write")
        if self.state != "active" or not self.slot_ids:
            raise UserError(_("Add weekly slots to an active subscription before generating lessons."))
        if len(self.slot_ids) != self.lessons_per_week:
            raise UserError(_("The number of weekly slots must match the subscription frequency."))

        timezone = pytz.timezone(self.timezone)
        today = fields.Date.context_today(self.with_context(tz=self.timezone))
        first_day = max(today, self.start_date)
        final_day = today + timedelta(days=13)
        if self.end_date:
            final_day = min(final_day, self.end_date - timedelta(days=1))
        existing_starts = set(self.session_ids.mapped("starts_at"))
        session_values = []
        for offset in range((final_day - first_day).days + 1):
            day = first_day + timedelta(days=offset)
            for slot in self.slot_ids.filtered(lambda slot: int(slot.weekday) == day.weekday()):
                local = datetime.combine(day, time.min) + timedelta(minutes=round(slot.start_hour * 60))
                try:
                    starts_at = timezone.localize(local, is_dst=None).astimezone(pytz.UTC).replace(tzinfo=None)
                except (pytz.AmbiguousTimeError, pytz.NonExistentTimeError) as exc:
                    raise UserError(_("The slot on %(date)s is ambiguous or skipped in %(timezone)s.",
                                      date=day, timezone=self.timezone)) from exc
                if starts_at in existing_starts:
                    continue
                existing_starts.add(starts_at)
                session_values.append({
                    "name": self.name,
                    "kind": "lesson",
                    "subscription_id": self.id,
                    "child_id": self.child_id.id,
                    "teacher_id": self.teacher_id.id,
                    "starts_at": starts_at,
                    "duration_minutes": int(self.duration_minutes),
                })

        self.env["wahy.session"].create(session_values)
        return {
            "type": "ir.actions.act_window",
            "name": _("Subscription Lessons"),
            "res_model": "wahy.session",
            "views": [(False, "list"), (False, "form")],
            "domain": [("subscription_id", "=", self.id)],
            "context": {
                "default_kind": "lesson",
                "default_state": "scheduled",
                "default_subscription_id": self.id,
                "default_child_id": self.child_id.id,
                "default_teacher_id": self.teacher_id.id,
                "default_duration_minutes": int(self.duration_minutes),
            },
        }


class WahySubscriptionSlot(models.Model):
    _name = "wahy.subscription.slot"
    _description = "Wahy Weekly Subscription Slot"
    _order = "weekday, start_hour"

    legacy_ref = fields.Char(string="Legacy Reference", copy=False)
    _legacy_ref_unique = models.Constraint("UNIQUE(legacy_ref)", "The legacy reference must be unique.")

    subscription_id = fields.Many2one("wahy.subscription", required=True, ondelete="cascade", index=True)
    weekday = fields.Selection(selection="_get_weekdays", required=True)
    start_hour = fields.Float(required=True, digits=(5, 3))

    @api.model
    def _get_weekdays(self):
        return self.env["wahy.availability"]._fields["weekday"]._description_selection(self.env)

    _valid_hour = models.Constraint(
        "CHECK(round(start_hour * 60) BETWEEN 0 AND 1439)", "Choose a start time within the day."
    )
    _unique_slot = models.Constraint(
        "UNIQUE(subscription_id, weekday, start_hour)", "This weekly slot already exists."
    )


SESSION_STATES = [
    ("scheduled", "Scheduled"), ("held", "Held"), ("student_absent", "Student Absent"),
    ("teacher_absent", "Teacher Absent"), ("cancelled", "Cancelled"),
    ("rescheduled", "Rescheduled"), ("booked", "Booked"), ("attended", "Attended"),
    ("no_show", "No Show"),
]


class WahySession(models.Model):
    _name = "wahy.session"
    _description = "Wahy Lesson or Trial"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "starts_at desc, id desc"

    name = fields.Char(required=True)
    kind = fields.Selection([("lesson", "Lesson"), ("trial", "Trial")], required=True, index=True)
    legacy_ref = fields.Char(string="Legacy Reference", copy=False)
    subscription_id = fields.Many2one("wahy.subscription", ondelete="restrict", index=True)
    child_id = fields.Many2one("wahy.child", required=True, ondelete="restrict", index=True)
    family_id = fields.Many2one(related="child_id.family_id", store=True, index=True)
    customer_partner_id = fields.Many2one(related="family_id.partner_id", string="Paying Contact",
                                          store=True, index=True, groups=CUSTOMER_GROUPS)
    teacher_id = fields.Many2one("wahy.teacher", required=True, ondelete="restrict", index=True)
    teacher_user_id = fields.Many2one(related="teacher_id.user_id", store=True, index=True, groups=False)
    starts_at = fields.Datetime(required=True, index=True, tracking=True)
    family_start_preview = fields.Char(string="Family time", compute="_compute_start_preview")
    teacher_start_preview = fields.Char(string="Teacher time", compute="_compute_start_preview")
    ends_at = fields.Datetime(compute="_compute_ends_at", store=True, precompute=True)
    duration_minutes = fields.Integer(required=True, default=30, tracking=True)
    state = fields.Selection(SESSION_STATES, required=True, default="scheduled", tracking=True)
    changed_by = fields.Selection([("family", "Family"), ("teacher", "Teacher"), ("academy", "Academy")])
    replacement_id = fields.Many2one("wahy.session", ondelete="restrict", index=True)
    join_url = fields.Char()
    notes = fields.Text()

    _legacy_ref_unique = models.Constraint("UNIQUE(kind, legacy_ref)", "The legacy session reference must be unique for this session type.")
    _valid_session = models.Constraint(
        """CHECK(
          (kind = 'trial' AND subscription_id IS NULL AND duration_minutes BETWEEN 15 AND 120
            AND state IN ('booked', 'attended', 'no_show', 'cancelled', 'rescheduled'))
          OR
          (kind = 'lesson' AND subscription_id IS NOT NULL AND duration_minutes IN (30, 45, 60)
            AND state IN ('scheduled', 'held', 'student_absent', 'teacher_absent', 'cancelled', 'rescheduled'))
        )""",
        "Check the session type, status, duration and subscription.",
    )
    _unique_subscription_start = models.Constraint(
        "UNIQUE(subscription_id, starts_at)", "The subscription already has a lesson starting at this time."
    )
    _teacher_overlap = models.Constraint(
        """EXCLUDE USING gist (
            int8range(teacher_id::bigint, teacher_id::bigint + 1) WITH &&,
            (tsrange(starts_at, starts_at + duration_minutes * interval '1 minute')) WITH &&
        ) WHERE (state NOT IN ('cancelled', 'rescheduled')) DEFERRABLE INITIALLY IMMEDIATE""",
        "The teacher already has a lesson or trial at this time.",
    )
    _student_overlap = models.Constraint(
        """EXCLUDE USING gist (
            int8range(child_id::bigint, child_id::bigint + 1) WITH &&,
            (tsrange(starts_at, starts_at + duration_minutes * interval '1 minute')) WITH &&
        ) WHERE (state NOT IN ('cancelled', 'rescheduled')) DEFERRABLE INITIALLY IMMEDIATE""",
        "The student already has a lesson or trial at this time.",
    )

    @api.depends("starts_at", "duration_minutes")
    def _compute_ends_at(self):
        for session in self:
            session.ends_at = session.starts_at and session.starts_at + timedelta(minutes=session.duration_minutes)

    @api.depends("starts_at", "subscription_id.timezone", "teacher_id.timezone")
    @api.depends_context("lang")
    def _compute_start_preview(self):
        for session in self:
            for field, timezone in (
                ("family_start_preview", session.subscription_id.timezone),
                ("teacher_start_preview", session.teacher_id.timezone),
            ):
                session[field] = (
                    f"{format_datetime(self.env, session.starts_at, tz=timezone, dt_format='EEEE, d MMM y, HH:mm')} · {timezone}"
                    if session.starts_at and timezone else False
                )

    def action_mark_held(self):
        return self._mark_own_attendance("held", "attended")

    def action_mark_student_absent(self):
        return self._mark_own_attendance("student_absent", "no_show")

    def _mark_own_attendance(self, lesson_state, trial_state):
        self.ensure_one()
        self.check_access("read")
        if not self.teacher_id.sudo().user_id or self.teacher_id.sudo().user_id.id != self.env.uid:
            raise AccessError(_("You can record attendance only for your own sessions."))
        if self.state not in ("scheduled", "booked") or self.starts_at > fields.Datetime.now():
            raise UserError(_("Attendance can only be recorded on a booked or scheduled session that has begun."))
        self.sudo().with_context({}, mail_create_nosubscribe=True).write({
            "state": lesson_state if self.kind == "lesson" else trial_state,
        })
        return True

    @api.model_create_multi
    def create(self, vals_list):
        _check_derived_links(key[8:] for key in self.env.context if key.startswith("default_"))
        for vals in vals_list:
            _check_derived_links(vals)
        return super().create(vals_list)

    def write(self, vals):
        _check_derived_links(vals)
        if "kind" in vals and any(session.kind != vals["kind"] for session in self):
            raise ValidationError(_("The session type cannot change after booking."))
        if "child_id" in vals:
            self.check_access("write")
            _mark_scheduling_change(self.sudo().child_id)
        return super().write(vals)

    @api.onchange("subscription_id")
    def _onchange_subscription(self):
        if self.subscription_id:
            self.child_id = self.subscription_id.child_id
            self.teacher_id = self.subscription_id.teacher_id
            self.duration_minutes = int(self.subscription_id.duration_minutes)

    @api.constrains("subscription_id", "child_id", "state", "kind", "changed_by", "replacement_id")
    def _check_session_links(self):
        for session in self:
            if session.subscription_id and session.child_id != session.subscription_id.child_id:
                raise ValidationError(_("Select the student on the subscription."))
            if session.kind == "lesson" and session.state in ("cancelled", "rescheduled") and not session.changed_by:
                raise ValidationError(_("Select who changed the lesson."))

    @api.constrains("child_id", "state", "kind", "replacement_id")
    def _check_reschedule_links(self):
        sessions = self.sudo()
        incoming = sessions.search([("replacement_id", "in", sessions.ids), ("state", "=", "rescheduled")])
        sources = (sessions | incoming).filtered(lambda session: session.state == "rescheduled")
        _mark_scheduling_change(sources.child_id)
        for source in sources:
            visited = {source.id}
            session = source
            while session.state == "rescheduled":
                replacement = session.replacement_id
                if not replacement or replacement.kind != source.kind or replacement.child_id != source.child_id:
                    raise ValidationError(_("Link a replacement session of the same type for the same student."))
                if replacement.id in visited:
                    raise ValidationError(_("A reschedule chain cannot return to a session already in the chain."))
                visited.add(replacement.id)
                session = replacement

    @api.constrains("teacher_id", "child_id", "starts_at", "duration_minutes", "state")
    def _check_future_booking_capacity(self):
        now = fields.Datetime.now()
        bookings = self.sudo().filtered(
            lambda session: session.state in ("scheduled", "booked") and session.starts_at >= now
        )
        _mark_scheduling_change(bookings.child_id)
        _mark_scheduling_change(bookings.teacher_id)
        if any(not teacher.active for teacher in bookings.teacher_id):
            raise ValidationError(_("An archived teacher cannot be booked for a future session."))
        if any(not student.active for student in bookings.child_id):
            raise ValidationError(_("An archived student cannot be booked for a future session."))

        weeks = defaultdict(set)
        for booking in bookings.filtered(lambda session: session.teacher_id.max_weekly_minutes):
            teacher = booking.teacher_id
            zone = pytz.timezone(teacher.timezone or "Africa/Cairo")
            end = booking.starts_at + timedelta(minutes=booking.duration_minutes)
            weeks[teacher].update((
                _local_week_bounds(booking.starts_at, zone),
                _local_week_bounds(end - timedelta(microseconds=1), zone),
            ))
        for teacher, intervals in weeks.items():
            for week_start, week_end in intervals:
                sessions = self.sudo().search([
                    ("teacher_id", "=", teacher.id), ("state", "not in", ("cancelled", "rescheduled")),
                    ("starts_at", "<", week_end), ("ends_at", ">", week_start),
                ])
                used_seconds = sum(
                    (min(session.ends_at, week_end) - max(session.starts_at, week_start)).total_seconds()
                    for session in sessions
                )
                if used_seconds > teacher.max_weekly_minutes * 60:
                    raise ValidationError(_(
                        "This booking exceeds the teacher's weekly limit (%(limit)s minutes).",
                        limit=teacher.max_weekly_minutes,
                    ))
