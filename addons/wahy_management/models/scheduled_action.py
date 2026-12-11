import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

ACTION_TYPES = [
    ("pause_subscription", "Pause Subscription"),
    ("resume_subscription", "Resume Subscription"),
    ("stop_subscription", "Stop Subscription"),
    ("followup", "Create Follow-up Task"),
]
SUBSCRIPTION_TYPES = {"pause_subscription", "resume_subscription", "stop_subscription"}


class WahyScheduledAction(models.Model):
    _name = "wahy.scheduled.action"
    _description = "Wahy Scheduled Action"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "run_at, id"

    name = fields.Char(compute="_compute_name", store=True, readonly=False, required=True, precompute=True)
    action_type = fields.Selection(ACTION_TYPES, required=True, default="followup", tracking=True)
    run_at = fields.Datetime(string="Run On", required=True, tracking=True,
                             default=lambda self: fields.Datetime.now())
    subscription_id = fields.Many2one("wahy.subscription", ondelete="cascade", index=True, tracking=True)
    family_id = fields.Many2one("wahy.family", string="Customer", ondelete="cascade", index=True,
                                compute="_compute_family", store=True, readonly=False, tracking=True, precompute=True)
    pause_return_date = fields.Date(string="Return Date")
    stop_reason = fields.Char()
    end_date = fields.Date(string="Last Day")
    message = fields.Text(string="Details", help="What the follow-up task should say.")
    assignee_id = fields.Many2one("res.users", domain=[("share", "=", False)], string="Assign To",
                                  default=lambda self: self.env.user)
    state = fields.Selection([("pending", "Pending"), ("done", "Done"), ("failed", "Failed"),
                              ("cancelled", "Cancelled")], required=True, default="pending", tracking=True,
                             index=True)
    result = fields.Char(readonly=True, copy=False)
    done_at = fields.Datetime(readonly=True, copy=False)
    followup_id = fields.Many2one("wahy.followup", readonly=True, copy=False)

    @api.depends("action_type", "subscription_id", "family_id")
    def _compute_name(self):
        labels = dict(self._fields["action_type"]._description_selection(self.env))
        for action in self:
            target = action.subscription_id.display_name or action.family_id.display_name or ""
            action.name = " • ".join(filter(None, [labels.get(action.action_type), target]))

    @api.depends("subscription_id")
    def _compute_family(self):
        for action in self:
            if action.subscription_id:
                action.family_id = action.subscription_id.family_id

    @api.constrains("action_type", "subscription_id", "family_id", "pause_return_date", "stop_reason", "message")
    def _check_details(self):
        for action in self:
            if action.action_type in SUBSCRIPTION_TYPES and not action.subscription_id:
                raise ValidationError(_("Choose the subscription for this action."))
            if action.action_type == "pause_subscription" and not action.pause_return_date:
                raise ValidationError(_("Set the return date for the pause."))
            if action.action_type == "stop_subscription" and not (action.stop_reason or "").strip():
                raise ValidationError(_("Enter the reason for stopping the subscription."))
            if action.action_type == "followup" and not action.family_id:
                raise ValidationError(_("Choose the customer for this action."))

    def write(self, vals):
        if set(vals) - {"state", "result", "done_at", "followup_id"} and any(
                action.state == "done" for action in self):
            raise UserError(_("A completed action cannot be changed."))
        return super().write(vals)

    def action_cancel(self):
        self.filtered(lambda action: action.state == "pending").write({"state": "cancelled"})
        return True

    def action_reset(self):
        self.filtered(lambda action: action.state in ("failed", "cancelled")).write(
            {"state": "pending", "result": False})
        return True

    def action_run_now(self):
        self.check_access("write")
        for action in self.filtered(lambda action: action.state in ("pending", "failed")):
            action._execute()
        return True

    @api.model
    def _cron_run_due(self):
        due = self.sudo().search([("state", "=", "pending"), ("run_at", "<=", fields.Datetime.now())],
                                 order="run_at, id", limit=50)
        cron = self.env["ir.cron"]
        cron._commit_progress(remaining=len(due))
        for action in due:
            action._execute()
            if not cron._commit_progress(1):
                break

    def _execute(self):
        self.ensure_one()
        try:
            with self.env.cr.savepoint():
                result = getattr(self, "_run_" + self.action_type)()
            self.write({"state": "done", "result": result or _("Done"), "done_at": fields.Datetime.now()})
        except (UserError, ValidationError) as error:
            self.write({"state": "failed", "result": str(error.args[0] if error.args else error)[:250]})
        except Exception:
            _logger.exception("Wahy scheduled action %s failed", self.id)
            self.write({"state": "failed", "result": _("Unexpected error. Ask the administrator to check the log.")})

    def _subscription(self):
        return self.subscription_id.sudo()

    def _run_pause_subscription(self):
        self._subscription().write({"state": "paused", "pause_return_date": self.pause_return_date})
        return _("Subscription paused until %(date)s", date=self.pause_return_date)

    def _run_resume_subscription(self):
        self._subscription().write({"state": "active", "pause_return_date": False})
        return _("Subscription is active again")

    def _run_stop_subscription(self):
        subscription = self._subscription()
        end_date = self.end_date or fields.Date.context_today(self.with_context(tz=subscription.timezone))
        future = subscription.session_ids.filtered(
            lambda session: session.state == "scheduled" and session.starts_at >= fields.Datetime.now())
        future.write({"state": "cancelled", "changed_by": "academy", "credit_decision": "no_credit"})
        subscription.write({"state": "stopped", "end_date": max(end_date, subscription.start_date),
                            "stop_reason": self.stop_reason})
        return _("Subscription stopped; %(count)s future lessons cancelled", count=len(future))

    def _run_followup(self):
        followup = self.env["wahy.followup"].sudo().create({
            "name": (self.message or self.name).strip().splitlines()[0][:120],
            "scope": "family", "family_id": self.family_id.id, "assignee_id": self.assignee_id.id,
            "due_date": fields.Date.context_today(self), "description": self.message,
        })
        self.followup_id = followup
        return _("Follow-up task created")
