import os
from datetime import datetime, time, timedelta

import pytz
from markupsafe import Markup

from odoo import _, api, fields, models, tools
from odoo.tools import format_datetime


class WahyFollowup(models.Model):
    _inherit = "wahy.followup"

    trial_id = fields.Many2one("wahy.session", ondelete="restrict", copy=False, index=True, readonly=True,
                               groups="base.group_system")
    reminder_for_start = fields.Datetime(copy=False, readonly=True, groups="base.group_system")
    reminder_lead = fields.Integer(copy=False, readonly=True, groups="base.group_system")
    due_at = fields.Datetime(string="Reminder Time", copy=False, readonly=True)

    _unique_trial_reminder = models.Constraint(
        "UNIQUE(trial_id, reminder_for_start, reminder_lead)",
        "A reminder for this trial time and offset already exists.",
    )


class WahySession(models.Model):
    _inherit = "wahy.session"

    @api.model
    def _cron_trial_reminders(self):
        """Create internal tasks for upcoming booked trials with an assigned family owner."""
        now = fields.Datetime.now()
        task_model = self.env["wahy.followup"].sudo()
        upcoming = self.sudo().search([
            ("kind", "=", "trial"), ("state", "=", "booked"),
            ("starts_at", ">", now), ("starts_at", "<=", now + timedelta(hours=24)),
            ("family_id.active", "=", True), ("family_id.contact_opt_out", "=", False),
            ("family_id.owner_id.active", "=", True), ("family_id.owner_id.share", "=", False),
        ])
        pending = task_model.search([("state", "=", "open"), ("trial_id", "!=", False)])
        stale = pending.filtered(lambda task: (
            task.trial_id.state != "booked" or task.trial_id.starts_at != task.reminder_for_start
            or task.trial_id.starts_at <= now
            or not task.family_id.active or task.family_id.contact_opt_out
        ))
        stale.write({"state": "cancelled"})
        existing = {
            (task.trial_id.id, task.reminder_for_start, task.reminder_lead)
            for task in task_model.search([("trial_id", "in", upcoming.ids)])
        }
        for trial in upcoming:
            for lead in (24, 1):
                due_at = trial.starts_at - timedelta(hours=lead)
                key = trial.id, trial.starts_at, lead
                if key in existing or not now - timedelta(minutes=20) <= due_at <= now:
                    continue
                task_model.create({
                    "name": _("Trial Reminder (%(hours)s h): %(trial)s", hours=lead, trial=trial.name),
                    "scope": "family",
                    "trial_id": trial.id,
                    "family_id": trial.family_id.id,
                    "assignee_id": trial.family_id.owner_id.id,
                    "due_at": due_at,
                    "due_date": fields.Date.context_today(
                        trial.with_context(tz=trial.family_id.owner_id.tz or "UTC"), due_at
                    ),
                    "reminder_for_start": trial.starts_at,
                    "reminder_lead": lead,
                })


    def write(self, vals):
        changed = {"state", "starts_at", "child_id"}.intersection(vals)
        previous = {trial.id: (trial.state, trial.starts_at, trial.child_id) for trial in self} if changed else {}
        result = super().write(vals)
        if previous:
            revised = self.filtered(lambda trial: previous[trial.id] != (trial.state, trial.starts_at, trial.child_id))
            self.env["wahy.trial.email"]._cancel_pending([("trial_id", "in", revised.ids)])
        return result

    @api.model
    def _cron_trial_email(self):
        if os.environ.get("WAHY_TRIAL_EMAIL_ENABLED") != "1" or not self.env.company.email_formatted:
            return
        now = fields.Datetime.now()
        ledger = self.env["wahy.trial.email"].sudo()
        trials = self.sudo().search([
            ("kind", "=", "trial"), ("state", "=", "booked"),
            ("starts_at", ">", now), ("starts_at", "<=", now + timedelta(hours=24)),
            ("family_id.active", "=", True), ("family_id.contact_opt_out", "=", False),
            ("family_id.timezone", "!=", False), ("family_id.language", "in", ("ar", "en")),
        ])
        sent_keys = {
            (entry.trial_id.id, entry.trial_start, entry.lead)
            for entry in ledger.search([("trial_id", "in", trials.ids)])
        }
        mails = self.env["mail.mail"].sudo()
        queued = False
        for trial in trials:
            address = tools.email_normalize(trial.family_id.email or "", strict=True)
            if not address or trial.family_id._contact_is_blocked("email", address):
                continue
            zone = pytz.timezone(trial.family_id.timezone)
            locale = "ar_001" if trial.family_id.language == "ar" else "en_US"
            due_times = set()
            for lead in (24, 1):
                key = trial.id, trial.starts_at, lead
                due_at = _reminder_time(trial.starts_at, lead, zone)
                if key in sent_keys:
                    due_times.add(due_at)
                    continue
                if not due_at or due_at in due_times or not now - timedelta(minutes=15) <= due_at <= now:
                    continue
                due_times.add(due_at)
                local_start = format_datetime(self.env, trial.starts_at, tz=zone.zone, lang_code=locale)
                translate = self.with_context(lang=locale).env._
                mail = mails.with_context({}).create({
                    "subject": translate("Academy Trial Reminder"),
                    "email_from": self.env.company.email_formatted,
                    "email_to": address,
                    "body_html": Markup("<p>%s</p>") % translate(
                        "Reminder: the academy trial starts at %(starts_at)s (%(timezone)s).",
                        starts_at=local_start, timezone=zone.zone,
                    ),
                    "auto_delete": False,
                })
                ledger.create({
                    "trial_id": trial.id, "trial_start": trial.starts_at, "lead": lead, "due_at": due_at, "mail_id": mail.id,
                })
                queued = True
        if queued:
            self.env.ref("mail.ir_cron_mail_scheduler_action").sudo()._trigger()


def _reminder_time(starts_at, lead, zone):
    nominal = starts_at - timedelta(hours=lead)
    local = pytz.UTC.localize(nominal).astimezone(zone)
    if 8 <= local.hour < 21:
        return nominal
    next_day = local.date() + timedelta(days=local.hour >= 21)
    try:
        adjusted = zone.localize(datetime.combine(next_day, time(8)), is_dst=None)
    except (pytz.AmbiguousTimeError, pytz.NonExistentTimeError):
        return False
    due_at = adjusted.astimezone(pytz.UTC).replace(tzinfo=None)
    return due_at if due_at < starts_at else False


class WahyTrialEmail(models.Model):
    _name = "wahy.trial.email"
    _description = "Wahy Trial Email Ledger"

    trial_id = fields.Many2one("wahy.session", required=True, index=True, ondelete="restrict")
    trial_start = fields.Datetime(required=True)
    lead = fields.Integer(required=True)
    due_at = fields.Datetime(required=True)
    mail_id = fields.Many2one("mail.mail", required=True, ondelete="restrict", index=True)

    _unique_trial_email = models.Constraint(
        "UNIQUE(trial_id, trial_start, lead)", "This trial email reminder is already registered."
    )

    @api.model
    def _cancel_pending(self, domain):
        pending = self.sudo().search([*domain, ("mail_id.state", "=", "outgoing")])
        pending.mail_id.write({"state": "cancel"})


class MailMail(models.Model):
    _inherit = "mail.mail"

    def send(self, auto_commit=False, raise_exception=False, post_send_callback=None):
        now = fields.Datetime.now()
        reminder_emails = self.env["wahy.trial.email"].sudo().search([("mail_id", "in", self.ids)])
        rejected = reminder_emails.filtered(lambda entry: (
            os.environ.get("WAHY_TRIAL_EMAIL_ENABLED") != "1"
            or entry.trial_id.state != "booked" or entry.trial_id.starts_at != entry.trial_start
            or entry.trial_start <= now or not entry.due_at <= now <= entry.due_at + timedelta(minutes=15)
            or not _family_may_receive(entry.trial_id.family_id, entry.mail_id.email_to)
        )).mail_id
        reports = self.env["wahy.progress"].sudo().search([("delivery_mail_id", "in", self.ids)])
        rejected |= reports.filtered(lambda report: (
            report.state != "approved" or not report.current
            or not _family_may_receive(report.subscription_id.family_id, report.delivery_mail_id.email_to)
        )).delivery_mail_id
        rejected.filtered(lambda mail: mail.state == "outgoing").write({"state": "cancel"})
        return super(MailMail, self - rejected.with_env(self.env)).send(
            auto_commit=auto_commit, raise_exception=raise_exception, post_send_callback=post_send_callback,
        )


def _family_may_receive(family, address):
    return (address and not family._contact_is_blocked("email", address)
            and tools.email_normalize(family.email or "", strict=True) == address)
