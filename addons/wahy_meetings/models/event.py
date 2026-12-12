from datetime import timedelta

from odoo import api, fields, models

from .session import _utc


class WahyMeetingEvent(models.Model):
    _name = "wahy.meeting.event"
    _description = "Lesson Meeting Notice"
    _order = "at, id"

    session_id = fields.Many2one("wahy.session", string="Lesson", index=True, ondelete="cascade")
    provider = fields.Selection([("zoom", "Zoom"), ("meet", "Google Meet"), ("odoo", "Odoo Meeting")],
                                required=True, default="zoom")
    meeting_ref = fields.Char(string="Meeting ID", index=True, required=True)
    event_type = fields.Selection([("joined", "Joined"), ("left", "Left"), ("ended", "Meeting Ended")],
                                  required=True)
    participant_key = fields.Char(string="Participant")
    name = fields.Char(string="Name")
    email = fields.Char(string="Email")
    is_host = fields.Boolean(string="Host")
    role = fields.Selection([("teacher", "Teacher"), ("student", "Student / Family"), ("other", "Other")],
                            string="Who", default="other", index=True,
                            help="Odoo meeting: the teacher is the person signed in with the teacher's Odoo login; "
                                 "anyone joining by the link counts as the student or family. Zoom: the teacher is "
                                 "the meeting host, or the person whose Zoom email or name matches the teacher.")
    at = fields.Datetime(string="Time", required=True)
    outside_lesson = fields.Boolean(string="Outside Lesson Time", compute="_compute_links", store=True,
                                    help="Joined the room when none of its lessons was due, so no lesson was updated.")
    channel_id = fields.Many2one("discuss.channel", string="Odoo Meeting Room", index="btree_not_null",
                                 ondelete="cascade")
    subscription_id = fields.Many2one("wahy.subscription", string="Subscription", index="btree_not_null",
                                      compute="_compute_links", store=True)
    teacher_id = fields.Many2one("wahy.teacher", string="Teacher", index="btree_not_null",
                                 compute="_compute_links", store=True)
    child_id = fields.Many2one("wahy.child", string="Student", index="btree_not_null",
                               compute="_compute_links", store=True)

    @api.depends("session_id", "channel_id")
    def _compute_links(self):
        for event in self:
            subscription = event.session_id.subscription_id or event.channel_id.wahy_subscription_id
            event.subscription_id = subscription
            event.teacher_id = event.session_id.teacher_id or subscription.teacher_id
            event.child_id = event.session_id.child_id or subscription.child_id
            event.outside_lesson = not event.session_id

    @api.model
    def _wahy_record_zoom(self, body):
        obj = (body.get("payload") or {}).get("object") or {}
        ref = str(obj.get("id") or "")
        if not ref:
            return
        kind = {"meeting.participant_joined": "joined", "meeting.participant_left": "left",
                "meeting.ended": "ended"}[body["event"]]
        person = obj.get("participant") or {}
        at = _utc(person.get("join_time") if kind == "joined" else person.get("leave_time")
                  if kind == "left" else obj.get("end_time")) or fields.Datetime.now()
        # Find the lesson this meeting belongs to: a recurring meeting ID can serve several lessons, so take
        # the one whose time is nearest to the notice.
        sessions = self.env["wahy.session"].search([
            ("meeting_provider", "=", "zoom"), ("meeting_ref", "=", ref),
            ("starts_at", "<=", at + timedelta(hours=2)), ("starts_at", ">=", at - timedelta(hours=6)),
        ])
        session = min(sessions, key=lambda s: abs((s.starts_at - at).total_seconds()), default=sessions)
        host_id = obj.get("host_id")
        self.create({
            "session_id": session.id or False, "provider": "zoom", "meeting_ref": ref, "event_type": kind,
            "participant_key": person.get("participant_uuid") or person.get("user_id") or person.get("id"),
            "name": person.get("user_name") or "", "email": (person.get("email") or "").strip().lower(),
            "is_host": bool(host_id and person.get("id") and person.get("id") == host_id),
            "role": self._wahy_zoom_role(session, person, host_id),
            "at": at,
        })
        if kind == "ended" and session:
            session._wahy_apply_events()

    @api.model
    def _wahy_zoom_role(self, session, person, host_id):
        if not person:
            return "other"
        teacher = session.teacher_id
        email = (person.get("email") or "").strip().lower()
        name = (person.get("user_name") or "").strip().lower()
        if (host_id and person.get("id") == host_id) or (teacher.email and email == teacher.email.strip().lower()) \
                or (teacher.name and name == teacher.name.strip().lower()):
            return "teacher"
        return "student"

    def _wahy_rows(self):
        """Pair each join with the next leave of the same participant."""
        rows, open_rows = [], {}
        for event in self.sorted(lambda e: (e.at, e.id)):
            key = event.participant_key or event.email or event.name
            if event.event_type == "joined":
                row = {"name": event.name or "", "email": event.email or "", "join": event.at, "leave": None,
                       "host": event.is_host, "role": event.role}
                rows.append(row)
                open_rows[key] = row
            elif event.event_type == "left" and key in open_rows:
                open_rows.pop(key)["leave"] = event.at
        return rows


class DiscussRtcSession(models.Model):
    """Record when each person joins and leaves an Odoo lesson meeting."""
    _inherit = "discuss.channel.rtc.session"

    def _wahy_lessons(self):
        """The lesson happening now in each room: the one starting nearest to now."""
        channels = self.channel_id
        if not channels:
            return {}
        now = fields.Datetime.now()
        lessons = self.env["wahy.session"].sudo().search([
            ("meeting_channel_id", "in", channels.ids), ("meeting_provider", "=", "odoo"),
            ("starts_at", "<=", now + timedelta(hours=1)), ("starts_at", ">=", now - timedelta(hours=4)),
            ("state", "not in", ("cancelled", "rescheduled")),
        ])
        found = {}
        for lesson in lessons:
            best = found.get(lesson.meeting_channel_id.id)
            if not best or abs(lesson.starts_at - now) < abs(best.starts_at - now):
                found[lesson.meeting_channel_id.id] = lesson
        return found

    def _wahy_log(self, kind, when):
        rooms = self.channel_id.sudo().filtered("wahy_subscription_id")
        if not rooms:
            return
        lessons = self._wahy_lessons()
        Event = self.env["wahy.meeting.event"].sudo()
        for rtc in self.sudo():
            room = rtc.channel_id
            if room not in rooms:
                continue
            lesson = lessons.get(room.id, self.env["wahy.session"])
            member = rtc.channel_member_id
            partner, guest = member.partner_id, member.guest_id
            teacher = lesson.teacher_id or room.wahy_teacher_id
            teacher_partner = teacher.sudo().user_id.partner_id
            is_teacher = bool(teacher_partner and partner == teacher_partner)
            Event.create({
                "session_id": lesson.id or False, "channel_id": room.id, "provider": "odoo",
                "meeting_ref": lesson.meeting_ref or f"odoo-{room.id}", "event_type": kind,
                "participant_key": f"member-{member.id}",
                "name": partner.name or guest.name or "", "email": (partner.email or "").strip().lower(),
                "is_host": is_teacher,
                "role": "teacher" if is_teacher else ("student" if guest or partner in (
                    room.wahy_family_id.partner_id | room.wahy_child_id.student_partner_id) else "other"),
                "at": when,
            })

    @api.model_create_multi
    def create(self, vals_list):
        sessions = super().create(vals_list)
        sessions._wahy_log("joined", fields.Datetime.now())
        return sessions

    def unlink(self):
        lessons = self._wahy_lessons()
        ending = [lesson for channel_id, lesson in lessons.items()
                  if not (self.env["discuss.channel"].browse(channel_id).rtc_session_ids - self)]
        self._wahy_log("left", fields.Datetime.now())
        result = super().unlink()
        for lesson in ending:
            lesson._wahy_apply_events()
        return result
