from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .hold import lock_teachers

GUARDED = {"teacher_id", "starts_at", "duration_minutes", "state"}


class Session(models.Model):
    _inherit = "wahy.session"

    @api.model_create_multi
    def create(self, vals_list):
        lock_teachers(self.env, [vals.get("teacher_id") for vals in vals_list])
        sessions = super().create(vals_list)
        sessions._wahy_check_holds()
        return sessions

    def write(self, vals):
        guarded = GUARDED & set(vals)
        if guarded:
            lock_teachers(self.env, (self.teacher_id.ids or []) + [vals.get("teacher_id")])
        result = super().write(vals)
        if guarded:
            self._wahy_check_holds()
        return result

    def _wahy_check_holds(self):
        """A lesson or trial can't take a time held for another family's pending trial request."""
        Hold = self.env["wahy.trial.hold"].sudo()
        live = self.sudo().filtered(lambda s: s.state not in ("cancelled", "rescheduled") and s.teacher_id
                                    and s.starts_at and s.ends_at)
        if not live:
            return
        Hold._wahy_expire_stale(live.teacher_id.ids)
        for session in live:
            clash = Hold.search([("teacher_id", "=", session.teacher_id.id), ("state", "=", "held"),
                                 ("expires_at", ">", fields.Datetime.now()),
                                 ("starts_at", "<", session.ends_at), ("ends_at", ">", session.starts_at)], limit=1)
            if clash:
                raise ValidationError(_(
                    "This time is held for a pending trial request (%(request)s). Approve or reject that request "
                    "first, or pick another time.", request=clash.request_id.name or clash.request_id.id))
