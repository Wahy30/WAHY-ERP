from odoo import api, fields, models

from .common import PLATFORMS


class WahyAdCampaign(models.Model):
    _name = "wahy.mi.campaign"
    _description = "Ad Campaign"
    _inherit = ["mail.thread"]
    _order = "account_id, name"

    name = fields.Char(required=True, tracking=True)
    external_id = fields.Char(string="Campaign ID", required=True, index=True)
    account_id = fields.Many2one("wahy.mi.ad.account", required=True, ondelete="cascade", index=True)
    platform = fields.Selection(related="account_id.platform", store=True, index=True)
    company_id = fields.Many2one(related="account_id.company_id", store=True)
    currency_id = fields.Many2one(related="account_id.currency_id")
    status = fields.Char()
    objective = fields.Char()
    utm_campaign_id = fields.Many2one("utm.campaign", string="UTM Campaign", ondelete="set null",
                                      help="Links website and WhatsApp leads that carry this utm_campaign value.")
    utm_name = fields.Char(string="UTM Campaign Value", index=True,
                           help="The utm_campaign text used in this campaign's links. Defaults to the campaign ID.")
    country_ids = fields.Many2many("res.country", string="Target Markets")
    language = fields.Selection([("ar", "Arabic"), ("en", "English"), ("both", "Arabic and English")])
    subject_id = fields.Many2one("wahy.subject", string="Program")
    adset_ids = fields.One2many("wahy.mi.adset", "campaign_id")
    analytic_account_id = fields.Many2one("account.analytic.account", string="Cost Center", ondelete="set null")
    spend_total = fields.Monetary(compute="_compute_spend", currency_field="currency_id", string="Total Spend")

    _account_external_unique = models.Constraint("UNIQUE(account_id, external_id)", "This campaign already exists.")

    def _compute_spend(self):
        groups = self.env["wahy.mi.spend"]._read_group([("campaign_id", "in", self.ids)], ["campaign_id"], ["spend:sum"])
        totals = {campaign.id: total for campaign, total in groups}
        for campaign in self:
            campaign.spend_total = totals.get(campaign.id, 0.0)

    @api.depends("name", "platform")
    def _compute_display_name(self):
        labels = dict(PLATFORMS)
        for campaign in self:
            campaign.display_name = "%s • %s" % (labels.get(campaign.platform, ""), campaign.name or "")

    def action_view_spend(self):
        return {"type": "ir.actions.act_window", "name": self.env._("Ad Spend"), "res_model": "wahy.mi.spend",
                "view_mode": "list,pivot,graph", "domain": [("campaign_id", "in", self.ids)]}

    def action_view_journeys(self):
        return {"type": "ir.actions.act_window", "name": self.env._("Customers from this Campaign"),
                "res_model": "wahy.mi.journey", "view_mode": "list,pivot,graph",
                "domain": ["|", ("first_campaign_id", "in", self.ids), ("last_campaign_id", "in", self.ids)]}

    @api.model
    def _upsert_structure(self, account, structure):
        """Create or update campaigns, ad sets and ads from a platform structure read."""
        Adset, Ad = self.env["wahy.mi.adset"], self.env["wahy.mi.ad"]
        campaigns = {c.external_id: c for c in self.with_context(active_test=False).search([("account_id", "=", account.id)])}
        for item in structure.get("campaigns", []):
            values = {"name": item.get("name") or item["id"], "status": item.get("status"),
                      "objective": item.get("objective")}
            campaign = campaigns.get(str(item["id"]))
            if campaign:
                changed = {k: v for k, v in values.items() if v not in (None, False, "") and campaign[k] != v}
                if changed:
                    campaign.write(changed)
            else:
                campaigns[str(item["id"])] = self.create({**values, "external_id": str(item["id"]), "account_id": account.id})
        adsets = {a.external_id: a for a in Adset.search([("campaign_id.account_id", "=", account.id)])}
        for item in structure.get("adsets", []):
            campaign = campaigns.get(str(item.get("campaign_id")))
            if not campaign:
                continue
            values = {"name": item.get("name") or item["id"], "status": item.get("status"),
                      "targeting_summary": item.get("targeting_summary"), "campaign_id": campaign.id}
            adset = adsets.get(str(item["id"]))
            if adset:
                changed = {k: v for k, v in values.items()
                           if v not in (None, False, "") and (adset[k].id if k == "campaign_id" else adset[k]) != v}
                if changed:
                    adset.write(changed)
            else:
                adsets[str(item["id"])] = Adset.create({**values, "external_id": str(item["id"])})
        ads = {a.external_id: a for a in Ad.search([("account_id", "=", account.id)])}
        for item in structure.get("ads", []):
            adset = adsets.get(str(item.get("adset_id")))
            campaign = adset.campaign_id if adset else campaigns.get(str(item.get("campaign_id")))
            if not campaign:
                continue
            values = {"name": item.get("name") or item["id"], "status": item.get("status"),
                      "creative_name": item.get("creative_name"), "creative_body": item.get("creative_body"),
                      "adset_id": adset.id if adset else False, "campaign_id": campaign.id}
            ad = ads.get(str(item["id"]))
            if ad:
                current = {k: (ad[k].id if k in ("adset_id", "campaign_id") else ad[k]) for k in values}
                changed = {k: v for k, v in values.items() if v not in (None, False, "") and current[k] != v}
                if changed:
                    ad.write(changed)
            else:
                ads[str(item["id"])] = Ad.create({**values, "external_id": str(item["id"])})
        return campaigns, adsets, ads


class WahyAdSet(models.Model):
    _name = "wahy.mi.adset"
    _description = "Ad Set / Ad Group"
    _order = "campaign_id, name"

    name = fields.Char(required=True)
    external_id = fields.Char(string="Ad Set ID", required=True, index=True)
    campaign_id = fields.Many2one("wahy.mi.campaign", required=True, ondelete="cascade", index=True)
    account_id = fields.Many2one(related="campaign_id.account_id", store=True, index=True)
    platform = fields.Selection(related="campaign_id.platform", store=True)
    status = fields.Char()
    targeting_summary = fields.Text(string="Targeting (as reported by the platform)")

    _campaign_external_unique = models.Constraint("UNIQUE(campaign_id, external_id)", "This ad set already exists.")


class WahyAd(models.Model):
    _name = "wahy.mi.ad"
    _description = "Ad"
    _order = "campaign_id, name"

    name = fields.Char(required=True)
    external_id = fields.Char(string="Ad ID", required=True, index=True)
    adset_id = fields.Many2one("wahy.mi.adset", ondelete="cascade", index=True)
    campaign_id = fields.Many2one("wahy.mi.campaign", required=True, ondelete="cascade", index=True)
    account_id = fields.Many2one(related="campaign_id.account_id", store=True, index=True)
    platform = fields.Selection(related="campaign_id.platform", store=True)
    status = fields.Char()
    creative_name = fields.Char(string="Creative")
    creative_body = fields.Text(string="Ad Text")
    utm_content = fields.Char(string="UTM Content Value", index=True)

    _campaign_external_unique = models.Constraint("UNIQUE(campaign_id, external_id)", "This ad already exists.")
