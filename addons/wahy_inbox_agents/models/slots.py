"""Free trial times: one rule for the chat, the sign-up form and anything else that offers a trial.

A time is free when the teacher is active, has availability that day, has no lesson, trial or held request at that
time, still has room under the weekly limit (max_weekly_minutes, 0 = no limit), and, when asked, teaches the subject
and matches the teacher gender the family asked for. Times are stored and compared in UTC and laid out in each
teacher's own time zone, so daylight-saving changes in Cairo and America are taken per date.
"""
from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models


def _zone(name):
    try:
        return pytz.timezone(name or "Africa/Cairo")
    except pytz.UnknownTimeZoneError:
        return pytz.timezone("Africa/Cairo")


def _week_bounds(utc, zone):
    """Start and end (UTC, naive) of the teacher's local week (Monday to Monday) that holds this instant."""
    local = pytz.UTC.localize(utc).astimezone(zone)
    monday = local.date() - timedelta(days=local.weekday())
    start = zone.localize(datetime.combine(monday, time.min))
    end = zone.localize(datetime.combine(monday + timedelta(days=7), time.min))
    return (start.astimezone(pytz.UTC).replace(tzinfo=None), end.astimezone(pytz.UTC).replace(tzinfo=None))


class TrialFinder(models.AbstractModel):
    _name = "wahy.trial.finder"
    _description = "Wahy: free trial times"

    @api.model
    def _wahy_teachers(self, subject=None, gender=None):
        domain = [("active", "=", True), ("availability_ids", "!=", False)]
        if subject:
            domain.append(("subject_ids", "in", [subject.id if hasattr(subject, "id") else int(subject)]))
        if gender in ("male", "female"):
            domain.append(("gender", "=", gender))
        return self.env["wahy.teacher"].sudo().search(domain)

    @api.model
    def _wahy_busy(self, teacher, start, end):
        """Spans (UTC) the teacher can't take a trial in. Other modules add their own (held requests)."""
        sessions = self.env["wahy.session"].sudo().search([
            ("teacher_id", "=", teacher.id), ("state", "not in", ["cancelled", "rescheduled"]),
            ("ends_at", ">", start), ("starts_at", "<", end)])
        return [(s.starts_at, s.ends_at) for s in sessions]

    @api.model
    def _wahy_week_used(self, teacher, week_start, week_end, spans):
        """Minutes already taken in this local week, from the same spans used for clashes."""
        seconds = sum((min(b, week_end) - max(a, week_start)).total_seconds()
                      for a, b in spans if a < week_end and b > week_start)
        return seconds / 60

    @api.model
    def wahy_find(self, label, limit=6, days=7, minutes=30, subject=None, gender=None, per_teacher=2,
                  min_notice_hours=3, every=False):
        """[{teacherId, teacher, startsAt, label}] sorted by time. label(utc) formats each time for the family.

        By default each teacher offers one time a day, up to per_teacher. every=True returns every free time
        (each half hour) with no cut, for callers that sort the times themselves; limit=0 means no limit."""
        now = fields.Datetime.now()
        found = []
        for teacher in self._wahy_teachers(subject, gender):
            zone = _zone(teacher.timezone)
            window_start = now - timedelta(days=7)
            window_end = now + timedelta(days=days + 8)
            spans = self._wahy_busy(teacher, window_start, window_end)
            limit_minutes = teacher.max_weekly_minutes or 0
            today = pytz.UTC.localize(now).astimezone(zone).date()
            count = 0
            for offset in range(days):
                day = today + timedelta(days=offset)
                for slot in teacher.availability_ids.filtered(lambda a: int(a.weekday) == day.weekday()):
                    start = slot.start_hour * 60
                    while start + minutes <= slot.end_hour * 60 and (every or count < per_teacher):
                        local = datetime.combine(day, time.min) + timedelta(minutes=start)
                        start += minutes
                        try:
                            utc = zone.localize(local, is_dst=None).astimezone(pytz.UTC).replace(tzinfo=None)
                        except (pytz.AmbiguousTimeError, pytz.NonExistentTimeError):
                            continue
                        end = utc + timedelta(minutes=minutes)
                        if utc < now + timedelta(hours=min_notice_hours) or any(a < end and b > utc for a, b in spans):
                            continue
                        if limit_minutes:
                            week_start, week_end = _week_bounds(utc, zone)
                            if self._wahy_week_used(teacher, week_start, week_end, spans) + minutes > limit_minutes:
                                continue
                        found.append({"teacherId": teacher.id, "teacher": teacher.name,
                                      "startsAt": fields.Datetime.to_string(utc), "label": label(utc)})
                        count += 1
                        if every:
                            continue
                        spans.append((utc, end))
                        break
        found.sort(key=lambda s: s["startsAt"])
        return found[:limit] if limit else found

    @api.model
    def wahy_is_free(self, teacher, starts_at, minutes=30, subject=None, gender=None, min_notice_hours=3):
        """The same rule for one chosen time, read again right before a request or a booking is made."""
        teacher = teacher.sudo()
        if not teacher.active or teacher not in self._wahy_teachers(subject, gender):
            return False
        now = fields.Datetime.now()
        if starts_at < now + timedelta(hours=min_notice_hours):
            return False
        end = starts_at + timedelta(minutes=minutes)
        zone = _zone(teacher.timezone)
        local_start = pytz.UTC.localize(starts_at).astimezone(zone)
        local_end = pytz.UTC.localize(end).astimezone(zone)
        first = local_start.hour * 60 + local_start.minute
        if local_start.utcoffset() != local_end.utcoffset() or not any(
                int(a.weekday) == local_start.weekday() and a.start_hour * 60 <= first
                and first + minutes <= a.end_hour * 60 for a in teacher.availability_ids):
            return False
        week_start, week_end = _week_bounds(starts_at, zone)
        spans = self._wahy_busy(teacher, min(week_start, starts_at), max(week_end, end))
        if any(a < end and b > starts_at for a, b in spans):
            return False
        limit_minutes = teacher.max_weekly_minutes or 0
        return not (limit_minutes and self._wahy_week_used(teacher, week_start, week_end, spans) + minutes
                    > limit_minutes)
