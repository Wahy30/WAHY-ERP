from odoo import fields, models


class AccountMove(models.Model):
    _inherit = "account.move"

    wahy_billing_month = fields.Date(string="Wahy billing month", readonly=True, copy=False, index=True)


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    wahy_subscription_id = fields.Many2one(
        "wahy.subscription", string="Wahy subscription", readonly=True, copy=False, ondelete="restrict", index=True,
    )
    wahy_billing_month = fields.Date(string="Wahy billing month", readonly=True, copy=False)

    _unique_wahy_month = models.Constraint(
        "UNIQUE(wahy_subscription_id, wahy_billing_month)",
        "An academy subscription can be billed only once for a given month.",
    )
