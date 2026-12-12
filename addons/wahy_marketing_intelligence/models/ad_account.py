import logging
import os
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..services import CONNECTORS, AdPlatformError
from .common import PLATFORMS, get_param

_logger = logging.getLogger(__name__)

SECRET_FIELDS = ("access_token", "refresh_token", "client_id", "client_secret", "developer_token")
SECRET_GROUP = "base.group_system"


class WahyAdAccount(models.Model):
    _name = "wahy.mi.ad.account"
    _description = "Advertising Account"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "platform, name"

    name = fields.Char(required=True, tracking=True)
    platform = fields.Selection(PLATFORMS, required=True, tracking=True, index=True)
    external_id = fields.Char(string="Account ID on the Platform", required=True, tracking=True,
                              help="Meta: act_123 or 123. Google Ads: customer ID such as 123-456-7890. "
                                   "TikTok: advertiser ID. Snapchat: ad account ID.")
    active = fields.Boolean(default=True, tracking=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one("res.currency", string="Account Currency", required=True,
                                  default=lambda self: self.env.company.currency_id, tracking=True)
    timezone = fields.Char(string="Account Time Zone", default="UTC", tracking=True,
                           help="Platforms report each day in the ad account's own time zone. "
                                "Spend dates are kept as the platform reports them.")
    connection_mode = fields.Selection([("api", "Direct connection (API)"), ("file", "File import only (CSV / Excel)")],
                                       default="file", required=True, tracking=True)
    sync_enabled = fields.Boolean(string="Include in Scheduled Sync", default=True, tracking=True)
    lookback_days = fields.Integer(string="Days Re-read Each Sync", default=0,
                                   help="Platforms keep correcting recent days. Each sync re-reads this many days. "
                                        "Zero uses the general setting (28 days).")
    google_granularity = fields.Selection([("ad", "Per ad (no country)"), ("geo", "Per ad group and country")],
                                          default="ad", string="Google Ads Detail")
    login_customer_id = fields.Char(string="Manager Account ID (Google)",
                                    help="Only when the account is reached through a Google Ads manager account.")
    conversion_actions = fields.Char(string="Meta Conversion Events",
                                     help="Comma-separated Meta action types counted as platform conversions.")

    # Secrets: readable only by system administrators, never tracked or logged.
    access_token = fields.Char(groups=SECRET_GROUP, copy=False)
    refresh_token = fields.Char(groups=SECRET_GROUP, copy=False)
    client_id = fields.Char(string="OAuth Client ID", groups=SECRET_GROUP, copy=False)
    client_secret = fields.Char(string="OAuth Client Secret", groups=SECRET_GROUP, copy=False)
    developer_token = fields.Char(string="Google Developer Token", groups=SECRET_GROUP, copy=False)
    has_credentials = fields.Boolean(compute="_compute_has_credentials", string="Credentials Saved")
    token_expires_on = fields.Date(string="Token Expires On", tracking=True)

    connection_state = fields.Selection([
        ("not_connected", "Not Connected"), ("ok", "Connected"), ("expired", "Connection Expired"),
        ("permission", "Missing Permission"), ("error", "Error"),
    ], default="not_connected", readonly=True, tracking=True, copy=False)
    last_sync_at = fields.Datetime(readonly=True, copy=False)
    last_success_at = fields.Datetime(readonly=True, copy=False)
    last_error = fields.Text(readonly=True, copy=False)
    synced_until = fields.Date(readonly=True, copy=False)

    vendor_partner_id = fields.Many2one("res.partner", string="Billing Vendor",
                                        help="Who invoices this ad account (for example Meta Platforms Ireland).")
    expense_account_id = fields.Many2one("account.account", string="Advertising Expense Account",
                                         domain="[('account_type', 'in', ('expense', 'expense_direct_cost'))]",
                                         check_company=True)
    prepaid_account_id = fields.Many2one("account.account", string="Prepaid Ad Credit Account",
                                         domain="[('account_type', 'in', ('asset_prepayments', 'asset_current'))]",
                                         check_company=True)

    campaign_ids = fields.One2many("wahy.mi.campaign", "account_id")
    campaign_count = fields.Integer(compute="_compute_counts")
    spend_total = fields.Monetary(compute="_compute_counts", currency_field="currency_id", string="Spend (Last 30 Days)")

    _platform_external_unique = models.Constraint(
        "UNIQUE(platform, external_id, company_id)", "This advertising account is already registered.")

    def _compute_has_credentials(self):
        for account in self:
            values = account.sudo().read(list(SECRET_FIELDS))[0]
            account.has_credentials = any(values.get(field) for field in SECRET_FIELDS) or bool(
                os.environ.get(account._env_prefix() + "ACCESS_TOKEN") or os.environ.get(account._env_prefix() + "REFRESH_TOKEN"))

    def _compute_counts(self):
        since = fields.Date.context_today(self) - timedelta(days=30)
        spend = self.env["wahy.mi.spend"]
        for account in self:
            account.campaign_count = len(account.campaign_ids)
            groups = spend._read_group([("account_id", "=", account.id), ("date", ">=", since)], [], ["spend:sum"])
            account.spend_total = groups[0][0] if groups else 0.0

    def _env_prefix(self):
        """Secrets may also come from the server environment, for example
        WAHY_MI_META_ACCESS_TOKEN or WAHY_MI_META_<ACCOUNT ID>_ACCESS_TOKEN."""
        return "WAHY_MI_%s_" % (self.platform or "").upper()

    def _connector_config(self):
        self.ensure_one()
        secrets = self.sudo().read(list(SECRET_FIELDS))[0]
        clean_id = "".join(ch for ch in (self.external_id or "") if ch.isalnum()).upper()
        config = {}
        for field in SECRET_FIELDS:
            config[field] = (secrets.get(field) or os.environ.get("%s%s_%s" % (self._env_prefix(), clean_id, field.upper()))
                             or os.environ.get(self._env_prefix() + field.upper()))
        config.update({
            "account_external_id": self.external_id, "currency": self.currency_id.name, "timezone": self.timezone,
            "login_customer_id": self.login_customer_id, "google_granularity": self.google_granularity,
            "api_version": get_param(self.env, "meta_api_version") if self.platform == "meta"
            else get_param(self.env, "google_api_version") if self.platform == "google" else None,
        })
        if self.conversion_actions:
            config["conversion_actions"] = [item.strip() for item in self.conversion_actions.split(",") if item.strip()]
        return config

    def _connector(self, session=None):
        self.ensure_one()
        connector_class = CONNECTORS.get(self.platform)
        if not connector_class or self.connection_mode != "api":
            raise UserError(_("This account is set to file import only. Use Import Spend File."))
        return connector_class(self._connector_config(), session=session)

    # -- actions ------------------------------------------------------------
    def action_test_connection(self):
        self.ensure_one()
        self.check_access("write")
        try:
            info = self._connector().check_connection()
        except AdPlatformError as exc:
            self.sudo()._record_failure(exc)
            raise UserError(_("The platform refused the connection: %s", exc)) from None
        values = {"connection_state": "ok", "last_error": False}
        currency = self.env["res.currency"].with_context(active_test=False).search([("name", "=", info.get("currency"))], limit=1)
        if currency and currency != self.currency_id and not self.env["wahy.mi.spend"].search_count([("account_id", "=", self.id)], limit=1):
            values["currency_id"] = currency.id
        if info.get("timezone"):
            values["timezone"] = info["timezone"]
        self.sudo().write(values)
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "success", "sticky": False,
            "message": _("Connected to %(name)s (%(currency)s, %(tz)s). Nothing was changed on the platform.",
                         name=info.get("name") or self.external_id, currency=info.get("currency") or "-",
                         tz=info.get("timezone") or "-"),
        }}

    def action_sync_now(self):
        self.check_access("write")
        results = self.sudo()._sync(manual=True)
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "type": "info", "sticky": True, "message": "\n".join(results)}}

    def action_open_import(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "wahy.mi.import.wizard", "view_mode": "form",
                "target": "new", "context": {"default_account_id": self.id, "default_platform": self.platform}}

    def action_open_history_sync(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "wahy.mi.sync.wizard", "view_mode": "form",
                "target": "new", "context": {"default_account_ids": self.ids}}

    def action_view_spend(self):
        return {"type": "ir.actions.act_window", "name": _("Ad Spend"), "res_model": "wahy.mi.spend",
                "view_mode": "list,pivot,graph", "domain": [("account_id", "in", self.ids)]}

    # -- sync engine --------------------------------------------------------
    @api.model
    def _cron_sync(self):
        accounts = self.search([("connection_mode", "=", "api"), ("sync_enabled", "=", True), ("active", "=", True)])
        for account in accounts:
            account._sync()
            self.env.cr.commit()  # keep each account's result even when another fails
        self.env["wahy.mi.alert"]._evaluate_all()

    def _sync(self, date_from=None, date_to=None, manual=False, session=None):
        messages = []
        for account in self:
            today = fields.Date.context_today(account.with_context(tz=account.timezone if account.timezone else "UTC"))
            lookback = account.lookback_days or get_param(self.env, "lookback_days")
            if not date_from:
                start = (account.synced_until - timedelta(days=lookback)) if account.synced_until else \
                    today - timedelta(days=get_param(self.env, "history_days"))
            else:
                start = fields.Date.to_date(date_from)
            end = fields.Date.to_date(date_to) if date_to else today
            batch = self.env["wahy.mi.import.batch"].create({
                "account_id": account.id, "source": "api", "date_from": start, "date_to": end,
                "name": _("%(platform)s sync %(start)s to %(end)s", platform=account.platform, start=start, end=end),
            })
            try:
                connector = account._connector(session=session)
                structure = connector.fetch_structure()
                self.env["wahy.mi.campaign"]._upsert_structure(account, structure)
                rows = list(connector.fetch_insights(start, end))
                stats = self.env["wahy.mi.spend"]._upsert_rows(account, rows, batch, replace_range=(start, end))
            except AdPlatformError as exc:
                account._record_failure(exc)
                batch.write({"state": "failed", "log": str(exc)})
                messages.append(_("%(account)s: failed (%(error)s)", account=account.name, error=exc))
                continue
            except UserError as exc:
                batch.write({"state": "failed", "log": str(exc)})
                messages.append("%s: %s" % (account.name, exc))
                continue
            batch.write({"state": "done", **stats})
            account.write({
                "connection_state": "ok", "last_sync_at": fields.Datetime.now(),
                "last_success_at": fields.Datetime.now(), "last_error": False,
                "synced_until": max(end, account.synced_until or end),
            })
            messages.append(_("%(account)s: %(created)s new rows, %(updated)s updated, %(skipped)s unchanged.",
                              account=account.name, created=stats["rows_created"], updated=stats["rows_updated"],
                              skipped=stats["rows_skipped"]))
        return messages

    def _record_failure(self, error):
        state = {"auth": "expired", "permission": "permission"}.get(getattr(error, "kind", ""), "error")
        self.write({"connection_state": state, "last_sync_at": fields.Datetime.now(), "last_error": str(error)[:2000]})
        _logger.warning("Ad account %s sync failed: %s", self.id, getattr(error, "kind", "error"))
