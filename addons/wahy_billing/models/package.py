from odoo import api, fields, models


class BillingPackage(models.Model):
    _name = "wahy.billing.package"
    _description = "Wahy Monthly Class Package"
    _order = "duration_minutes, lessons_per_week"

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    product_id = fields.Many2one("product.product", required=True, ondelete="restrict")
    duration_minutes = fields.Integer(required=True)
    lessons_per_week = fields.Integer(required=True)
    lessons_per_month = fields.Integer(required=True)
    currency_id = fields.Many2one("res.currency", required=True, default=lambda self: self.env.ref("base.USD"))
    price = fields.Monetary(compute="_compute_price", currency_field="currency_id")

    _unique_product = models.Constraint("UNIQUE(product_id)", "A service product can belong to only one package.")
    _valid_package = models.Constraint(
        "CHECK(duration_minutes > 0 AND lessons_per_week > 0 AND lessons_per_month > 0)",
        "The class duration and quantities must be positive.",
    )

    @api.depends("product_id.list_price")
    def _compute_price(self):
        for package in self:
            package.price = package.product_id.list_price
