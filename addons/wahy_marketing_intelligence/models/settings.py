from odoo import api, fields, models

from .common import PARAMS


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    wahy_mi_attribution_model = fields.Selection(
        [("first", "First touch"), ("last", "Last touch")], string="Attribution Model",
        config_parameter=PARAMS["attribution_model"][0], default="first",
        help="First touch credits the first ad that brought the customer; last touch credits the last one before paying.")
    wahy_mi_attribution_window = fields.Integer(
        string="Attribution Window (Days)", config_parameter=PARAMS["attribution_window"][0], default=30,
        help="An ad touch counts only if it happened at most this many days before the first contact.")
    wahy_mi_min_evidence = fields.Selection(
        [("ad", "Exact ad id"), ("campaign", "Campaign (id or UTM campaign)"), ("platform", "Platform only")],
        string="Minimum Evidence", config_parameter=PARAMS["min_evidence"][0], default="campaign",
        help="Customers with weaker evidence are shown as unknown source instead of being guessed.")
    wahy_mi_lookback_days = fields.Integer(string="Days Re-read Each Sync", config_parameter=PARAMS["lookback_days"][0],
                                           default=28)
    wahy_mi_history_days = fields.Integer(string="History on First Sync (Days)", config_parameter=PARAMS["history_days"][0],
                                          default=90)
    wahy_mi_meta_api_version = fields.Char(string="Meta API Version", config_parameter=PARAMS["meta_api_version"][0],
                                           default="v27.0")
    wahy_mi_google_api_version = fields.Char(string="Google Ads API Version",
                                             config_parameter=PARAMS["google_api_version"][0], default="v26")
    wahy_mi_commission_percent = fields.Float(string="Sales Commission (% of Collected)",
                                              config_parameter=PARAMS["commission_percent"][0])
    wahy_mi_gateway_fee_percent = fields.Float(string="Payment Gateway Fees (% of Collected)",
                                               config_parameter=PARAMS["gateway_fee_percent"][0])
    wahy_mi_service_cost_per_student = fields.Float(string="Other Service Cost per Student per Month",
                                                    config_parameter=PARAMS["service_cost_per_student"][0])
    wahy_mi_overhead_monthly = fields.Float(string="Monthly Operating Costs to Share",
                                            config_parameter=PARAMS["overhead_monthly"][0],
                                            help="Rent, salaries outside teaching, software... Shared between "
                                                 "customer groups by their share of paying customers.")
    wahy_mi_other_marketing_monthly = fields.Float(string="Other Monthly Marketing and Sales Costs",
                                                   config_parameter=PARAMS["other_marketing_monthly"][0],
                                                   help="Used for the full acquisition cost (designers, agency, sales salaries).")
    wahy_mi_min_sample = fields.Integer(string="Minimum Sample Size", config_parameter=PARAMS["min_sample"][0], default=10,
                                        help="Ratios based on fewer records are marked as small samples.")
    wahy_mi_followup_hours = fields.Integer(string="Follow-up Limit (Hours)", config_parameter=PARAMS["followup_hours"][0],
                                            default=24)
    wahy_mi_sync_interval_hours = fields.Integer(string="Sync Every (Hours)", compute="_compute_sync_interval",
                                                 inverse="_inverse_sync_interval", readonly=False)

    @api.depends("company_id")
    def _compute_sync_interval(self):
        cron = self.env.ref("wahy_marketing_intelligence.cron_sync_ads", raise_if_not_found=False)
        for settings in self:
            settings.wahy_mi_sync_interval_hours = (cron.interval_number if cron and cron.interval_type == "hours"
                                                    else 24 if cron and cron.interval_type == "days" else 6)

    def _inverse_sync_interval(self):
        cron = self.env.ref("wahy_marketing_intelligence.cron_sync_ads", raise_if_not_found=False)
        for settings in self:
            if cron and settings.wahy_mi_sync_interval_hours > 0:
                cron.sudo().write({"interval_number": settings.wahy_mi_sync_interval_hours, "interval_type": "hours"})

    def action_wahy_mi_recompute_attribution(self):
        self.env["wahy.family"].sudo()._mi_recompute_all()
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "success", "sticky": False, "message": self.env._("Ad sources were recalculated for every customer.")}}
