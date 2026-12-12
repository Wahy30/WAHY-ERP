from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import PLATFORMS, safe_div

COMPARED = ("spend", "impressions", "reach", "clicks", "messages", "leads", "platform_conversions")


class WahyAdSpend(models.Model):
    _name = "wahy.mi.spend"
    _description = "Daily Ad Spend"
    _order = "date desc, id desc"
    _rec_name = "date"

    date = fields.Date(required=True, index=True, help="Day in the ad account's own time zone.")
    account_id = fields.Many2one("wahy.mi.ad.account", required=True, ondelete="restrict", index=True)
    platform = fields.Selection(related="account_id.platform", store=True, index=True)
    company_id = fields.Many2one(related="account_id.company_id", store=True, index=True)
    campaign_id = fields.Many2one("wahy.mi.campaign", ondelete="restrict", index=True)
    adset_id = fields.Many2one("wahy.mi.adset", string="Ad Set", ondelete="set null", index=True)
    ad_id = fields.Many2one("wahy.mi.ad", ondelete="set null", index=True)
    country_id = fields.Many2one("res.country", index=True)
    subject_id = fields.Many2one(related="campaign_id.subject_id", store=True, string="Program")
    currency_id = fields.Many2one("res.currency", required=True)
    company_currency_id = fields.Many2one(related="company_id.currency_id", string="Company Currency")
    spend = fields.Monetary(currency_field="currency_id", aggregator="sum")
    spend_company = fields.Monetary(string="Spend (Company Currency)", currency_field="company_currency_id",
                                    compute="_compute_spend_company", store=True, aggregator="sum")
    impressions = fields.Integer(aggregator="sum")
    reach = fields.Integer(aggregator="sum", help="Daily reach. Reach is not additive across days or ads.")
    clicks = fields.Integer(aggregator="sum")
    messages = fields.Integer(string="Messages Started", aggregator="sum")
    leads = fields.Integer(string="Platform Leads", aggregator="sum")
    platform_conversions = fields.Float(string="Conversions (Reported by Platform)", aggregator="sum",
                                        help="What the platform claims. Wahy's real results come from its own records.")
    cpm = fields.Monetary(compute="_compute_ratios", currency_field="currency_id", string="CPM")
    cpc = fields.Monetary(compute="_compute_ratios", currency_field="currency_id", string="CPC")
    ctr = fields.Float(compute="_compute_ratios", string="CTR %", digits=(6, 2))
    cpl = fields.Monetary(compute="_compute_ratios", currency_field="currency_id", string="CPL (Platform)")
    source = fields.Selection([("api", "Direct connection"), ("file", "CSV / Excel file"), ("manual", "Manual")],
                              required=True, default="manual", index=True)
    batch_id = fields.Many2one("wahy.mi.import.batch", string="Last Import", ondelete="set null", index=True)
    row_key = fields.Char(required=True, index=True, copy=False,
                          help="Day, campaign, ad set, ad and country. Prevents the same row being counted twice.")
    is_stale = fields.Boolean(string="Not in Latest Platform Read", index=True,
                              help="The platform no longer reports this row. It is excluded from the numbers.")
    bill_line_id = fields.Many2one("account.move.line", string="Vendor Bill Line", ondelete="set null", copy=False,
                                   groups="wahy_marketing_intelligence.group_mi_accountant,base.group_system")

    _account_row_unique = models.Constraint("UNIQUE(account_id, row_key)", "This spend row was already imported.")

    @api.depends("spend", "currency_id", "date", "company_id")
    def _compute_spend_company(self):
        for row in self:
            company = row.company_id or self.env.company
            if not row.currency_id or row.currency_id == company.currency_id:
                row.spend_company = row.spend
            else:
                row.spend_company = row.currency_id._convert(row.spend, company.currency_id, company,
                                                             row.date or fields.Date.today())

    @api.depends("spend", "impressions", "clicks", "leads")
    def _compute_ratios(self):
        for row in self:
            row.cpm = (safe_div(row.spend, row.impressions) or 0.0) * 1000
            row.cpc = safe_div(row.spend, row.clicks) or 0.0
            row.ctr = (safe_div(row.clicks, row.impressions) or 0.0) * 100
            row.cpl = safe_div(row.spend, row.leads) or 0.0

    def write(self, vals):
        locked = {"spend", "currency_id", "date", "account_id"}.intersection(vals)
        if locked and not self.env.su and self.sudo().filtered("bill_line_id"):
            raise UserError(_("This spend is already on a vendor bill. Change the bill instead."))
        return super().write(vals)

    def unlink(self):
        if self.sudo().filtered("bill_line_id"):
            raise UserError(_("Spend that is on a vendor bill cannot be deleted."))
        return super().unlink()

    def action_recompute_currency(self):
        self._compute_spend_company()

    @staticmethod
    def _key(row):
        return "|".join(str(part or "") for part in (
            row["date"], row.get("campaign_id"), row.get("adset_id"), row.get("ad_id"), row.get("country_code")))

    @api.model
    def _upsert_rows(self, account, rows, batch, replace_range=None, source="api"):
        """Insert or update normalized rows. Returns counts. Rows with the same key in
        one read are summed (for example two exports of the same day)."""
        campaigns, adsets, ads = self.env["wahy.mi.campaign"]._upsert_structure(account, self._structure_from_rows(rows))
        countries = {c.code: c.id for c in self.env["res.country"].search([])}
        merged = {}
        for row in rows:
            if not row.get("date"):
                continue
            key = self._key(row)
            if key in merged:
                for field in ("spend", "impressions", "reach", "clicks", "messages", "leads", "conversions"):
                    merged[key][field] += row.get(field) or 0
            else:
                merged[key] = dict(row)
        existing = {s.row_key: s for s in self.search([("account_id", "=", account.id), ("row_key", "in", list(merged))])}
        currency = account.currency_id
        created = updated = skipped = 0
        to_create = []
        for key, row in merged.items():
            if row.get("currency") and row["currency"] != currency.name:
                raise UserError(_("The file is in %(file)s but the ad account uses %(account)s.",
                                  file=row["currency"], account=currency.name))
            campaign = campaigns.get(str(row.get("campaign_id"))) if row.get("campaign_id") else False
            values = {
                "date": row["date"], "account_id": account.id, "currency_id": currency.id,
                "campaign_id": campaign.id if campaign else False,
                "adset_id": adsets[str(row["adset_id"])].id if row.get("adset_id") and str(row["adset_id"]) in adsets else False,
                "ad_id": ads[str(row["ad_id"])].id if row.get("ad_id") and str(row["ad_id"]) in ads else False,
                "country_id": countries.get(row.get("country_code") or "", False),
                "spend": round(row.get("spend") or 0.0, 2), "impressions": int(row.get("impressions") or 0),
                "reach": int(row.get("reach") or 0), "clicks": int(row.get("clicks") or 0),
                "messages": int(row.get("messages") or 0), "leads": int(row.get("leads") or 0),
                "platform_conversions": row.get("conversions") or 0.0,
                "source": source, "batch_id": batch.id, "row_key": key, "is_stale": False,
            }
            record = existing.get(key)
            if record:
                if record.is_stale or any(abs((record[f] or 0) - (values[f] or 0)) > 0.0001 for f in COMPARED):
                    if record.sudo().bill_line_id and abs(record.spend - values["spend"]) > 0.0001:
                        # Keep billed amounts; the difference shows up on the accounting check.
                        values.pop("spend")
                    record.sudo().write({k: v for k, v in values.items() if k not in ("row_key", "account_id")})
                    updated += 1
                else:
                    skipped += 1
            else:
                to_create.append(values)
        if to_create:
            self.create(to_create)
            created = len(to_create)
        stale = 0
        if replace_range and source == "api":
            outdated = self.search([
                ("account_id", "=", account.id), ("source", "=", "api"), ("is_stale", "=", False),
                ("date", ">=", replace_range[0]), ("date", "<=", replace_range[1]),
                ("row_key", "not in", list(merged)),
            ])
            outdated.write({"is_stale": True})
            stale = len(outdated)
        return {"rows_created": created, "rows_updated": updated, "rows_skipped": skipped, "rows_stale": stale}

    @api.model
    def _structure_from_rows(self, rows):
        campaigns, adsets, ads = {}, {}, {}
        for row in rows:
            if row.get("campaign_id"):
                campaigns.setdefault(row["campaign_id"], {"id": row["campaign_id"],
                                                          "name": row.get("campaign_name") or row["campaign_id"],
                                                          "status": row.get("campaign_status"),
                                                          "objective": row.get("objective")})
            if row.get("adset_id") and row.get("campaign_id"):
                adsets.setdefault(row["adset_id"], {"id": row["adset_id"], "name": row.get("adset_name") or row["adset_id"],
                                                    "campaign_id": row["campaign_id"]})
            if row.get("ad_id") and row.get("campaign_id"):
                ads.setdefault(row["ad_id"], {"id": row["ad_id"], "name": row.get("ad_name") or row["ad_id"],
                                              "adset_id": row.get("adset_id"), "campaign_id": row["campaign_id"],
                                              "creative_name": row.get("creative_name")})
        # Rows never blank out details already read from the platform.
        return {"campaigns": [c for c in campaigns.values() if c["name"]],
                "adsets": list(adsets.values()), "ads": list(ads.values()), "_from_rows": True}
