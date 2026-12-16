"""A pending trial request holds its time for a while, so the form, the chat and manual booking can't take it twice.

The database itself refuses two live holds on the same teacher and time (an exclusion constraint), and every hold or
booking first locks the teacher's row, so two families pressing at the same moment, or a hold and a manual booking,
are served one after the other. When a hold runs out the family's request stays open; only the time is let go.
"""
import logging
from datetime import timedelta

import psycopg2

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

PARAM_HOLD_HOURS = "wahy_signup.hold_hours"
STATES = [("held", "محجوز مؤقتًا"), ("released", "اتفك"), ("expired", "خلصت مدته"), ("booked", "اتحجز")]


def lock_teachers(env, teacher_ids):
    """Serialise everything that books or holds a time for these teachers.

    NO KEY UPDATE, not UPDATE: saving a request or a session already takes a key-share lock on the teacher (its
    foreign key), and a plain FOR UPDATE on top of that lets two bookings deadlock each other."""
    ids = sorted({int(t) for t in teacher_ids if t})
    if ids:
        env.cr.execute("SELECT id FROM wahy_teacher WHERE id = ANY(%s) ORDER BY id FOR NO KEY UPDATE", [ids])


class TrialHold(models.Model):
    _name = "wahy.trial.hold"
    _description = "Wahy: trial time held for a pending request"
    _order = "id desc"

    teacher_id = fields.Many2one("wahy.teacher", required=True, readonly=True, index=True, ondelete="cascade")
    starts_at = fields.Datetime(required=True, readonly=True)
    ends_at = fields.Datetime(required=True, readonly=True)
    request_id = fields.Many2one("wahy.agent.booking.request", required=True, readonly=True, index=True,
                                 ondelete="cascade")
    state = fields.Selection(STATES, required=True, default="held", readonly=True, index=True)
    expires_at = fields.Datetime(required=True, readonly=True, index=True)

    _no_double_hold = models.Constraint(
        """EXCLUDE USING gist (
            int8range(teacher_id::bigint, teacher_id::bigint + 1) WITH &&,
            tsrange(starts_at, ends_at) WITH &&
        ) WHERE (state = 'held')""",
        "The teacher's time is already held for another request.",
    )
    _valid_span = models.Constraint("CHECK(ends_at > starts_at)", "A hold needs an end after its start.")

    @api.model
    def _wahy_hours(self):
        hours = self.env["ir.config_parameter"].sudo().get_int(PARAM_HOLD_HOURS)
        return hours if hours > 0 else 12

    @api.model
    def _wahy_expire_stale(self, teacher_ids=None):
        domain = [("state", "=", "held"), ("expires_at", "<=", fields.Datetime.now())]
        if teacher_ids:
            domain.append(("teacher_id", "in", list(teacher_ids)))
        stale = self.sudo().search(domain)
        if stale:
            stale.write({"state": "expired"})
            for hold in stale:
                hold.request_id._wahy_hold_expired()
        return stale

    @api.model
    def _wahy_hold(self, request):
        """Hold the request's time, or raise UserError when it's no longer free."""
        request = request.sudo()
        lock_teachers(self.env, request.teacher_id.ids)
        self._wahy_expire_stale(request.teacher_id.ids)
        end = request.starts_at + timedelta(minutes=request.minutes or 30)
        free = self.env["wahy.trial.finder"].with_context(wahy_skip_request_ids=request.ids).wahy_is_free(
            request.teacher_id, request.starts_at, request.minutes or 30, min_notice_hours=0)
        if not free:
            raise UserError(_("The time isn't free anymore."))
        try:
            with self.env.cr.savepoint():
                hold = self.sudo().create({
                    "teacher_id": request.teacher_id.id, "starts_at": request.starts_at, "ends_at": end,
                    "request_id": request.id,
                    "expires_at": fields.Datetime.now() + timedelta(hours=self._wahy_hours())})
                hold.flush_recordset()
        except (psycopg2.IntegrityError, ValidationError) as exc:
            _logger.info("Trial hold refused for request %s: %s", request.id, exc)
            raise UserError(_("The time isn't free anymore.")) from exc
        return hold

    def _wahy_release(self, state="released"):
        self.filtered(lambda h: h.state == "held").sudo().write({"state": state})

    @api.model
    def _cron_wahy_expire(self):
        self._wahy_expire_stale()


class TrialFinder(models.AbstractModel):
    _inherit = "wahy.trial.finder"

    def _wahy_busy(self, teacher, start, end):
        spans = super()._wahy_busy(teacher, start, end)
        skip = self.env.context.get("wahy_skip_request_ids") or []
        holds = self.env["wahy.trial.hold"].sudo().search([
            ("teacher_id", "=", teacher.id), ("state", "=", "held"), ("expires_at", ">", fields.Datetime.now()),
            ("ends_at", ">", start), ("starts_at", "<", end), ("request_id", "not in", skip)])
        return spans + [(h.starts_at, h.ends_at) for h in holds]
