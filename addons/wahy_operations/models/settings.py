from odoo import fields, models, release


class WahyHealth(models.TransientModel):
    _name = "wahy.health"
    _description = "Wahy System Health"

    odoo_release = fields.Char(default=lambda self: release.version, readonly=True)
    database_ready = fields.Boolean(string="Academy Database Available", compute="_compute_database_ready")

    def _compute_database_ready(self):
        self.env["wahy.family"].search_count([], limit=1)
        for check in self:
            check.database_ready = True
