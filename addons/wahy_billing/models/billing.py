from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError


class Subscription(models.Model):
    _inherit = "wahy.subscription"

    billing_package_id = fields.Many2one("wahy.billing.package", ondelete="restrict", tracking=True)
    billing_company_id = fields.Many2one(
        "res.company", string="Billing company", ondelete="restrict", default=lambda self: self.env.company,
    )

    billing_invoice_line_ids = fields.One2many(
        "account.move.line", "wahy_subscription_id", string="Billing invoice lines",
        groups="account.group_account_readonly,account.group_account_invoice",
    )
    billing_invoice_count = fields.Integer(compute="_compute_billing_invoice_count")

    def _visible_billing_invoices(self):
        invoices = self.env["account.move"]
        lines = self.env["account.move.line"]
        if not invoices.has_access("read") or not lines.has_access("read"):
            return {}
        lines = lines.search([
            ("wahy_subscription_id", "in", self.ids),
            ("move_id.move_type", "in", ("out_invoice", "out_refund")),
        ])
        visible = lines.move_id._filtered_access("read")
        return {
            subscription.id: subscription_lines.move_id & visible
            for subscription, subscription_lines in lines.grouped("wahy_subscription_id").items()
        }

    @api.depends("billing_invoice_line_ids.move_id", "billing_invoice_line_ids.move_id.move_type")
    @api.depends_context("uid", "company")
    def _compute_billing_invoice_count(self):
        by_subscription = self._visible_billing_invoices()
        for subscription in self:
            subscription.billing_invoice_count = len(by_subscription.get(subscription.id, ()))

    def action_open_billing_invoices(self):
        self.ensure_one()
        self.check_access("read")
        invoices = self._visible_billing_invoices().get(self.id)
        if not invoices:
            raise AccessError(self.env._("There are no linked invoices you can open."))
        action = self.env["ir.actions.actions"]._for_xml_id("account.action_move_out_invoice_type")
        action["domain"] = [("id", "in", invoices.ids)]
        if len(invoices) == 1:
            action.update(views=[(False, "form")], res_id=invoices.id)
        return action

    @api.onchange("billing_package_id")
    def _onchange_billing_package(self):
        if self.billing_package_id:
            package = self.billing_package_id
            self.duration_minutes = str(package.duration_minutes)
            self.lessons_per_week = package.lessons_per_week
            self.billing_company_id = self.billing_company_id or self.env.company

    def action_open_family_invoice_wizard(self):
        self.ensure_one()
        self.check_access("read")
        if not self.env.user.has_group("account.group_account_invoice"):
            raise AccessError(self.env._("You need invoicing rights to prepare a family invoice."))
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Prepare family invoice"),
            "res_model": "wahy.family.invoice.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_subscription_id": self.id},
        }

    def _family_invoice_line(self, month, currency):
        self.ensure_one()
        package = self.billing_package_id
        if not package.active or not package.product_id.active or not package.product_id.sale_ok:
            raise UserError(self.env._("A family subscription uses an unavailable package."))
        if package.currency_id != currency or currency != self.env.company.currency_id:
            raise UserError(self.env._("The package currency must match the billing company's sales-price currency."))
        if self.duration_minutes != str(package.duration_minutes) or self.lessons_per_week != package.lessons_per_week:
            raise UserError(self.env._("A subscription's duration or weekly schedule differs from its selected package."))
        invoice_language = self.customer_partner_id.lang or self.env.lang
        package_name = package.with_context(lang=invoice_language).name
        return {
            "product_id": package.product_id.id,
            "quantity": 1,
            "price_unit": package.product_id.with_company(self.env.company).list_price,
            "name": self.env._("%(student)s — %(package)s — %(month)s",
                               student=self.child_id.name, package=package_name, month=month.strftime("%Y-%m")),
            "wahy_subscription_id": self.id,
            "wahy_billing_month": month,
        }


class FamilyInvoiceWizard(models.TransientModel):
    _name = "wahy.family.invoice.wizard"
    _description = "Prepare a Monthly Family Invoice"

    subscription_id = fields.Many2one("wahy.subscription", required=True, readonly=True)
    billing_month = fields.Date(
        string="Billing month", required=True, default=lambda self: fields.Date.context_today(self).replace(day=1),
        help="Select any date in the month to bill.",
    )

    def action_create_draft(self):
        self.ensure_one()
        subscription = self.subscription_id
        subscription.check_access("read")
        if not self.env.user.has_group("account.group_account_invoice"):
            raise AccessError(self.env._("You need invoicing rights to prepare a family invoice."))

        company = self.env.company
        partner = subscription.customer_partner_id
        currency = subscription.billing_package_id.currency_id
        if (not currency or subscription.billing_company_id != company or not partner
                or (partner.company_id and partner.company_id != company)):
            raise UserError(self.env._("Assign a package and a paying contact for the current billing company."))
        partner.check_access("read")
        if not partner.try_lock_for_update(allow_referencing=True):
            raise UserError(self.env._("Another invoice is being prepared for this customer. Try again shortly."))

        month = fields.Date.start_of(self.billing_month, "month")
        last_day = fields.Date.end_of(month, "month")
        siblings = self.env["wahy.subscription"].search([
            ("family_id", "=", subscription.family_id.id),
            ("customer_partner_id", "=", partner.id),
            ("billing_company_id", "=", company.id),
            ("billing_package_id.currency_id", "=", currency.id),
            ("state", "=", "active"),
            ("family_id.active", "=", True),
            ("child_id.active", "=", True),
            ("start_date", "<=", last_day),
            "|", ("end_date", "=", False), ("end_date", ">=", month),
        ], order="child_id, id")

        invoice_lines = self.env["account.move.line"].search([
            ("wahy_billing_month", "=", month),
            ("wahy_subscription_id", "in", (siblings | subscription).ids),
        ])
        if subscription not in siblings and subscription not in invoice_lines.wahy_subscription_id:
            raise UserError(self.env._("This subscription is not active in the selected billing month."))
        if any(move.company_id != company or move.partner_id != partner or move.currency_id != currency
               for move in invoice_lines.move_id):
            raise UserError(self.env._("A subscription was already billed with different accounting details."))
        if any(line.move_id.state == "cancel" for line in invoice_lines):
            raise UserError(self.env._("A package invoice for this month was cancelled. Review or reset that invoice before billing again."))

        missing = siblings - invoice_lines.wahy_subscription_id
        invoice = self.env["account.move"].search([
            ("state", "=", "draft"),
            ("move_type", "=", "out_invoice"),
            ("company_id", "=", company.id),
            ("partner_id", "=", partner.id),
            ("currency_id", "=", currency.id),
            ("wahy_billing_month", "=", month),
        ], order="id", limit=1)
        if missing:
            commands = [Command.create(item._family_invoice_line(month, currency)) for item in missing]
            if invoice:
                invoice.write({"invoice_line_ids": commands})
            else:
                invoice = invoice.create({
                    "move_type": "out_invoice",
                    "auto_post": "no",
                    "company_id": company.id,
                    "partner_id": partner.id,
                    "currency_id": currency.id,
                    "wahy_billing_month": month,
                    "invoice_line_ids": commands,
                })
        elif not invoice:
            invoice = invoice_lines.filtered(lambda line: line.wahy_subscription_id == subscription).move_id
        invoice.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Family invoice"),
            "res_model": "account.move",
            "res_id": invoice.id,
            "view_mode": "form",
            "target": "current",
        }
