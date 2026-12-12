from datetime import timedelta

from odoo import _, fields, models
from odoo.exceptions import UserError


class WahySyncWizard(models.TransientModel):
    _name = "wahy.mi.sync.wizard"
    _description = "Read Ad History"

    account_ids = fields.Many2many("wahy.mi.ad.account", required=True,
                                   domain=[("connection_mode", "=", "api")])
    date_from = fields.Date(required=True, default=lambda self: fields.Date.context_today(self) - timedelta(days=90))
    date_to = fields.Date(required=True, default=fields.Date.context_today)

    def action_sync(self):
        self.ensure_one()
        if self.date_from > self.date_to:
            raise UserError(_("The start date must be before the end date."))
        if (self.date_to - self.date_from).days > 1100:
            raise UserError(_("Read at most three years at a time."))
        self.account_ids.check_access("write")
        messages = self.account_ids.sudo()._sync(self.date_from, self.date_to, manual=True)
        return {"type": "ir.actions.client", "tag": "display_notification",
                "params": {"type": "info", "sticky": True, "message": "\n".join(messages)}}
