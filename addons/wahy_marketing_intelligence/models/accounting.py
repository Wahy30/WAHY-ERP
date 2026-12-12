from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .common import PLATFORMS

PLAN_XMLIDS = {
    "platform": ("analytic_plan_platform", "Ad Platform"),
    "campaign": ("analytic_plan_campaign", "Ad Campaign"),
    "country": ("analytic_plan_market", "Market (Country)"),
    "program": ("analytic_plan_program", "Program"),
}


class WahyAnalyticHelper(models.AbstractModel):
    _name = "wahy.mi.analytic"
    _description = "Marketing Cost Centers"

    @api.model
    def _plan(self, kind):
        xmlid, name = PLAN_XMLIDS[kind]
        plan = self.env.ref("wahy_marketing_intelligence.%s" % xmlid, raise_if_not_found=False)
        if not plan:
            plan = self.env["account.analytic.plan"].sudo().create({"name": name})
            self.env["ir.model.data"].sudo().create({"module": "wahy_marketing_intelligence", "name": xmlid,
                                                     "model": plan._name, "res_id": plan.id, "noupdate": True})
        return plan

    @api.model
    def _account(self, kind, name, code):
        plan = self._plan(kind)
        Account = self.env["account.analytic.account"].sudo()
        account = Account.with_context(active_test=False).search([("plan_id", "=", plan.id), ("code", "=", code)], limit=1)
        return account or Account.create({"name": name, "code": code, "plan_id": plan.id})

    @api.model
    def distribution_for(self, campaign, country=None):
        """One cost center per platform, campaign, market and program, combined at 100%."""
        ids = [self._account("platform", dict(PLATFORMS)[campaign.platform], "MI-PLATFORM-%s" % campaign.platform).id]
        if not campaign.analytic_account_id:
            campaign.sudo().analytic_account_id = self._account(
                "campaign", campaign.display_name, "MI-CAMPAIGN-%s" % campaign.id)
        ids.append(campaign.analytic_account_id.id)
        if country:
            ids.append(self._account("country", country.name, "MI-COUNTRY-%s" % country.code).id)
        if campaign.subject_id:
            ids.append(self._account("program", campaign.subject_id.name, "MI-PROGRAM-%s" % campaign.subject_id.id).id)
        return {",".join(str(i) for i in ids): 100.0}


class WahyAccountingPeriod(models.Model):
    """Monthly check of one ad account: spend imported from the platform against vendor
    bills and payments. Imported spend is never treated as an approved invoice; bills are
    created as drafts and posted only by an accountant in Odoo Accounting."""
    _name = "wahy.mi.accounting.period"
    _description = "Ad Spend Accounting Check"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "month desc, account_id"

    account_id = fields.Many2one("wahy.mi.ad.account", required=True, ondelete="restrict", index=True)
    platform = fields.Selection(related="account_id.platform", store=True)
    month = fields.Date(required=True, index=True, help="First day of the month.")
    company_id = fields.Many2one(related="account_id.company_id", store=True)
    currency_id = fields.Many2one(related="account_id.currency_id", string="Ad Account Currency")
    company_currency_id = fields.Many2one(related="company_id.currency_id")
    spend_total = fields.Monetary(compute="_compute_totals", currency_field="currency_id", string="Imported Spend")
    spend_company = fields.Monetary(compute="_compute_totals", currency_field="company_currency_id",
                                    string="Imported Spend (Company Currency)")
    unbilled_spend = fields.Monetary(compute="_compute_totals", currency_field="currency_id")
    bill_ids = fields.Many2many("account.move", string="Vendor Bills",
                                domain="[('move_type', 'in', ('in_invoice', 'in_refund'))]")
    billed_total = fields.Monetary(compute="_compute_totals", currency_field="currency_id", string="Billed (Untaxed)")
    billed_tax = fields.Monetary(compute="_compute_totals", currency_field="currency_id", string="Taxes and Fees")
    paid_total = fields.Monetary(compute="_compute_totals", currency_field="currency_id", string="Paid")
    billed_company = fields.Monetary(compute="_compute_totals", currency_field="company_currency_id",
                                     string="Billed (Company Currency)")
    exchange_difference = fields.Monetary(compute="_compute_totals", currency_field="company_currency_id",
                                          help="Billed amount at the bill's rate minus spend at each day's rate.")
    difference = fields.Monetary(compute="_compute_difference", currency_field="currency_id",
                                 string="Spend minus Billed", store=True)
    difference_abs = fields.Monetary(compute="_compute_difference", currency_field="currency_id", store=True)
    prepaid_balance_note = fields.Char(string="Prepaid Credit Note",
                                       help="Ad credit bought in advance and still unused, as noted by the accountant.")
    state = fields.Selection([("open", "Open"), ("reviewed", "Reviewed"), ("approved", "Approved by Accountant")],
                             default="open", required=True, tracking=True)
    approved_by = fields.Many2one("res.users", readonly=True, tracking=True)
    approved_on = fields.Datetime(readonly=True, tracking=True)
    note = fields.Text()

    _account_month_unique = models.Constraint("UNIQUE(account_id, month)", "This month already has a check.")

    @api.depends("account_id", "month", "bill_ids.state", "bill_ids.amount_untaxed")
    def _compute_difference(self):
        """Stored so alerts can search it; refreshed when bills change or the check is reopened."""
        for period in self:
            period._compute_totals()
            difference = period.spend_total - period.billed_total
            period.difference = difference
            period.difference_abs = abs(difference)

    def _compute_totals(self):
        Spend = self.env["wahy.mi.spend"].sudo()
        for period in self:
            if not period.month or not period.account_id:
                period.update({f: 0.0 for f in ("spend_total", "spend_company", "unbilled_spend", "billed_total",
                                                "billed_tax", "paid_total", "billed_company", "exchange_difference")})
                continue
            rows = Spend.search(period._spend_domain())
            period.spend_total = sum(rows.mapped("spend"))
            period.spend_company = sum(rows.mapped("spend_company"))
            period.unbilled_spend = sum(rows.filtered(lambda r: not r.bill_line_id).mapped("spend"))
            bills = period.bill_ids.filtered(lambda b: b.state == "posted")
            sign = lambda b: -1 if b.move_type == "in_refund" else 1
            period.billed_total = sum(sign(b) * b.amount_untaxed for b in bills)
            period.billed_tax = sum(sign(b) * b.amount_tax for b in bills)
            period.paid_total = sum(sign(b) * (b.amount_total - b.amount_residual) for b in bills)
            period.billed_company = sum(-b.amount_untaxed_signed for b in bills)
            period.exchange_difference = period.billed_company - period.spend_company if bills else 0.0

    def _spend_domain(self):
        self.ensure_one()
        return [("account_id", "=", self.account_id.id), ("date", ">=", self.month),
                ("date", "<=", fields.Date.end_of(self.month, "month")), ("is_stale", "=", False)]

    @api.depends("account_id", "month")
    def _compute_display_name(self):
        for period in self:
            period.display_name = "%s • %s" % (period.account_id.name or "", period.month.strftime("%Y-%m") if period.month else "")

    @api.model
    def _ensure_periods(self, months=3):
        """Create checks for recent months that have spend."""
        groups = self.env["wahy.mi.spend"].sudo()._read_group([("is_stale", "=", False)], ["account_id", "date:month"], [])
        existing = {(p.account_id.id, p.month) for p in self.search([])}
        for account, month in groups:
            month = month.replace(day=1)
            if (account.id, month) not in existing:
                self.create({"account_id": account.id, "month": month})

    def action_refresh_bills(self):
        """Suggest posted vendor bills from the account's vendor dated in this month."""
        for period in self:
            if not period.account_id.vendor_partner_id:
                continue
            bills = self.env["account.move"].search([
                ("move_type", "in", ("in_invoice", "in_refund")), ("state", "!=", "cancel"),
                ("commercial_partner_id", "=", period.account_id.vendor_partner_id.commercial_partner_id.id),
                ("invoice_date", ">=", period.month), ("invoice_date", "<=", fields.Date.end_of(period.month, "month")),
            ])
            period.bill_ids = [fields.Command.link(bill.id) for bill in bills]

    def action_create_draft_bill(self):
        self.ensure_one()
        self.check_access("write")
        account = self.account_id
        if not account.vendor_partner_id or not account.expense_account_id:
            raise UserError(_("Set the billing vendor and the advertising expense account on the ad account first."))
        rows = self.env["wahy.mi.spend"].sudo().search(self._spend_domain() + [("bill_line_id", "=", False)])
        if not rows:
            raise UserError(_("All spend for this month is already on a vendor bill."))
        groups = defaultdict(lambda: self.env["wahy.mi.spend"])
        for row in rows:
            groups[(row.campaign_id, row.country_id)] |= row
        Analytic = self.env["wahy.mi.analytic"]
        lines, line_rows = [], []
        for (campaign, country), group in groups.items():
            label = _("%(campaign)s • %(country)s • %(month)s", campaign=campaign.name if campaign else _("No campaign"),
                      country=country.name if country else _("All countries"), month=self.month.strftime("%Y-%m"))
            values = {"name": label, "quantity": 1, "price_unit": round(sum(group.mapped("spend")), 2),
                      "account_id": account.expense_account_id.id, "tax_ids": [fields.Command.clear()]}
            if campaign:
                values["analytic_distribution"] = Analytic.distribution_for(campaign, country)
            lines.append(fields.Command.create(values))
            line_rows.append(group)
        bill = self.env["account.move"].with_company(account.company_id).create({
            "move_type": "in_invoice", "partner_id": account.vendor_partner_id.id,
            "currency_id": account.currency_id.id, "invoice_date": fields.Date.end_of(self.month, "month"),
            "ref": _("Ad spend %(account)s %(month)s", account=account.name, month=self.month.strftime("%Y-%m")),
            "narration": _("Draft created from imported ad spend. Check it against the platform's invoice, add "
                           "taxes if any, then post it."),
            "invoice_line_ids": lines,
        })
        product_lines = bill.invoice_line_ids.filtered(lambda l: l.display_type == "product")
        for line, group in zip(product_lines, line_rows, strict=True):
            group.write({"bill_line_id": line.id})
        self.bill_ids = [fields.Command.link(bill.id)]
        self.message_post(body=_("Draft vendor bill created for review. Nothing was posted."))
        return {"type": "ir.actions.act_window", "res_model": "account.move", "res_id": bill.id, "view_mode": "form"}

    def action_recheck(self):
        self._compute_difference()

    def action_mark_reviewed(self):
        self._compute_difference()
        self.write({"state": "reviewed"})

    def action_approve(self):
        if not (self.env.user.has_group("wahy_marketing_intelligence.group_mi_accountant")
                or self.env.user.has_group("base.group_system")):
            raise UserError(_("Only an accountant can approve the monthly ad spend check."))
        self.write({"state": "approved", "approved_by": self.env.user.id, "approved_on": fields.Datetime.now()})

    def action_reopen(self):
        self.write({"state": "open", "approved_by": False, "approved_on": False})

    def action_view_spend(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.display_name, "res_model": "wahy.mi.spend",
                "view_mode": "list,pivot", "domain": self._spend_domain()}
