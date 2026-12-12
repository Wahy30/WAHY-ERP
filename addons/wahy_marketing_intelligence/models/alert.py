from datetime import timedelta

from odoo import _, api, fields, models

from .common import PLATFORMS, get_param, safe_div

ALERT_TYPES = [
    ("budget_over", "Budget exceeded"),
    ("cac_high", "Student acquisition cost too high"),
    ("roas_low", "Return on ad spend too low"),
    ("conversion_low", "Lead to paid conversion too low"),
    ("spend_no_sales", "Spend without paid subscriptions"),
    ("unknown_source", "Customers without an ad source"),
    ("followup_late", "Late follow-up of new leads"),
    ("accounting_gap", "Accounting difference"),
    ("sync_failed", "Sync failed"),
    ("connection_expired", "Platform connection expired"),
]


class WahyAlertRule(models.Model):
    _name = "wahy.mi.alert.rule"
    _description = "Marketing Alert Rule"
    _order = "alert_type"

    name = fields.Char(required=True, translate=True)
    alert_type = fields.Selection(ALERT_TYPES, required=True)
    active = fields.Boolean(default=True)
    threshold = fields.Float(help="Budget %: usage above it. CAC: amount above it. ROAS: below it. "
                                  "Conversion and unknown share: percent. Spend without sales: amount spent. "
                                  "Follow-up: hours. Accounting: amount of difference.")
    lookback_days = fields.Integer(default=30, help="How many days of data the rule looks at.")
    platform = fields.Selection(PLATFORMS)
    campaign_id = fields.Many2one("wahy.mi.campaign")
    user_ids = fields.Many2many("res.users", string="Notify", domain=[("share", "=", False)],
                                help="Internal users who get a to-do on new alerts. Nothing is sent outside Odoo.")


class WahyAlert(models.Model):
    _name = "wahy.mi.alert"
    _description = "Marketing Alert"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "create_date desc, id desc"

    name = fields.Char(required=True)
    rule_id = fields.Many2one("wahy.mi.alert.rule", ondelete="set null")
    alert_type = fields.Selection(ALERT_TYPES, required=True, index=True)
    severity = fields.Selection([("info", "Information"), ("warning", "Warning"), ("critical", "Critical")],
                                default="warning", required=True)
    state = fields.Selection([("new", "New"), ("acknowledged", "Seen"), ("resolved", "Resolved")], default="new",
                             required=True, tracking=True, index=True)
    message = fields.Text()
    recommendation = fields.Text()
    sample_size = fields.Integer(help="How many records the alert is based on.")
    data_completeness = fields.Float(string="Data Complete %")
    res_model = fields.Char()
    res_id = fields.Integer()
    dedupe_key = fields.Char(index=True, copy=False)

    def action_acknowledge(self):
        self.write({"state": "acknowledged"})

    def action_resolve(self):
        self.write({"state": "resolved"})

    def action_open_record(self):
        self.ensure_one()
        if not self.res_model:
            return False
        return {"type": "ir.actions.act_window", "res_model": self.res_model, "res_id": self.res_id, "view_mode": "form"}

    # -- evaluation -------------------------------------------------------
    @api.model
    def _raise(self, rule, key, name, message, recommendation=None, severity="warning", sample=0, completeness=100.0,
               record=None):
        """Create the alert once per key and day; recommendations never act on the platforms."""
        dedupe = "%s|%s|%s" % (rule.alert_type if rule else "system", key, fields.Date.context_today(self))
        if self.search_count([("dedupe_key", "=", dedupe)], limit=1):
            return self.browse()
        alert = self.create({
            "name": name, "rule_id": rule.id if rule else False,
            "alert_type": rule.alert_type if rule else key.split(":")[0], "severity": severity,
            "message": message, "recommendation": recommendation, "sample_size": sample,
            "data_completeness": completeness, "dedupe_key": dedupe,
            "res_model": record._name if record else False, "res_id": record.id if record else 0,
        })
        users = rule.user_ids if rule and rule.user_ids else self.env.ref(
            "wahy_marketing_intelligence.group_mi_marketing_manager").all_user_ids.filtered(lambda u: not u.share)
        for user in users[:5]:
            alert.activity_schedule("mail.mail_activity_data_todo", summary=name, note=message, user_id=user.id)
        return alert

    @api.model
    def _evaluate_all(self):
        rules = self.env["wahy.mi.alert.rule"].sudo().search([])
        created = self.browse()
        for rule in rules:
            handler = getattr(self.sudo(), "_check_%s" % rule.alert_type, None)
            if handler:
                created |= handler(rule)
        return created

    def _filters(self, rule):
        today = fields.Date.context_today(self)
        filters = {"date_from": today - timedelta(days=rule.lookback_days or 30), "date_to": today}
        if rule.platform:
            filters["platforms"] = [rule.platform]
        if rule.campaign_id:
            filters["campaign_ids"] = [rule.campaign_id.id]
        return filters

    def _kpis(self, rule):
        return self.env["wahy.mi.kpi.engine"].sudo().compute(self._filters(rule), with_previous=False)["kpis"]

    def _check_budget_over(self, rule):
        created = self.browse()
        threshold = rule.threshold or 100.0
        budgets = self.env["wahy.mi.budget"].search([("date_from", "<=", fields.Date.context_today(self)),
                                                     ("date_to", ">=", fields.Date.context_today(self) - timedelta(days=1))])
        for budget in budgets:
            if budget.usage > threshold or budget.over_period_count:
                created |= self._raise(rule, "budget:%s" % budget.id, _("Budget %s is over its plan", budget.name),
                                       _("Spent %(actual).2f of %(planned).2f planned so far (%(usage).0f%%). "
                                         "%(over)s period(s) went over the budget.",
                                         actual=budget.actual, planned=budget.planned_total, usage=budget.usage,
                                         over=budget.over_period_count),
                                       _("Review the campaigns in this budget on the platform. Wahy does not change "
                                         "budgets or pause ads."), severity="critical", record=budget)
        return created

    def _check_cac_high(self, rule):
        kpi = self._kpis(rule).get("cac_student")
        if kpi and kpi["value"] and rule.threshold and kpi["value"] > rule.threshold and kpi["status"] == "ok":
            return self._raise(rule, "cac", _("Student acquisition cost is high"),
                               _("Cost per paying student is %(value).2f, above %(limit).2f.",
                                 value=kpi["value"], limit=rule.threshold),
                               _("Compare campaigns by cost per paying student on the dashboard and move budget "
                                 "toward the cheapest ones."), sample=kpi["sample"] or 0)
        return self.browse()

    def _check_roas_low(self, rule):
        kpi = self._kpis(rule).get("roas")
        if kpi and kpi["value"] is not None and kpi["value"] < (rule.threshold or 1.0) and kpi["status"] == "ok":
            return self._raise(rule, "roas", _("Return on ad spend is low"),
                               _("Every 1 spent brought back %(value).2f collected, below %(limit).2f.",
                                 value=kpi["value"], limit=rule.threshold or 1.0),
                               _("Check whether recent customers have paid yet before deciding: payments often "
                                 "arrive weeks after the first contact."), sample=kpi["sample"] or 0)
        return self.browse()

    def _check_conversion_low(self, rule):
        kpi = self._kpis(rule).get("lead_to_paid")
        limit = (rule.threshold or 5.0) / 100.0
        if kpi and kpi["value"] is not None and kpi["value"] < limit and kpi["status"] == "ok":
            return self._raise(rule, "conversion", _("Lead to paid conversion is low"),
                               _("%(value).1f%% of new leads became paying, below %(limit).1f%%.",
                                 value=kpi["value"] * 100, limit=limit * 100),
                               _("Look at lost reasons and trial attendance for the same period."),
                               sample=kpi["sample"] or 0)
        return self.browse()

    def _check_spend_no_sales(self, rule):
        created = self.browse()
        filters = self._filters(rule)
        rows = self.env["wahy.mi.kpi.engine"].sudo().breakdown(filters, "campaign", limit=200)
        for row in rows:
            if row["spend"] and row["spend"] >= (rule.threshold or 0.01) and not row["paying"]:
                created |= self._raise(rule, "campaign:%s" % row["key"], _("Spend without paid customers: %s", row["label"]),
                                       _("%(spend).2f spent in the last %(days)s days, %(leads)s leads, no paying customer yet.",
                                         spend=row["spend"], days=rule.lookback_days, leads=row["leads"]),
                                       _("Check that leads from this campaign are tagged with its link parameters "
                                         "before judging it."), sample=row["leads"])
        return created

    def _check_unknown_source(self, rule):
        kpi = self._kpis(rule).get("unknown_share")
        limit = (rule.threshold or 20.0) / 100.0
        if kpi and kpi["value"] is not None and kpi["value"] > limit:
            return self._raise(rule, "unknown", _("Many customers have no ad source"),
                               _("%(value).0f%% of new customers have no known source (limit %(limit).0f%%).",
                                 value=kpi["value"] * 100, limit=limit * 100),
                               _("Add UTM parameters to every ad link and WhatsApp click-to-chat ad."),
                               sample=kpi["sample"] or 0, severity="info")
        return self.browse()

    def _check_followup_late(self, rule):
        hours = rule.threshold or get_param(self.env, "followup_hours")
        limit = fields.Datetime.now() - timedelta(hours=hours)
        families = self.env["wahy.family"].search([("stage", "=", "new_conversation"), ("create_date", "<", limit),
                                                   ("create_date", ">=", fields.Datetime.now() - timedelta(days=rule.lookback_days or 30))])
        late = families.filtered(lambda f: not self.env["wahy.conversation"].search_count(
            [("family_id", "=", f.id), ("direction", "=", "out")], limit=1))
        if late:
            return self._raise(rule, "followup", _("%s new leads have no reply yet", len(late)),
                               _("Leads waiting longer than %s hours without an outgoing message.", int(hours)),
                               _("Assign these leads to a sales owner."), sample=len(late))
        return self.browse()

    def _check_accounting_gap(self, rule):
        created = self.browse()
        for period in self.env["wahy.mi.accounting.period"].search([("difference_abs", ">", rule.threshold or 1.0)]):
            created |= self._raise(rule, "period:%s" % period.id, _("Accounting difference: %s", period.display_name),
                                   _("Imported spend %(spend).2f, billed %(billed).2f.", spend=period.spend_total,
                                     billed=period.billed_total), _("The accountant can review the vendor bills."),
                                   record=period)
        return created

    def _check_sync_failed(self, rule):
        created = self.browse()
        for account in self.env["wahy.mi.ad.account"].search([("connection_state", "=", "error")]):
            created |= self._raise(rule, "sync:%s" % account.id, _("Sync failed: %s", account.name),
                                   account.last_error or "", severity="critical", record=account)
        return created

    def _check_connection_expired(self, rule):
        created = self.browse()
        soon = fields.Date.context_today(self) + timedelta(days=7)
        accounts = self.env["wahy.mi.ad.account"].search(["|", ("connection_state", "in", ("expired", "permission")),
                                                          ("token_expires_on", "<=", soon)])
        for account in accounts:
            created |= self._raise(rule, "token:%s" % account.id, _("Connection needs renewal: %s", account.name),
                                   _("Renew the access token for this ad account."), severity="critical", record=account)
        return created
