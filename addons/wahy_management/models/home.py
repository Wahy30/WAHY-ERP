from datetime import datetime, time, timedelta

import pytz

from odoo import _, api, fields, models

from .subscription import lesson_stats

EDUCATION = "base.group_system,wahy_core.group_wahy_owner,wahy_core.group_wahy_management,wahy_core.group_wahy_coordination"
FINANCE = "base.group_system,wahy_core.group_wahy_owner,wahy_core.group_wahy_management,wahy_core.group_wahy_accountant"


def _act(name, model, domain, views=("list", "form"), context=None):
    return {"type": "ir.actions.act_window", "name": name, "res_model": model, "domain": domain,
            "views": [[False, view] for view in views], "context": context or {}}


class WahySession(models.Model):
    _inherit = "wahy.session"

    @api.model
    def wahy_home_snapshot(self):
        """Role-aware numbers for the Wahy home page. Every count uses the caller's own access."""
        env = self.env
        user = env.user
        zone = pytz.timezone(user.tz if user.tz in pytz.all_timezones_set else "Africa/Cairo")
        local_today = datetime.now(zone).date()
        day_start = zone.localize(datetime.combine(local_today, time.min)).astimezone(pytz.UTC).replace(tzinfo=None)
        day_end = day_start + timedelta(days=1)
        now = fields.Datetime.now()
        cards = []
        sessions = self.env["wahy.session"]
        can_sessions = sessions.has_access("read")
        education = user.has_groups(EDUCATION)
        is_teacher = user.has_group("wahy_core.group_wahy_teacher") and not education

        def card(key, label, value, icon, tone, action):
            cards.append({"key": key, "label": label, "value": value, "icon": icon, "tone": tone, "action": action})

        today_domain = [("starts_at", ">=", day_start), ("starts_at", "<", day_end)]
        if is_teacher:
            today_domain.append(("teacher_user_id", "=", user.id))
        if can_sessions:
            card("today", _("Lessons today"), sessions.search_count(today_domain), "calendar_today", "emerald",
                 _act(_("Today's Lessons"), "wahy.session", today_domain, ("list", "calendar", "form")))
            to_mark = [("starts_at", "<", now), ("state", "in", ("scheduled", "booked")),
                       ("starts_at", ">=", now - timedelta(days=30))]
            if is_teacher:
                to_mark.append(("teacher_user_id", "=", user.id))
            count = sessions.search_count(to_mark)
            card("to_mark", _("Attendance to record"), count, "checklist", "alert" if count else "emerald",
                 _act(_("Attendance to Record"), "wahy.session", to_mark))
        progress = self.env["wahy.progress"]
        if progress.has_access("read"):
            domain = [("state", "=", "draft"), ("current", "=", True)]
            if is_teacher:
                domain.append(("teacher_user_id", "=", user.id))
            label = _("Reports to finish") if is_teacher else _("Reports to approve")
            card("reports", label, progress.search_count(domain), "book", "gold",
                 _act(label, "wahy.progress", domain))
        if education:
            subscriptions = self.env["wahy.subscription"]
            active = [("state", "=", "active")]
            card("students", _("Active students"), subscriptions.search_count(active), "group", "emerald",
                 _act(_("Active Subscriptions"), "wahy.subscription", active, ("list", "kanban", "form")))
            stats = lesson_stats(env, [("subscription_id.state", "!=", "stopped")], "subscription_id")
            owed_ids = [sid for sid, row in stats.items() if row.get("credited", 0) - row.get("makeup", 0) > 0]
            owed = sum(row.get("credited", 0) - row.get("makeup", 0) for sid, row in stats.items() if sid in owed_ids)
            card("owed", _("Lessons owed to students"), owed, "swap_horiz", "gold",
                 _act(_("Students with a Lesson Balance"), "wahy.subscription", [("id", "in", owed_ids)]))
        if user.has_groups(FINANCE) and self.env["wahy.teacher.adjustment"].has_access("read"):
            domain = [("state", "=", "draft")]
            count = self.env["wahy.teacher.adjustment"].search_count(domain)
            card("adjustments", _("Deductions to review"), count, "balance", "alert" if count else "gold",
                 _act(_("Deductions and Additions"), "wahy.teacher.adjustment", domain))
        moves = self.env["account.move"]
        if user.has_group("account.group_account_invoice") and moves.has_access("read"):
            domain = [("move_type", "=", "out_invoice"), ("state", "=", "posted"),
                      ("payment_state", "in", ("not_paid", "partial"))]
            count = moves.search_count(domain)
            card("unpaid", _("Unpaid invoices"), count, "receipt_long", "alert" if count else "emerald",
                 _act(_("Unpaid Invoices"), "account.move", domain, context={"default_move_type": "out_invoice"}))
        if self.env["wahy.scheduled.action"].has_access("read"):
            domain = [("state", "in", ("pending", "failed"))]
            card("planned", _("Planned actions"), self.env["wahy.scheduled.action"].search_count(domain), "calendar_clock",
                 "emerald", _act(_("Scheduled Actions"), "wahy.scheduled.action", domain, ("list", "calendar", "form")))

        today = []
        if can_sessions:
            labels = dict(self._fields["state"]._description_selection(env))
            for session in sessions.search(today_domain + [("state", "!=", "rescheduled")], order="starts_at", limit=12):
                today.append({
                    "id": session.id,
                    "time": pytz.UTC.localize(session.starts_at).astimezone(zone).strftime("%H:%M"),
                    "student": session.child_id.display_name,
                    "teacher": session.teacher_id.display_name,
                    "state": session.state,
                    "state_label": labels.get(session.state, session.state),
                    "action": {"type": "ir.actions.act_window", "res_model": "wahy.session", "res_id": session.id,
                               "views": [[False, "form"]]},
                })
        return {
            "cards": cards,
            "today": today if can_sessions else False,
            "today_title": _("Today's schedule"),
            "today_action": _act(_("Today's Lessons"), "wahy.session", today_domain, ("list", "calendar", "form"))
            if can_sessions else False,
        }
