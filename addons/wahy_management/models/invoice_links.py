from odoo import _, fields, models

from .common import window_action


def _invoice_action(env, subscriptions):
    moves = env["account.move.line"].sudo().search([("wahy_subscription_id", "in", subscriptions.ids)]).move_id
    return moves


class WahySubscriptionInvoices(models.Model):
    _inherit = "wahy.subscription"

    invoice_count = fields.Integer(compute="_compute_invoice_count", string="Invoices")

    def _compute_invoice_count(self):
        for subscription in self:
            subscription.invoice_count = len(_invoice_action(self.env, subscription))

    def action_open_invoices(self):
        self.ensure_one()
        return window_action(self.env, _("Invoices"), "account.move", _invoice_action(self.env, self))


class WahyChildInvoices(models.Model):
    _inherit = "wahy.child"

    invoice_count = fields.Integer(compute="_compute_invoice_count", string="Invoices")

    def _compute_invoice_count(self):
        Subscription = self.env["wahy.subscription"].sudo()
        for child in self:
            child.invoice_count = len(_invoice_action(self.env, Subscription.search([("child_id", "=", child.id)])))

    def action_open_invoices(self):
        self.ensure_one()
        subscriptions = self.env["wahy.subscription"].sudo().search([("child_id", "=", self.id)])
        return window_action(self.env, _("Invoices"), "account.move", _invoice_action(self.env, subscriptions))
