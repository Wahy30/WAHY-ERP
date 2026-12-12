from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from .common import CLICK_ID_PLATFORM, EVIDENCE, EVIDENCE_RANK, PLATFORMS, TOUCH_PLATFORMS, UTM_SOURCE_PLATFORM, get_param

CLICK_ID_TYPES = [(key, key) for key in CLICK_ID_PLATFORM]
SOURCE_TYPES = [
    ("respondio", "WhatsApp / Respond.io referral"),
    ("website", "Website form"),
    ("lead_form", "Platform lead form"),
    ("manual", "Entered by staff"),
    ("file", "Leads file"),
]


class WahyTouchpoint(models.Model):
    _name = "wahy.mi.touchpoint"
    _description = "Marketing Touchpoint"
    _order = "occurred_at desc, id desc"

    family_id = fields.Many2one("wahy.family", string="Customer", required=True, ondelete="cascade", index=True)
    owner_id = fields.Many2one(related="family_id.owner_id", store=True, string="Sales Owner")
    occurred_at = fields.Datetime(required=True, default=fields.Datetime.now, index=True)
    source_type = fields.Selection(SOURCE_TYPES, required=True, default="manual")
    platform = fields.Selection(TOUCH_PLATFORMS, compute="_compute_resolution", store=True, readonly=False,
                                index=True, precompute=True)
    utm_source = fields.Char(string="UTM Source")
    utm_medium = fields.Char(string="UTM Medium")
    utm_campaign = fields.Char(string="UTM Campaign")
    utm_content = fields.Char(string="UTM Content")
    utm_term = fields.Char(string="UTM Term")
    ext_campaign_id = fields.Char(string="Campaign ID (from link)")
    ext_adset_id = fields.Char(string="Ad Set ID (from link)")
    ext_ad_id = fields.Char(string="Ad ID (from link)")
    click_id_type = fields.Selection(CLICK_ID_TYPES)
    click_id = fields.Char(string="Click ID", groups="base.group_system,wahy_marketing_intelligence.group_mi_marketing_manager")
    referral_headline = fields.Char(string="Ad Headline (Referral)")
    landing_page = fields.Char()
    campaign_id = fields.Many2one("wahy.mi.campaign", compute="_compute_resolution", store=True, readonly=False,
                                  precompute=True, ondelete="set null", index=True)
    adset_id = fields.Many2one("wahy.mi.adset", compute="_compute_resolution", store=True, readonly=False,
                               precompute=True, ondelete="set null")
    ad_id = fields.Many2one("wahy.mi.ad", compute="_compute_resolution", store=True, readonly=False,
                            precompute=True, ondelete="set null")
    evidence = fields.Selection(EVIDENCE, compute="_compute_resolution", store=True, precompute=True, index=True,
                                help="How sure Wahy is about the source: an exact ad id, a campaign, the platform only, "
                                     "or nothing.")
    note = fields.Char()

    @api.depends("utm_source", "utm_campaign", "utm_content", "ext_campaign_id", "ext_adset_id", "ext_ad_id",
                 "click_id_type")
    def _compute_resolution(self):
        Ad, Adset, Campaign = self.env["wahy.mi.ad"].sudo(), self.env["wahy.mi.adset"].sudo(), self.env["wahy.mi.campaign"].sudo()
        for touch in self:
            ad = adset = campaign = False
            if touch.ext_ad_id:
                ad = Ad.search([("external_id", "=", touch.ext_ad_id.strip())], limit=1)
            if not ad and touch.utm_content:
                ad = Ad.search(["|", ("utm_content", "=", touch.utm_content.strip()),
                                ("external_id", "=", touch.utm_content.strip())], limit=1)
            if touch.ext_adset_id:
                adset = Adset.search([("external_id", "=", touch.ext_adset_id.strip())], limit=1)
            if touch.ext_campaign_id:
                campaign = Campaign.search([("external_id", "=", touch.ext_campaign_id.strip())], limit=1)
            if not campaign and touch.utm_campaign:
                value = touch.utm_campaign.strip()
                campaign = Campaign.search(["|", "|", ("utm_name", "=ilike", value), ("external_id", "=", value),
                                            ("name", "=ilike", value)], limit=2)
                campaign = campaign if len(campaign) == 1 else False
            if ad:
                adset, campaign = ad.adset_id or adset, ad.campaign_id
            elif adset:
                campaign = adset.campaign_id
            platform = campaign.platform if campaign else False
            if not platform and touch.click_id_type:
                platform = CLICK_ID_PLATFORM.get(touch.click_id_type)
            if not platform and touch.utm_source:
                platform = UTM_SOURCE_PLATFORM.get(touch.utm_source.strip().lower())
            touch.ad_id, touch.adset_id, touch.campaign_id = ad, adset, campaign
            touch.platform = platform or touch.platform or "unknown"
            touch.evidence = "ad" if ad else "campaign" if campaign else "platform" if platform else "none"

    @api.model_create_multi
    def create(self, vals_list):
        touches = super().create(vals_list)
        touches.family_id._mi_recompute_attribution()
        return touches

    def write(self, vals):
        families = self.family_id
        result = super().write(vals)
        (families | self.family_id)._mi_recompute_attribution()
        return result

    def unlink(self):
        families = self.family_id
        result = super().unlink()
        families.exists()._mi_recompute_attribution()
        return result

    @api.model
    def _from_params(self, family, params, source_type, occurred_at=None):
        """Create a touchpoint from link or referral parameters. Unknown keys are ignored."""
        params = {str(k).lower(): (str(v).strip()[:255] if v not in (None, "") else False) for k, v in (params or {}).items()}
        click_type = next((key for key in CLICK_ID_PLATFORM if params.get(key)), False)
        values = {
            "family_id": family.id, "source_type": source_type,
            "occurred_at": occurred_at or fields.Datetime.now(),
            "utm_source": params.get("utm_source"), "utm_medium": params.get("utm_medium"),
            "utm_campaign": params.get("utm_campaign"), "utm_content": params.get("utm_content"),
            "utm_term": params.get("utm_term"),
            "ext_campaign_id": params.get("campaign_id") or params.get("utm_id"),
            "ext_adset_id": params.get("adset_id") or params.get("ad_group_id"),
            "ext_ad_id": params.get("ad_id") or params.get("source_id"),
            "click_id_type": click_type, "click_id": params.get(click_type) if click_type else False,
            "referral_headline": params.get("headline"), "landing_page": params.get("landing_page") or params.get("source_url"),
        }
        if not any(values[k] for k in ("utm_source", "utm_campaign", "ext_campaign_id", "ext_ad_id", "click_id_type")):
            return self.browse()
        return self.sudo().create(values)


class WahyAttribution(models.Model):
    _name = "wahy.mi.attribution"
    _description = "Customer Attribution"
    _order = "family_id, model"

    family_id = fields.Many2one("wahy.family", string="Customer", required=True, ondelete="cascade", index=True)
    owner_id = fields.Many2one(related="family_id.owner_id", store=True, string="Sales Owner")
    model = fields.Selection([("first", "First touch"), ("last", "Last touch")], required=True, index=True)
    status = fields.Selection([("attributed", "Attributed"), ("unknown", "Unknown source")], required=True, index=True)
    touchpoint_id = fields.Many2one("wahy.mi.touchpoint", ondelete="set null")
    platform = fields.Selection(TOUCH_PLATFORMS, index=True)
    account_id = fields.Many2one("wahy.mi.ad.account", ondelete="set null", index=True)
    campaign_id = fields.Many2one("wahy.mi.campaign", ondelete="set null", index=True)
    adset_id = fields.Many2one("wahy.mi.adset", ondelete="set null")
    ad_id = fields.Many2one("wahy.mi.ad", ondelete="set null", index=True)
    evidence = fields.Selection(EVIDENCE)
    window_days = fields.Integer()

    _family_model_unique = models.Constraint("UNIQUE(family_id, model)", "Only one attribution per customer and model.")


class WahyFamily(models.Model):
    _inherit = "wahy.family"

    mi_touchpoint_ids = fields.One2many("wahy.mi.touchpoint", "family_id", string="Marketing Touchpoints")
    mi_attribution_ids = fields.One2many("wahy.mi.attribution", "family_id", string="Attribution")
    mi_source_label = fields.Char(compute="_compute_mi_source", string="Ad Source")
    mi_touch_count = fields.Integer(compute="_compute_mi_source")

    @api.depends("mi_attribution_ids", "mi_touchpoint_ids")
    def _compute_mi_source(self):
        model = get_param(self.env, "attribution_model")
        for family in self:
            attribution = family.sudo().mi_attribution_ids.filtered(lambda a: a.model == model)[:1]
            if attribution.status == "attributed":
                family.mi_source_label = attribution.campaign_id.display_name or dict(TOUCH_PLATFORMS).get(attribution.platform)
            else:
                family.mi_source_label = _("Unknown source")
            family.mi_touch_count = len(family.mi_touchpoint_ids)

    def _mi_first_contact(self):
        """First contact: the earliest of the customer record, a conversation or a touchpoint."""
        self.ensure_one()
        moments = [self.create_date]
        conversation = self.env["wahy.conversation"].sudo().search([("family_id", "=", self.id)], order="occurred_at", limit=1)
        if conversation:
            moments.append(conversation.occurred_at)
        if self.sudo().mi_touchpoint_ids:
            moments.append(min(self.sudo().mi_touchpoint_ids.mapped("occurred_at")))
        return min(m for m in moments if m)

    def _mi_conversion_moment(self):
        """First real payment, or the first subscription start, or now."""
        self.ensure_one()
        journey = self.env["wahy.mi.journey"].sudo().search([("family_id", "=", self.id)], limit=1)
        if journey.first_paid_on:
            return fields.Datetime.to_datetime(journey.first_paid_on) + timedelta(days=1)
        if journey.subscribed_on:
            return fields.Datetime.to_datetime(journey.subscribed_on) + timedelta(days=1)
        return fields.Datetime.now()

    def _mi_recompute_attribution(self):
        if not self:
            return
        window = get_param(self.env, "attribution_window")
        minimum = EVIDENCE_RANK.get(get_param(self.env, "min_evidence"), 2)
        Attribution = self.env["wahy.mi.attribution"].sudo()
        existing = {(a.family_id.id, a.model): a for a in Attribution.search([("family_id", "in", self.ids)])}
        self.env["wahy.mi.journey"].flush_model()
        for family in self.sudo():
            first_contact = family._mi_first_contact()
            start, end = first_contact - timedelta(days=window), family._mi_conversion_moment()
            touches = family.mi_touchpoint_ids.filtered(
                lambda t: start <= t.occurred_at <= end and EVIDENCE_RANK.get(t.evidence, 0) >= minimum
            ).sorted(lambda t: (t.occurred_at, t.id))
            for model, touch in (("first", touches[:1]), ("last", touches[-1:])):
                values = {
                    "status": "attributed" if touch else "unknown", "touchpoint_id": touch.id,
                    "platform": touch.platform if touch else "unknown",
                    "account_id": touch.campaign_id.account_id.id if touch else False,
                    "campaign_id": touch.campaign_id.id if touch else False,
                    "adset_id": touch.adset_id.id if touch else False,
                    "ad_id": touch.ad_id.id if touch else False,
                    "evidence": touch.evidence if touch else "none", "window_days": window,
                }
                record = existing.get((family.id, model))
                if record:
                    record.write(values)
                else:
                    Attribution.create({**values, "family_id": family.id, "model": model})

    @api.model
    def _mi_recompute_all(self):
        families = self.with_context(active_test=False).search([])
        for start in range(0, len(families), 500):
            families[start:start + 500]._mi_recompute_attribution()

    @api.model_create_multi
    def create(self, vals_list):
        families = super().create(vals_list)
        families._mi_recompute_attribution()
        return families

    def action_mi_add_touchpoint(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "wahy.mi.touchpoint", "view_mode": "form",
                "target": "new", "context": {"default_family_id": self.id, "default_source_type": "manual"}}

    def action_mi_view_journey(self):
        self.ensure_one()
        journey = self.env["wahy.mi.journey"].search([("family_id", "=", self.id)], limit=1)
        return {"type": "ir.actions.act_window", "res_model": "wahy.mi.journey", "res_id": journey.id,
                "view_mode": "form"}
