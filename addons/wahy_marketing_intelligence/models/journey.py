from odoo import fields, models, tools

from .common import TOUCH_PLATFORMS

QUALIFIED_STAGES = ("qualified", "trial_booked", "trial_attended", "offer_sent", "subscribed_unpaid", "legacy_enrolled")


class WahyCustomerJourney(models.Model):
    """One row per customer (family): first contact, trial, subscription, payments,
    renewals and the attributed ad source. Read only, built from existing records."""
    _name = "wahy.mi.journey"
    _description = "Customer Journey"
    _auto = False
    _order = "first_contact_at desc"
    _rec_name = "family_id"

    family_id = fields.Many2one("wahy.family", string="Customer", readonly=True)
    owner_id = fields.Many2one("res.users", string="Sales Owner", readonly=True)
    country_id = fields.Many2one("res.country", readonly=True)
    language = fields.Selection([("ar", "Arabic"), ("en", "English")], readonly=True)
    stage = fields.Selection(selection=lambda self: self.env["wahy.family"]._fields["stage"].selection, readonly=True)
    closure_reason = fields.Selection(selection=lambda self: self.env["wahy.family"]._fields["closure_reason"].selection,
                                      string="Lost Reason", readonly=True)
    first_contact_at = fields.Datetime(string="First Contact", readonly=True)
    acquired_on = fields.Date(string="Acquired On", readonly=True)
    is_qualified = fields.Boolean(string="Qualified", readonly=True)
    trial_booked_on = fields.Date(string="Trial Booked On", readonly=True)
    trial_attended_on = fields.Date(string="Trial Attended On", readonly=True)
    trial_no_show = fields.Boolean(string="Trial No-show", readonly=True)
    offer_sent = fields.Boolean(string="Offer Sent", readonly=True)
    subscribed_on = fields.Date(string="First Subscription", readonly=True)
    first_paid_on = fields.Date(string="First Payment", readonly=True)
    is_paying = fields.Boolean(string="Paying Customer", readonly=True)
    student_count = fields.Integer(string="Students", readonly=True, aggregator="sum")
    subscription_count = fields.Integer(string="Subscriptions", readonly=True, aggregator="sum")
    active_subscription_count = fields.Integer(string="Active Subscriptions", readonly=True, aggregator="sum")
    invoiced_months = fields.Integer(string="Months Invoiced", readonly=True, aggregator="sum")
    renewed = fields.Boolean(readonly=True)
    churned = fields.Boolean(string="Stopped", readonly=True)
    reactivated = fields.Boolean(string="Came Back", readonly=True)
    currency_id = fields.Many2one("res.currency", readonly=True)
    invoiced_amount = fields.Monetary(string="Invoiced (Untaxed)", readonly=True, aggregator="sum")
    refunded_amount = fields.Monetary(string="Credit Notes", readonly=True, aggregator="sum")
    discount_amount = fields.Monetary(string="Discounts", readonly=True, aggregator="sum")
    collected_amount = fields.Monetary(string="Collected", readonly=True, aggregator="sum")
    cash_refunded_amount = fields.Monetary(string="Refunds Paid Out", readonly=True, aggregator="sum")
    net_collected_amount = fields.Monetary(string="Net Collected", readonly=True, aggregator="sum")
    first_status = fields.Selection([("attributed", "Attributed"), ("unknown", "Unknown source")], readonly=True,
                                    string="First-touch Status")
    first_platform = fields.Selection(TOUCH_PLATFORMS, readonly=True, string="First-touch Platform")
    first_account_id = fields.Many2one("wahy.mi.ad.account", readonly=True, string="First-touch Ad Account")
    first_campaign_id = fields.Many2one("wahy.mi.campaign", readonly=True, string="First-touch Campaign")
    first_ad_id = fields.Many2one("wahy.mi.ad", readonly=True, string="First-touch Ad")
    last_status = fields.Selection([("attributed", "Attributed"), ("unknown", "Unknown source")], readonly=True,
                                   string="Last-touch Status")
    last_platform = fields.Selection(TOUCH_PLATFORMS, readonly=True, string="Last-touch Platform")
    last_account_id = fields.Many2one("wahy.mi.ad.account", readonly=True, string="Last-touch Ad Account")
    last_campaign_id = fields.Many2one("wahy.mi.campaign", readonly=True, string="Last-touch Campaign")
    last_ad_id = fields.Many2one("wahy.mi.ad", readonly=True, string="Last-touch Ad")
    program_id = fields.Many2one("wahy.subject", string="Program", readonly=True)
    package_id = fields.Many2one("wahy.billing.package", string="Package", readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
CREATE OR REPLACE VIEW %(table)s AS (
WITH conv AS (
    SELECT family_id, MIN(occurred_at) AS first_at FROM wahy_conversation GROUP BY family_id
), touch AS (
    SELECT family_id, MIN(occurred_at) AS first_at FROM wahy_mi_touchpoint GROUP BY family_id
), trial AS (
    SELECT family_id,
           MIN(create_date)::date AS booked_on,
           MIN(starts_at) FILTER (WHERE state = 'attended')::date AS attended_on,
           BOOL_OR(state = 'no_show') AND NOT BOOL_OR(state = 'attended') AS no_show
      FROM wahy_session WHERE kind = 'trial' GROUP BY family_id
), subs AS (
    SELECT s.family_id, MIN(s.start_date) AS first_on, COUNT(*) AS cnt,
           COUNT(*) FILTER (WHERE s.state = 'active') AS active_cnt,
           COUNT(DISTINCT s.child_id) AS students,
           BOOL_OR(EXISTS (SELECT 1 FROM wahy_subscription o
                            WHERE o.family_id = s.family_id AND o.state = 'stopped'
                              AND o.end_date IS NOT NULL AND s.start_date > o.end_date)) AS reactivated
      FROM wahy_subscription s GROUP BY s.family_id
), first_sub AS (
    SELECT DISTINCT ON (family_id) family_id, subject_id, billing_package_id
      FROM wahy_subscription ORDER BY family_id, start_date, id
), fam AS (
    SELECT f.id AS family_id, rp.commercial_partner_id AS partner_id FROM wahy_family f
      JOIN res_partner rp ON rp.id = f.partner_id
), inv AS (
    SELECT fam.family_id,
           SUM(am.amount_untaxed_signed) FILTER (WHERE am.move_type = 'out_invoice') AS invoiced,
           -SUM(am.amount_untaxed_signed) FILTER (WHERE am.move_type = 'out_refund') AS refunded
      FROM account_move am JOIN fam ON fam.partner_id = am.commercial_partner_id
     WHERE am.state = 'posted' AND am.move_type IN ('out_invoice', 'out_refund')
     GROUP BY fam.family_id
), months AS (
    SELECT fam.family_id, COUNT(DISTINCT aml.wahy_billing_month) AS months
      FROM account_move_line aml JOIN account_move am ON am.id = aml.move_id
      JOIN fam ON fam.partner_id = am.commercial_partner_id
     WHERE am.state = 'posted' AND am.move_type = 'out_invoice' AND aml.wahy_billing_month IS NOT NULL
     GROUP BY fam.family_id
), disc AS (
    SELECT fam.family_id,
           SUM(aml.price_unit * aml.quantity * aml.discount / 100.0
               * CASE WHEN am.amount_total <> 0 THEN ABS(am.amount_total_signed / am.amount_total) ELSE 1 END) AS amount
      FROM account_move_line aml JOIN account_move am ON am.id = aml.move_id
      JOIN fam ON fam.partner_id = am.commercial_partner_id
     WHERE am.state = 'posted' AND am.move_type = 'out_invoice' AND aml.display_type = 'product' AND aml.discount > 0
     GROUP BY fam.family_id
), cash AS (
    SELECT fam.family_id, MIN(apr.max_date) AS first_on, SUM(apr.amount) AS amount
      FROM account_partial_reconcile apr
      JOIN account_move_line dl ON dl.id = apr.debit_move_id
      JOIN account_move dm ON dm.id = dl.move_id AND dm.move_type = 'out_invoice'
      JOIN account_move_line cl ON cl.id = apr.credit_move_id
      JOIN account_move cm ON cm.id = cl.move_id
      JOIN account_journal cj ON cj.id = cm.journal_id
      JOIN fam ON fam.partner_id = dm.commercial_partner_id
     WHERE cm.move_type = 'entry' AND (cm.origin_payment_id IS NOT NULL OR cj.type IN ('bank', 'cash', 'credit'))
     GROUP BY fam.family_id
), refund_cash AS (
    SELECT fam.family_id, SUM(apr.amount) AS amount
      FROM account_partial_reconcile apr
      JOIN account_move_line cl ON cl.id = apr.credit_move_id
      JOIN account_move rm ON rm.id = cl.move_id AND rm.move_type = 'out_refund'
      JOIN account_move_line dl ON dl.id = apr.debit_move_id
      JOIN account_move pm ON pm.id = dl.move_id AND pm.move_type = 'entry'
      JOIN fam ON fam.partner_id = rm.commercial_partner_id
     GROUP BY fam.family_id
)
SELECT f.id AS id, f.id AS family_id, f.owner_id, f.country_id, f.language, f.stage, f.closure_reason,
       LEAST(f.create_date, conv.first_at, touch.first_at) AS first_contact_at,
       LEAST(f.create_date, conv.first_at, touch.first_at)::date AS acquired_on,
       (f.stage IN %(qualified)s OR trial.family_id IS NOT NULL OR subs.family_id IS NOT NULL) AS is_qualified,
       trial.booked_on AS trial_booked_on, trial.attended_on AS trial_attended_on,
       COALESCE(trial.no_show, FALSE) AS trial_no_show,
       (f.stage IN ('offer_sent', 'subscribed_unpaid') OR subs.family_id IS NOT NULL) AS offer_sent,
       subs.first_on AS subscribed_on, cash.first_on AS first_paid_on,
       (cash.first_on IS NOT NULL) AS is_paying,
       COALESCE(subs.students, 0) AS student_count, COALESCE(subs.cnt, 0) AS subscription_count,
       COALESCE(subs.active_cnt, 0) AS active_subscription_count,
       COALESCE(months.months, 0) AS invoiced_months, COALESCE(months.months, 0) >= 2 AS renewed,
       (COALESCE(subs.cnt, 0) > 0 AND COALESCE(subs.active_cnt, 0) = 0) AS churned,
       COALESCE(subs.reactivated, FALSE) AS reactivated,
       rc.currency_id AS currency_id,
       COALESCE(inv.invoiced, 0) AS invoiced_amount, COALESCE(inv.refunded, 0) AS refunded_amount,
       COALESCE(disc.amount, 0) AS discount_amount, COALESCE(cash.amount, 0) AS collected_amount,
       COALESCE(refund_cash.amount, 0) AS cash_refunded_amount,
       COALESCE(cash.amount, 0) - COALESCE(refund_cash.amount, 0) AS net_collected_amount,
       fa.status AS first_status, fa.platform AS first_platform, fa.account_id AS first_account_id,
       fa.campaign_id AS first_campaign_id, fa.ad_id AS first_ad_id,
       la.status AS last_status, la.platform AS last_platform, la.account_id AS last_account_id,
       la.campaign_id AS last_campaign_id, la.ad_id AS last_ad_id,
       first_sub.subject_id AS program_id, first_sub.billing_package_id AS package_id
  FROM wahy_family f
  LEFT JOIN conv ON conv.family_id = f.id
  LEFT JOIN touch ON touch.family_id = f.id
  LEFT JOIN trial ON trial.family_id = f.id
  LEFT JOIN subs ON subs.family_id = f.id
  LEFT JOIN first_sub ON first_sub.family_id = f.id
  LEFT JOIN inv ON inv.family_id = f.id
  LEFT JOIN months ON months.family_id = f.id
  LEFT JOIN disc ON disc.family_id = f.id
  LEFT JOIN cash ON cash.family_id = f.id
  LEFT JOIN refund_cash ON refund_cash.family_id = f.id
  LEFT JOIN wahy_mi_attribution fa ON fa.family_id = f.id AND fa.model = 'first'
  LEFT JOIN wahy_mi_attribution la ON la.family_id = f.id AND la.model = 'last'
  CROSS JOIN LATERAL (SELECT currency_id FROM res_company ORDER BY id LIMIT 1) rc
 WHERE f.active
)""" % {"table": self._table, "qualified": str(QUALIFIED_STAGES)})
