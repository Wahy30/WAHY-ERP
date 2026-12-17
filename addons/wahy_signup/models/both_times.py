"""Staff screens show every family time twice: in the staff member's own zone and in the family's.

Odoo already shows a date and time in the user's own zone; what this adds is the family's side, with the city of
its zone, next to it. Weekly times (lesson slots, preferred times) are kept in the family's zone, so for them this
adds the staff member's side: the same weekday and hour, the next time it happens, in the user's own zone.
"""
from datetime import datetime, timedelta

import pytz

from odoo import api, fields, models


from .booking import family_when, zone_place

AR_DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]


def _zone(name):
    try:
        return pytz.timezone(name or "Africa/Cairo")
    except pytz.UnknownTimeZoneError:
        return pytz.timezone("Africa/Cairo")


def weekly_for_staff(weekday, hour, family_zone, staff_zone):
    """'الثلاثاء 3:00 م بتوقيت القاهرة' for a weekly time kept in the family's zone, taken on its next date so
    the summer-time difference of that date is the one used."""
    if weekday in (False, None) or hour is None or not family_zone:
        return False
    fam = _zone(family_zone)
    now = datetime.now(fam)
    days = (int(weekday) - now.weekday()) % 7
    day = (now + timedelta(days=days)).date()
    minutes = round(hour * 60)
    local = fam.localize(datetime(day.year, day.month, day.day) + timedelta(minutes=minutes))
    staff = local.astimezone(_zone(staff_zone))
    h = staff.hour % 12 or 12
    return f"{AR_DAYS[staff.weekday()]} {h}:{staff.minute:02d} {'ص' if staff.hour < 12 else 'م'} " \
           f"بتوقيت {zone_place(staff_zone or 'Africa/Cairo')}"


class Session(models.Model):
    _inherit = "wahy.session"

    family_when = fields.Char(string="الميعاد بتوقيت الأسرة", compute="_compute_family_when")

    def _wahy_family_zone(self):
        self.ensure_one()
        return self.subscription_id.timezone or self.child_id.family_id.timezone or False

    @api.depends("starts_at", "subscription_id.timezone", "child_id.family_id.timezone")
    def _compute_family_when(self):
        for session in self:
            zone = session._wahy_family_zone()
            session.family_when = family_when(session.starts_at, zone, english=False) \
                if session.starts_at and zone else False

    @api.depends("starts_at", "subscription_id.timezone", "teacher_id.timezone", "child_id.family_id.timezone")
    def _compute_start_preview(self):
        # A trial has no subscription: its family time comes from the family's own zone.
        super()._compute_start_preview()
        from odoo.tools.misc import format_datetime
        for session in self.filtered(lambda s: s.starts_at and not s.family_start_preview):
            zone = session._wahy_family_zone()
            if zone:
                session.family_start_preview = \
                    f"{format_datetime(self.env, session.starts_at, tz=zone, dt_format='EEEE, d MMM y, HH:mm')} · {zone}"


class SubscriptionSlot(models.Model):
    _inherit = "wahy.subscription.slot"

    staff_time = fields.Char(string="بتوقيتك", compute="_compute_staff_time")

    @api.depends("weekday", "start_hour", "subscription_id.timezone")
    @api.depends_context("uid")
    def _compute_staff_time(self):
        staff = self.env.user.tz or "Africa/Cairo"
        for slot in self:
            slot.staff_time = weekly_for_staff(slot.weekday, slot.start_hour, slot.subscription_id.timezone, staff)


class PreferredTime(models.Model):
    _inherit = "wahy.preferred.time"

    staff_time = fields.Char(string="البداية بتوقيتك", compute="_compute_staff_time")

    @api.depends("weekday", "start_hour", "timezone")
    @api.depends_context("uid")
    def _compute_staff_time(self):
        staff = self.env.user.tz or "Africa/Cairo"
        for row in self:
            row.staff_time = weekly_for_staff(row.weekday, row.start_hour, row.timezone, staff)


class InboxBooking(models.TransientModel):
    _inherit = "wahy.inbox.booking"

    family_when = fields.Char(string="بداية التجربة بتوقيت الأسرة", compute="_compute_family_when")

    @api.depends("starts_at", "family_id.timezone")
    def _compute_family_when(self):
        for row in self:
            zone = row.family_id.timezone
            row.family_when = family_when(row.starts_at, zone, english=False) if row.starts_at and zone else False


class Conversation(models.Model):
    _inherit = "wahy.conversation"

    def _wahy_panel(self):
        """The family panel in the inbox: the next lesson and the weekly times in both zones."""
        panel = super()._wahy_panel()
        staff = self.env.user.tz or "Africa/Cairo"
        Subscription = self.env["wahy.subscription"].sudo()
        for row in panel.get("students") or []:
            sub = Subscription.browse(row.get("id")).exists()
            zone = sub.timezone
            if not sub or not zone:
                continue
            if row.get("next"):
                lesson = self.env["wahy.session"].sudo().search([
                    ("subscription_id", "=", sub.id), ("kind", "=", "lesson"), ("state", "=", "scheduled"),
                    ("starts_at", ">", fields.Datetime.now())], order="starts_at", limit=1)
                if lesson:
                    row["next"] = f"{lesson.family_when} · {family_when(lesson.starts_at, staff, english=False)}"
            if row.get("schedule") and zone != staff:
                mine = " · ".join(
                    weekly_for_staff(slot.weekday, slot.start_hour, zone, staff).rsplit(" بتوقيت ", 1)[0]
                    for slot in sub.slot_ids.sorted(lambda s: (s.weekday, s.start_hour)))
                row["schedule"] = f"{row['schedule']} بتوقيت {zone_place(zone)} · {mine} بتوقيت {zone_place(staff)}"
                row["timezone"] = False
        return panel
