from datetime import datetime, time, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class WahyTeacher(models.Model):
    _inherit = "wahy.teacher"

    gender = fields.Selection([("male", "Male"), ("female", "Female")], tracking=True)
    timezone = fields.Selection(selection="_get_wahy_timezones", default="Africa/Cairo")
    subject_ids = fields.Many2many("wahy.subject", string="Subjects")
    availability_ids = fields.One2many("wahy.availability", "teacher_id")

    @api.model
    def _get_wahy_timezones(self):
        return self.env["res.partner"]._fields["tz"]._description_selection(self.env)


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
    teacher_id = fields.Many2one("wahy.teacher", required=True, ondelete="restrict", index=True, tracking=True)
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


    def write(self, vals):
        if "child_id" in vals:
            changed = self.filtered(lambda subscription: subscription.child_id.id != vals["child_id"])
            if changed.session_ids or self.env["wahy.progress"].search_count(
                [("subscription_id", "in", changed.ids)], limit=1
            ):
                raise ValidationError(_("The student cannot change after lessons or progress reports are recorded."))
        return super().write(vals)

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
            final_day = min(final_day, self.end_date)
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
    teacher_id = fields.Many2one("wahy.teacher", required=True, ondelete="restrict", index=True)
    starts_at = fields.Datetime(required=True, index=True, tracking=True)
    ends_at = fields.Datetime(compute="_compute_ends_at", store=True, precompute=True)
    duration_minutes = fields.Integer(required=True, default=30, tracking=True)
    state = fields.Selection(SESSION_STATES, required=True, default="scheduled", tracking=True)
    changed_by = fields.Selection([("family", "Family"), ("teacher", "Teacher"), ("academy", "Academy")])
    replacement_id = fields.Many2one("wahy.session", ondelete="restrict")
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

    def write(self, vals):
        if "kind" in vals and any(session.kind != vals["kind"] for session in self):
            raise ValidationError(_("The session type cannot change after booking."))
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
            if session.state == "rescheduled" and (
                not session.replacement_id or session.replacement_id == session
                or session.replacement_id.kind != session.kind
                or session.replacement_id.child_id != session.child_id
            ):
                raise ValidationError(_("Link a replacement session of the same type for the same student."))


class WahyProgress(models.Model):
    _name = "wahy.progress"
    _description = "Wahy Progress Report"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "month desc, id desc"

    name = fields.Char(required=True)
    subscription_id = fields.Many2one("wahy.subscription", required=True, ondelete="restrict", index=True)
    child_id = fields.Many2one(related="subscription_id.child_id", store=True, index=True)
    teacher_id = fields.Many2one(related="subscription_id.teacher_id", store=True, index=True)
    month = fields.Date(required=True, help="Use the first day of the reporting month.")
    rating = fields.Integer(required=True, default=3)
    memorized_from = fields.Char()
    memorized_to = fields.Char()
    surah_completed = fields.Boolean()
    teacher_notes = fields.Text()
    support_points = fields.Text()
    next_month_plan = fields.Text()
    state = fields.Selection([("draft", "Draft"), ("approved", "Approved")], required=True, default="draft", tracking=True)

    _valid_rating = models.Constraint("CHECK(rating BETWEEN 1 AND 5)", "A rating must be between one and five.")
    _month_start = models.Constraint("CHECK(EXTRACT(DAY FROM month) = 1)", "Use the first day of the reporting month.")
    _unique_month = models.Constraint("UNIQUE(subscription_id, month)", "A report already exists for this subscription and month.")
