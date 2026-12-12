from odoo import fields, models


class WahyImportBatch(models.Model):
    _name = "wahy.mi.import.batch"
    _description = "Ad Data Import Log"
    _order = "id desc"

    name = fields.Char(required=True)
    account_id = fields.Many2one("wahy.mi.ad.account", ondelete="cascade", index=True)
    source = fields.Selection([("api", "Direct connection"), ("file", "CSV / Excel file"), ("leads", "Leads file")],
                              required=True)
    file_name = fields.Char()
    date_from = fields.Date()
    date_to = fields.Date()
    state = fields.Selection([("running", "Running"), ("done", "Done"), ("failed", "Failed")], default="running",
                             required=True)
    rows_created = fields.Integer(string="New Rows")
    rows_updated = fields.Integer(string="Updated Rows")
    rows_skipped = fields.Integer(string="Unchanged Rows")
    rows_stale = fields.Integer(string="Rows No Longer Reported")
    log = fields.Text()
    user_id = fields.Many2one("res.users", default=lambda self: self.env.user, readonly=True)
