from datetime import timedelta

from odoo import api, fields, models

from .session import _utc


class WahyMeetingEvent(models.Model):
    _name = "wahy.meeting.event"
    _description = "Lesson Meeting Notice"
    _order = "at, id"

    session_id = fields.Many2one("wahy.session", string="Lesson", index=True, ondelete="cascade")
    provider = fields.Selection([("zoom", "Zoom"), ("meet", "Google Meet")], required=True, default="zoom")
    meeting_ref = fields.Char(string="Meeting ID", index=True, required=True)
    event_type = fields.Selection([("joined", "Joined"), ("left", "Left"), ("ended", "Meeting Ended")],
                                  required=True)
    participant_key = fields.Char(string="Participant")
    name = fields.Char(string="Name")
    email = fields.Char(string="Email")
    is_host = fields.Boolean(string="Host")
    at = fields.Datetime(string="Time", required=True)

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
            "at": at,
        })
        if kind == "ended" and session:
            session._wahy_apply_events()

    def _wahy_rows(self):
        """Pair each join with the next leave of the same participant."""
        rows, open_rows = [], {}
        for event in self.sorted(lambda e: (e.at, e.id)):
            key = event.participant_key or event.email or event.name
            if event.event_type == "joined":
                row = {"name": event.name or "", "email": event.email or "", "join": event.at, "leave": None,
                       "host": event.is_host}
                rows.append(row)
                open_rows[key] = row
            elif event.event_type == "left" and key in open_rows:
                open_rows.pop(key)["leave"] = event.at
        return rows
