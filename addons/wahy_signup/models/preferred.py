"""Times a family prefers for lessons, kept per student in the parent's own time zone.

The form takes them per student (days, one or more time ranges a day, or "flexible"), the trial finder uses them to
put matching times first, and they stay on the student's file for planning regular lessons after they subscribe.
Times are stored as local hours with the zone they were given in, so daylight-saving changes are applied per date.
"""
from datetime import timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

WEEKDAYS = [("0", "Monday"), ("1", "Tuesday"), ("2", "Wednesday"), ("3", "Thursday"), ("4", "Friday"),
            ("5", "Saturday"), ("6", "Sunday")]
MAX_RANGES = 21


def parse_hour(text):
    """'17:30' -> 17.5. Half-hour steps from 00:00 to 24:00, or None."""
    try:
        hours, minutes = str(text).strip().split(":")
        value = int(hours) + int(minutes) / 60
    except (TypeError, ValueError):
        return None
    if int(minutes) not in (0, 30) or not 0 <= value <= 24:
        return None
    return value


def clean_prefs(items):
    """The form's [{day, from, to}] as [(weekday, start, end)], sorted and merged. Raises ValueError when wrong."""
    if not isinstance(items, list) or len(items) > MAX_RANGES:
        raise ValueError
    ranges = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError
        day = str(item.get("day"))
        start, end = parse_hour(item.get("from")), parse_hour(item.get("to"))
        if day not in dict(WEEKDAYS) or start is None or end is None or end <= start:
            raise ValueError
        ranges.setdefault(day, []).append((start, end))
    result = []
    for day in sorted(ranges):
        merged = []
        for start, end in sorted(ranges[day]):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        result += [(day, start, end) for start, end in merged]
    return result


def fits(utc, minutes, prefs, zone_name):
    """True when a lesson starting at utc (naive UTC) lies inside one of the preferred ranges, read in the parent's
    zone on that date (so the right daylight-saving offset is used)."""
    try:
        zone = pytz.timezone(zone_name)
    except pytz.UnknownTimeZoneError:
        return False
    start = pytz.UTC.localize(utc).astimezone(zone)
    end = pytz.UTC.localize(utc + timedelta(minutes=minutes)).astimezone(zone)
    if end.date() != start.date() and not (end.hour == 0 and end.minute == 0):
        return False
    first = start.hour + start.minute / 60
    last = 24.0 if end.date() != start.date() else end.hour + end.minute / 60
    day = str(start.weekday())
    return any(d == day and s <= first and last <= e for d, s, e in prefs)


def describe(prefs, flexible):
    if flexible:
        return "Flexible: any time"
    names = dict(WEEKDAYS)

    def hhmm(value):
        hours = int(value)
        return f"{hours % 24:02d}:{int(round((value - hours) * 60)):02d}" if value < 24 else "24:00"
    return "; ".join(f"{names[d]} {hhmm(s)}-{hhmm(e)}" for d, s, e in prefs)


class PreferredTime(models.Model):
    _name = "wahy.preferred.time"
    _description = "Wahy: time a family prefers for lessons"
    _order = "weekday, start_hour"

    child_id = fields.Many2one("wahy.child", string="الطالب", ondelete="cascade", index=True)
    signup_student_id = fields.Many2one("wahy.signup.student", string="من الاستمارة", ondelete="cascade",
                                        index=True)
    weekday = fields.Selection(WEEKDAYS, string="اليوم", required=True)
    start_hour = fields.Float(string="من", required=True)
    end_hour = fields.Float(string="لحد", required=True)
    timezone = fields.Char(string="المنطقة الزمنية", required=True,
                           help="الأوقات مكتوبة بتوقيت ولي الأمر في المنطقة دي، والتوقيت الصيفي بيتحسب حسب التاريخ.")

    _range_ok = models.Constraint("CHECK(start_hour >= 0 AND end_hour <= 24 AND end_hour > start_hour)",
                                  "الوقت لازم يبدأ قبل ما يخلص، وجوه اليوم.")

    @api.constrains("timezone")
    def _check_zone(self):
        for row in self:
            if row.timezone not in pytz.all_timezones_set:
                raise ValidationError(_("منطقة زمنية مش معروفة: %s") % row.timezone)


class Child(models.Model):
    _inherit = "wahy.child"

    preferred_time_ids = fields.One2many("wahy.preferred.time", "child_id", string="الأوقات المناسبة")
    preferred_flexible = fields.Boolean(string="أي وقت مناسب")

    def _wahy_set_preferences(self, prefs, zone, flexible):
        """Replace this student's preferred times with the newest ones the family gave."""
        for child in self.sudo():
            child.preferred_time_ids.unlink()
            child.write({"preferred_flexible": bool(flexible), "preferred_time_ids": [
                (0, 0, {"weekday": d, "start_hour": s, "end_hour": e, "timezone": zone}) for d, s, e in prefs]})


class TrialFinder(models.AbstractModel):
    _inherit = "wahy.trial.finder"

    @api.model
    def wahy_match(self, label, prefs, zone, flexible=False, days=None, minutes=None, subject=None, gender=None,
                   recommended=None, other=None, per_day=None):
        """Times that fit the family's preferred times first, then other free times. All free times are read
        before anything is cut, so a fitting time is never dropped because of the search order. Numbers not
        given come from Wahy settings."""
        from .trial_settings import (PARAM_TRIAL_DAYS, PARAM_TRIAL_MINUTES, PARAM_TRIAL_OTHER, PARAM_TRIAL_PER_DAY,
                                     PARAM_TRIAL_RECOMMENDED, trial_setting)
        days = days or trial_setting(self.env, PARAM_TRIAL_DAYS)
        minutes = minutes or trial_setting(self.env, PARAM_TRIAL_MINUTES)
        recommended = recommended or trial_setting(self.env, PARAM_TRIAL_RECOMMENDED)
        other = trial_setting(self.env, PARAM_TRIAL_OTHER) if other is None else other
        per_day = per_day or trial_setting(self.env, PARAM_TRIAL_PER_DAY)
        every = self.wahy_find(label, limit=0, days=days, minutes=minutes, subject=subject, gender=gender,
                               every=True)
        fitting, rest = [], []
        for slot in every:
            utc = fields.Datetime.to_datetime(slot["startsAt"])
            (fitting if flexible or (prefs and fits(utc, minutes, prefs, zone)) else rest).append(slot)

        def spread(slots, limit):
            chosen, per, seen = [], {}, set()
            for slot in slots:
                local = pytz.UTC.localize(fields.Datetime.to_datetime(slot["startsAt"])).astimezone(
                    pytz.timezone(zone)).date()
                if slot["startsAt"] in seen or per.get(local, 0) >= per_day:
                    continue
                seen.add(slot["startsAt"])
                per[local] = per.get(local, 0) + 1
                chosen.append(slot)
                if len(chosen) >= limit:
                    break
            return chosen
        best = spread(fitting, recommended)
        return {"recommended": best, "other": spread(rest, other if best else other + 2), "matched": bool(best)}
