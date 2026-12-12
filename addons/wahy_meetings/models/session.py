import logging
import uuid
from datetime import datetime, timedelta, timezone

import requests

from urllib.parse import quote

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)
TIMEOUT = 30


def _utc(value):
    """Parse an ISO time from Zoom or Google into a naive UTC datetime."""
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


class WahySession(models.Model):
    _inherit = "wahy.session"

    meeting_provider = fields.Selection([("zoom", "Zoom"), ("meet", "Google Meet"), ("odoo", "Odoo Meeting")],
                                        string="Meeting Service")
    meeting_channel_id = fields.Many2one("discuss.channel", string="Odoo Meeting Room", copy=False, readonly=True,
                                         index="btree_not_null", ondelete="set null")
    meeting_ref = fields.Char(string="Meeting ID", copy=False, readonly=True)
    meeting_code = fields.Char(string="Meeting Code", copy=False, readonly=True)
    actual_start = fields.Datetime(string="Actual Start", copy=False)
    actual_end = fields.Datetime(string="Actual End", copy=False)
    actual_minutes = fields.Integer(string="Actual Duration (Minutes)", compute="_compute_actual_minutes", store=True)
    teacher_joined_at = fields.Datetime(string="Teacher Joined", copy=False)
    student_joined_at = fields.Datetime(string="Student Joined", copy=False)
    teacher_identification = fields.Char(
        string="How the Teacher Is Recognized", compute="_compute_teacher_identification",
        help="Who counts as the teacher when join and leave times are read from the meeting.")
    attendance_review = fields.Char(string="Attendance Needs Review", readonly=True, copy=False)
    zoom_room_id = fields.Many2one("wahy.zoom.room", string="Zoom Room", copy=False, readonly=True)
    teacher_join_url = fields.Char(string="Teacher's Link", compute="_compute_personal_links")
    student_join_url = fields.Char(string="Student's Link", compute="_compute_personal_links")
    meeting_event_ids = fields.One2many("wahy.meeting.event", "session_id", string="Join and Leave Times")
    meeting_event_count = fields.Integer(compute="_compute_meeting_event_count")
    attendance_source = fields.Selection(
        [("manual", "Entered by Hand"), ("zoom", "From Zoom"), ("meet", "From Google Meet"),
         ("odoo", "From the Odoo Meeting")],
        string="Attendance Source", default="manual", required=True, copy=False)

    @api.depends("actual_start", "actual_end")
    def _compute_actual_minutes(self):
        for session in self:
            if session.actual_start and session.actual_end and session.actual_end > session.actual_start:
                session.actual_minutes = round((session.actual_end - session.actual_start).total_seconds() / 60)
            else:
                session.actual_minutes = 0

    @api.depends("join_url", "meeting_provider", "teacher_id.name", "child_id.name")
    def _compute_personal_links(self):
        """Zoom shows the name from the link, so the system can tell the teacher from the student."""
        for session in self:
            url = session.join_url or ""
            if url and session.meeting_provider == "zoom":
                glue = "&" if "?" in url else "?"
                session.teacher_join_url = url + glue + "uname=" + quote(session.teacher_id.name or "")
                session.student_join_url = url + glue + "uname=" + quote(session.child_id.name or "")
            else:
                session.teacher_join_url = session.student_join_url = url or False

    @api.depends("meeting_provider", "teacher_id.user_id")
    def _compute_teacher_identification(self):
        for session in self:
            if session.meeting_provider == "odoo":
                login = session.teacher_id.sudo().user_id
                session.teacher_identification = (
                    _("Signed in to Odoo as %s. Anyone opening the student's link counts as the student.", login.name)
                    if login else _("This teacher has no Odoo login yet, so the system can't tell them apart."))
            elif session.meeting_provider == "zoom":
                session.teacher_identification = _(
                    "The Zoom meeting host, or the person whose Zoom email or name matches the teacher.")
            elif session.meeting_provider == "meet":
                session.teacher_identification = _("Google Meet attendance is entered by hand.")
            else:
                session.teacher_identification = False

    def action_open_meeting_room(self):
        self.ensure_one()
        if self.meeting_channel_id:
            return self.env["discuss.channel"]._wahy_open_in_discuss(self.meeting_channel_id)
        return False

    def action_open_meeting_room_links(self):
        self.ensure_one()
        return self.meeting_channel_id.action_wahy_open_room()

    def _compute_meeting_event_count(self):
        counts = {session.id: count for session, count in self.env["wahy.meeting.event"].sudo()._read_group(
            [("session_id", "in", self.ids)], ["session_id"], ["__count"])} if self.ids else {}
        for session in self:
            session.meeting_event_count = counts.get(session.id, 0)

    def action_open_meeting_events(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": _("Join and Leave Times"), "res_model": "wahy.meeting.event",
            "view_mode": "list,form", "domain": [("session_id", "=", self.id)],
            "context": {"default_session_id": self.id},
        }

    # Meeting links -------------------------------------------------------
    def action_create_meeting_link(self):
        for session in self:
            if session.meeting_ref:
                continue
            provider = session.meeting_provider or self.env.company.wahy_meeting_default or "zoom"
            if provider == "zoom":
                session._wahy_create_zoom_meeting()
            elif provider == "odoo":
                session._wahy_create_odoo_meeting()
            else:
                session._wahy_create_google_meeting()
            session.meeting_provider = provider
        return True

    def _wahy_meeting_title(self):
        return self.name or _("Lesson")

    def _wahy_free_zoom_room(self):
        """A room with no other lesson at the same time, or nothing when no rooms are set up."""
        rooms = self.env["wahy.zoom.room"].search([])
        if not rooms:
            return rooms
        busy = self.search([
            ("id", "!=", self.id), ("zoom_room_id", "in", rooms.ids),
            ("state", "not in", ("cancelled", "rescheduled")),
            ("starts_at", "<", self.ends_at), ("ends_at", ">", self.starts_at),
        ]).zoom_room_id
        free = rooms - busy
        if not free:
            raise UserError(_("Every Zoom room is busy at this time. Add a room or move the lesson."))
        return free[0]

    def _wahy_zoom_session_token(self):
        """The teacher's own Zoom account when connected, otherwise the academy account."""
        return self.teacher_id._wahy_zoom_token() or self.env.company._wahy_zoom_token()

    def _wahy_create_zoom_meeting(self):
        own = self.teacher_id._wahy_zoom_token()
        token = own or self.env.company._wahy_zoom_token()
        room = self.env["wahy.zoom.room"] if own else self._wahy_free_zoom_room()
        user = quote(room.zoom_user, safe="@.") if room else "me"
        response = requests.post(f"https://api.zoom.us/v2/users/{user}/meetings", timeout=TIMEOUT, json={
            "topic": self._wahy_meeting_title(),
            "type": 2,
            "start_time": self.starts_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "duration": self.duration_minutes,
            "timezone": "UTC",
            "settings": {"join_before_host": True, "jbh_time": 15, "waiting_room": False},
        }, headers={"Authorization": "Bearer " + token})
        data = response.json() if response.content else {}
        if response.status_code >= 300 or not data.get("join_url"):
            raise UserError(_("Zoom could not create the meeting: %s", data.get("message") or response.status_code))
        self.write({"join_url": data["join_url"], "meeting_ref": str(data["id"]), "zoom_room_id": room.id or False})

    def _wahy_create_odoo_meeting(self):
        """One Discuss room per subscription, so the family keeps the same link for every lesson.
        The teacher joins from Odoo, the student opens the link as a guest."""
        subscription = self.subscription_id.sudo()
        channel = subscription.meeting_channel_id
        if not channel:
            channel = self.env["discuss.channel"].sudo().create({
                "name": _("Lessons: %s", subscription.display_name or self._wahy_meeting_title()),
                "channel_type": "channel", "group_public_id": False,
                "description": _("Lesson meeting room"),
                "wahy_subscription_id": subscription.id or False,
                "default_display_mode": "video_full_screen",
            })
            if subscription:
                subscription.meeting_channel_id = channel
        if subscription and not channel.wahy_subscription_id:
            channel.wahy_subscription_id = subscription
        partner = self.teacher_id.sudo().user_id.partner_id
        if partner and partner not in channel.channel_member_ids.partner_id:
            channel._add_members(partners=partner)
        self._wahy_use_room(channel)
        # The family keeps one link: every upcoming lesson of the subscription uses the same room.
        if subscription:
            upcoming = self.search([
                ("subscription_id", "=", subscription.id), ("id", "!=", self.id), ("meeting_ref", "=", False),
                ("state", "in", ("scheduled", "booked")), ("starts_at", ">=", fields.Datetime.now()),
            ])
            for lesson in upcoming:
                lesson._wahy_use_room(channel)

    def _wahy_use_room(self, channel):
        self.ensure_one()
        self.write({"meeting_provider": "odoo", "meeting_channel_id": channel.id,
                    "meeting_ref": f"odoo-{channel.id}-{self.id}", "join_url": channel.wahy_student_link})

    @api.model_create_multi
    def create(self, vals_list):
        lessons = super().create(vals_list)
        for lesson in lessons:
            room = lesson.subscription_id.sudo().meeting_channel_id
            if room and not lesson.meeting_ref and lesson.kind == "lesson":
                lesson.sudo()._wahy_use_room(room)
        return lessons

    def _wahy_create_google_meeting(self):
        token = self.env.company._wahy_google_token()
        response = requests.post(
            "https://www.googleapis.com/calendar/v3/calendars/primary/events?conferenceDataVersion=1",
            timeout=TIMEOUT, headers={"Authorization": "Bearer " + token}, json={
                "summary": self._wahy_meeting_title(),
                "start": {"dateTime": self.starts_at.strftime("%Y-%m-%dT%H:%M:%SZ")},
                "end": {"dateTime": self.ends_at.strftime("%Y-%m-%dT%H:%M:%SZ")},
                "conferenceData": {"createRequest": {"requestId": uuid.uuid4().hex,
                                                     "conferenceSolutionKey": {"type": "hangoutsMeet"}}},
            })
        data = response.json() if response.content else {}
        if response.status_code >= 300 or not data.get("hangoutLink"):
            raise UserError(_("Google could not create the Meet link: %s",
                              (data.get("error") or {}).get("message") or response.status_code))
        self.write({"join_url": data["hangoutLink"], "meeting_ref": data.get("id"),
                    "meeting_code": (data.get("conferenceData") or {}).get("conferenceId")})

    # Attendance from the meeting ------------------------------------------
    @api.model
    def _cron_fetch_meeting_attendance(self):
        now = fields.Datetime.now()
        sessions = self.search([
            ("meeting_ref", "!=", False), ("attendance_source", "=", "manual"), ("actual_start", "=", False),
            ("meeting_provider", "=", "zoom"),
            ("ends_at", "<", now - timedelta(minutes=10)), ("ends_at", ">", now - timedelta(days=3)),
        ], limit=100)
        for session in sessions:
            try:
                with self.env.cr.savepoint():
                    session._wahy_fetch_attendance()
            except Exception:  # noqa: BLE001 - one lesson must not stop the others
                _logger.exception("Could not read meeting attendance for lesson %s", session.id)

    def action_fetch_meeting_attendance(self):
        for session in self:
            session._wahy_fetch_attendance()
        return True

    def _wahy_apply_events(self):
        """Use the join and leave notices Zoom sent during the lesson."""
        self.ensure_one()
        rows = self.meeting_event_ids._wahy_rows()
        if not rows:
            return False
        self._wahy_apply_attendance(rows, self.meeting_provider or "zoom")
        return True

    def _wahy_fetch_attendance(self):
        self.ensure_one()
        if self.meeting_event_ids.filtered(lambda e: e.event_type == "joined"):
            return self._wahy_apply_events()
        if self.meeting_provider == "odoo":
            # Odoo rooms fill themselves when the call ends; this also covers a call that was left open.
            return self._wahy_apply_events()
        if self.meeting_provider == "meet":
            # Google Meet lessons are recorded by hand for now.
            return False
        if self.meeting_provider == "zoom":
            rows = self._wahy_zoom_participants()
        elif self.meeting_provider == "meet":
            rows = self._wahy_meet_participants()
        else:
            return False
        if not rows:
            return False
        self._wahy_apply_attendance(rows, self.meeting_provider)
        return True

    def _wahy_zoom_participants(self):
        token = self._wahy_zoom_session_token()
        response = requests.get(f"https://api.zoom.us/v2/past_meetings/{self.meeting_ref}/participants",
                                params={"page_size": 300}, timeout=TIMEOUT,
                                headers={"Authorization": "Bearer " + token})
        if response.status_code == 404:
            return []
        if response.status_code >= 300:
            raise UserError(_("Zoom did not return the attendance: %s", response.text[:200]))
        return [{"name": p.get("name") or "", "email": (p.get("user_email") or "").lower(),
                 "join": _utc(p.get("join_time")), "leave": _utc(p.get("leave_time"))}
                for p in response.json().get("participants", [])]

    def _wahy_meet_participants(self):
        if not self.meeting_code:
            return []
        token = self.env.company._wahy_google_token()
        headers = {"Authorization": "Bearer " + token}
        base = "https://meet.googleapis.com/v2/"
        records = requests.get(base + "conferenceRecords", timeout=TIMEOUT, headers=headers,
                               params={"filter": f'space.meeting_code = "{self.meeting_code}"'}).json()
        rows = []
        for record in records.get("conferenceRecords", []):
            people = requests.get(base + record["name"] + "/participants", timeout=TIMEOUT,
                                  headers=headers).json().get("participants", [])
            for person in people:
                user = person.get("signedinUser") or person.get("anonymousUser") or {}
                parts = requests.get(base + person["name"] + "/participantSessions", timeout=TIMEOUT,
                                     headers=headers).json().get("participantSessions", [])
                for part in parts:
                    rows.append({"name": user.get("displayName") or "", "email": "",
                                 "join": _utc(part.get("startTime")), "leave": _utc(part.get("endTime"))})
        return rows

    def _wahy_apply_attendance(self, rows, source):
        rows = [row for row in rows if row["join"]]
        if not rows:
            return
        teacher = self.teacher_id
        email = (teacher.email or "").strip().lower()
        name = (teacher.name or "").strip().lower()
        if any(row.get("role") for row in rows):
            mine = [row for row in rows if row.get("role") == "teacher"]
        else:
            mine = [row for row in rows if (email and row["email"] == email) or row["name"].strip().lower() == name]
            hosts = [row for row in rows if row.get("host")]
            if not mine and len(hosts) == 1 and len(rows) > 1:
                mine = hosts
        vals = {
            "actual_start": min(row["join"] for row in rows),
            "actual_end": max((row["leave"] or row["join"]) for row in rows),
            "attendance_source": source,
        }
        others = [row for row in rows if row not in mine and row.get("role") != "other"]
        if others:
            vals["student_joined_at"] = min(row["join"] for row in others)
        lesson = self.kind == "lesson"
        open_state = self.state in ("scheduled", "booked")
        review = False
        if mine:
            joined = min(row["join"] for row in mine)
            vals["teacher_joined_at"] = joined
            late = int((joined - self.starts_at).total_seconds() // 60)
            vals["teacher_late_minutes"] = min(max(late, 0), 600)
            if open_state:
                if others:
                    vals["state"] = "held" if lesson else "attended"
                else:
                    vals["state"] = "student_absent" if lesson else "no_show"
        elif others:
            review = _("The teacher was not found among the meeting participants. Check the names and record attendance by hand.")
        if not review and vals.get("teacher_late_minutes"):
            from odoo.addons.wahy_management.models.common import get_param
            rate = get_param(self.env, "wahy_management.late_rate_per_minute")
            grace = get_param(self.env, "wahy_management.late_grace_minutes")
            if vals["teacher_late_minutes"] > grace and not rate:
                review = _("The teacher was %s minutes late, but no deduction was made because the rate per "
                           "minute in Academy Rules is 0.", vals["teacher_late_minutes"])
        vals["attendance_review"] = review
        self.write(vals)


class WahySubscription(models.Model):
    _inherit = "wahy.subscription"

    meeting_channel_id = fields.Many2one("discuss.channel", string="Odoo Meeting Room", copy=False, readonly=True,
                                         ondelete="set null")
