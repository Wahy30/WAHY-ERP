from odoo import api, fields, models
from odoo.exceptions import AccessError


class AccountMove(models.Model):
    _inherit = "account.move"

    wahy_billing_month = fields.Date(string="Wahy billing month", readonly=True, copy=False, index=True)


    wahy_subscription_count = fields.Integer(compute="_compute_wahy_subscription_count")

    @api.depends("invoice_line_ids.wahy_subscription_id")
    @api.depends_context("uid", "company")
    def _compute_wahy_subscription_count(self):
        for invoice in self:
            invoice.wahy_subscription_count = len(invoice._wahy_visible_subscriptions())

    def _wahy_visible_subscriptions(self):
        self.ensure_one()
        return self.invoice_line_ids.wahy_subscription_id._filtered_access("read")

    def action_open_wahy_subscriptions(self):
        self.ensure_one()
        self.check_access("read")
        return _subscription_action(self._wahy_visible_subscriptions())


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


    wahy_subscription_can_open = fields.Boolean(compute="_compute_wahy_subscription_can_open")

    @api.depends("wahy_subscription_id")
    @api.depends_context("uid", "company")
    def _compute_wahy_subscription_can_open(self):
        for line in self:
            line.wahy_subscription_can_open = bool(line.wahy_subscription_id._filtered_access("read"))

    def action_open_wahy_subscription(self):
        self.ensure_one()
        self.check_access("read")
        return _subscription_action(self.wahy_subscription_id._filtered_access("read"))


def _subscription_action(subscriptions):
    if not subscriptions:
        raise AccessError(subscriptions.env._("There are no linked subscriptions you can open."))
    action = {
        "type": "ir.actions.act_window",
        "name": subscriptions.env._("Subscriptions"),
        "res_model": "wahy.subscription",
        "views": [(False, "list"), (False, "form")],
        "domain": [("id", "in", subscriptions.ids)],
    }
    if len(subscriptions) == 1:
        action.update(views=[(False, "form")], res_id=subscriptions.id)
    return action
