from collections import defaultdict
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models

from .common import get_param, safe_div

PAID_PLATFORMS = ("meta", "google", "tiktok", "snapchat", "other")
FINANCE_GROUPS = ("base.group_system", "wahy_marketing_intelligence.group_mi_executive",
                  "wahy_marketing_intelligence.group_mi_accountant",
                  "wahy_marketing_intelligence.group_mi_marketing_manager")
SPEND_GROUPS = FINANCE_GROUPS + ("wahy_marketing_intelligence.group_mi_marketing_user",
                                 "wahy_marketing_intelligence.group_mi_sales_manager")


class WahyKpiDefinition(models.Model):
    _name = "wahy.mi.kpi.definition"
    _description = "KPI Definition"
    _order = "sequence, id"

    code = fields.Char(required=True, index=True)
    name = fields.Char(required=True, translate=True)
    category = fields.Selection([("marketing", "Marketing"), ("funnel", "Funnel"), ("finance", "Revenue and Profit"),
                                 ("retention", "Retention")], required=True)
    unit = fields.Selection([("money", "Amount"), ("percent", "Percent"), ("ratio", "Ratio"), ("number", "Count"),
                             ("months", "Months")], required=True)
    formula = fields.Char(required=True, translate=True)
    description = fields.Text(translate=True)
    financial = fields.Boolean(help="Shown only to owners, top management, marketing managers and accountants.")
    higher_is_better = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)

    _code_unique = models.Constraint("UNIQUE(code)", "KPI codes must be unique.")


class WahyKpiEngine(models.AbstractModel):
    _name = "wahy.mi.kpi.engine"
    _description = "Marketing KPI Engine"

    # -- access ---------------------------------------------------------
    def _can(self, groups):
        return any(self.env.user.has_group(group) for group in groups)

    # -- filters --------------------------------------------------------
    @api.model
    def _normalize(self, filters):
        filters = dict(filters or {})
        today = fields.Date.context_today(self)
        filters["date_to"] = fields.Date.to_date(filters.get("date_to")) or today
        filters["date_from"] = fields.Date.to_date(filters.get("date_from")) or filters["date_to"] - timedelta(days=29)
        filters["model"] = filters.get("model") or get_param(self.env, "attribution_model")
        for key in ("platforms", "account_ids", "campaign_ids", "country_ids", "owner_ids", "program_ids"):
            filters[key] = [value for value in (filters.get(key) or []) if value]
        return filters

    def _journey_domain(self, filters, ads_only=True):
        prefix = filters["model"]
        domain = [("acquired_on", ">=", filters["date_from"]), ("acquired_on", "<=", filters["date_to"])]
        if ads_only:
            domain += [(prefix + "_status", "=", "attributed"), (prefix + "_platform", "in", PAID_PLATFORMS)]
        if filters["platforms"]:
            domain.append((prefix + "_platform", "in", filters["platforms"]))
        if filters["account_ids"]:
            domain.append((prefix + "_account_id", "in", filters["account_ids"]))
        if filters["campaign_ids"]:
            domain.append((prefix + "_campaign_id", "in", filters["campaign_ids"]))
        if filters["country_ids"]:
            domain.append(("country_id", "in", filters["country_ids"]))
        if filters["owner_ids"]:
            domain.append(("owner_id", "in", filters["owner_ids"]))
        if filters["program_ids"]:
            domain.append(("program_id", "in", filters["program_ids"]))
        return domain

    def _spend_domain(self, filters):
        domain = [("date", ">=", filters["date_from"]), ("date", "<=", filters["date_to"]), ("is_stale", "=", False)]
        if filters["platforms"]:
            domain.append(("platform", "in", filters["platforms"]))
        if filters["account_ids"]:
            domain.append(("account_id", "in", filters["account_ids"]))
        if filters["campaign_ids"]:
            domain.append(("campaign_id", "in", filters["campaign_ids"]))
        if filters["country_ids"]:
            domain.append(("country_id", "in", filters["country_ids"]))
        if filters["program_ids"]:
            domain.append(("subject_id", "in", filters["program_ids"]))
        return domain

    # -- costs ----------------------------------------------------------
    @api.model
    def _service_costs(self, family_ids):
        """Teacher cost of held lessons and trials per family (company currency).
        Hourly teachers: hours x hourly rate. Teachers on a fixed wage use their hourly
        rate when one is set; otherwise their cost is reported as missing."""
        result = defaultdict(lambda: {"teacher": 0.0, "trial": 0.0, "missing_hours": 0.0})
        if not family_ids:
            return result
        self.env.cr.execute("""
            SELECT s.family_id, s.kind, SUM(s.duration_minutes) / 60.0 AS hours,
                   SUM(s.duration_minutes / 60.0 * COALESCE(t.hourly_rate, 0)) AS cost,
                   SUM(CASE WHEN COALESCE(t.hourly_rate, 0) = 0 THEN s.duration_minutes / 60.0 ELSE 0 END) AS missing
              FROM wahy_session s JOIN wahy_teacher t ON t.id = s.teacher_id
             WHERE s.family_id IN %s
               AND ((s.kind = 'lesson' AND s.state IN ('held', 'student_absent'))
                    OR (s.kind = 'trial' AND s.state IN ('attended', 'no_show')))
             GROUP BY s.family_id, s.kind
        """, [tuple(family_ids)])
        for family_id, kind, _hours, cost, missing in self.env.cr.fetchall():
            result[family_id]["teacher" if kind == "lesson" else "trial"] += cost or 0.0
            result[family_id]["missing_hours"] += missing or 0.0
        return result

    @api.model
    def _contracted(self, family_ids, until):
        """Package monthly price x months from subscription start to its end (or the given day)."""
        totals = defaultdict(float)
        if not family_ids:
            return totals
        subscriptions = self.env["wahy.subscription"].sudo().search([("family_id", "in", list(family_ids))])
        for subscription in subscriptions:
            package = subscription.billing_package_id
            if not package or not subscription.start_date:
                continue
            end = min(subscription.end_date or until, until)
            if end < subscription.start_date:
                continue
            months = (end.year - subscription.start_date.year) * 12 + end.month - subscription.start_date.month + 1
            price = package.currency_id._convert(package.price, self.env.company.currency_id, self.env.company,
                                                 subscription.start_date)
            totals[subscription.family_id.id] += price * months
        return totals

    @api.model
    def _cash_events(self, family_ids):
        if not family_ids:
            return []
        self.env.cr.execute("""
            SELECT f.id, apr.max_date, SUM(apr.amount)
              FROM account_partial_reconcile apr
              JOIN account_move_line dl ON dl.id = apr.debit_move_id
              JOIN account_move dm ON dm.id = dl.move_id AND dm.move_type = 'out_invoice'
              JOIN account_move_line cl ON cl.id = apr.credit_move_id
              JOIN account_move cm ON cm.id = cl.move_id AND cm.move_type = 'entry'
              JOIN res_partner rp ON rp.commercial_partner_id = dm.commercial_partner_id
              JOIN wahy_family f ON f.partner_id = rp.id
             WHERE f.id IN %s
             GROUP BY f.id, apr.max_date
        """, [tuple(family_ids)])
        return self.env.cr.fetchall()

    # -- main computation -----------------------------------------------
    @api.model
    def compute(self, filters=None, with_previous=True):
        filters = self._normalize(filters)
        result = self._compute_period(filters)
        if with_previous:
            span = (filters["date_to"] - filters["date_from"]).days + 1
            previous = dict(filters, date_to=filters["date_from"] - timedelta(days=1),
                            date_from=filters["date_from"] - timedelta(days=span))
            before = self._compute_period(previous)
            for code, kpi in result["kpis"].items():
                old = before["kpis"].get(code, {}).get("value")
                kpi["previous"] = old
                kpi["change"] = safe_div((kpi["value"] or 0) - old, abs(old)) if old not in (None, 0) and kpi["value"] is not None else None
            result["previous_period"] = {"date_from": previous["date_from"], "date_to": previous["date_to"]}
        return result

    def _compute_period(self, filters):
        can_spend = self._can(SPEND_GROUPS)
        can_finance = self._can(FINANCE_GROUPS)
        min_sample = get_param(self.env, "min_sample")
        Journey = self.env["wahy.mi.journey"]
        journeys = Journey.search(self._journey_domain(filters))
        all_acquired = Journey.search(self._journey_domain(filters, ads_only=False)) if not (
            filters["platforms"] or filters["account_ids"] or filters["campaign_ids"]) else journeys
        spend = 0.0
        platform = {"messages": 0, "leads": 0, "conversions": 0.0, "impressions": 0, "clicks": 0}
        if can_spend:
            groups = self.env["wahy.mi.spend"]._read_group(
                self._spend_domain(filters), [],
                ["spend_company:sum", "messages:sum", "leads:sum", "platform_conversions:sum", "impressions:sum", "clicks:sum"])
            if groups:
                spend, platform["messages"], platform["leads"], platform["conversions"], platform["impressions"], \
                    platform["clicks"] = [value or 0 for value in groups[0]]
        leads = len(journeys)
        qualified = journeys.filtered("is_qualified")
        booked = journeys.filtered("trial_booked_on")
        attended = journeys.filtered("trial_attended_on")
        paying = journeys.filtered("is_paying")
        paying_after_trial = attended & paying
        students = sum(paying.mapped("student_count"))
        net_collected = sum(paying.mapped("net_collected_amount"))
        collected = sum(journeys.mapped("collected_amount"))
        invoiced = sum(journeys.mapped("invoiced_amount"))
        refunds = sum(journeys.mapped("refunded_amount")) + sum(journeys.mapped("cash_refunded_amount"))
        discounts = sum(journeys.mapped("discount_amount"))
        family_ids = journeys.family_id.ids
        costs = self._service_costs(family_ids)
        teacher_cost = sum(c["teacher"] for c in costs.values())
        trial_cost = sum(c["trial"] for c in costs.values())
        missing_hours = sum(c["missing_hours"] for c in costs.values())
        commission_rate = get_param(self.env, "commission_percent") / 100.0
        gateway_rate = get_param(self.env, "gateway_fee_percent") / 100.0
        per_student = get_param(self.env, "service_cost_per_student")
        commissions = net_collected * commission_rate
        gateway_fees = collected * gateway_rate
        other_service = per_student * sum(journeys.mapped("invoiced_months"))
        service_cost = teacher_cost + trial_cost + gateway_fees + commissions + other_service
        months_in_period = max(1.0, ((filters["date_to"] - filters["date_from"]).days + 1) / 30.4375)
        other_marketing = get_param(self.env, "other_marketing_monthly") * months_in_period
        overhead_total = get_param(self.env, "overhead_monthly") * months_in_period
        # Overhead is shared by the share of paying families acquired in the period.
        all_paying = len(all_acquired.filtered("is_paying")) if all_acquired else 0
        overhead = overhead_total * (safe_div(len(paying), all_paying) or 0.0)
        contracted = sum(self._contracted(set(family_ids), filters["date_to"]).values())
        gross_profit = net_collected - service_cost
        after_ads = gross_profit - spend
        net_profit = after_ads - overhead - other_marketing
        invoiced_months = sum(paying.mapped("invoiced_months"))
        monthly_margin = safe_div(gross_profit, invoiced_months)
        churned = paying.filtered("churned")
        renewed = paying.filtered("renewed")
        churn = safe_div(len(churned), len(paying))
        avg_tenure = safe_div(invoiced_months, len(paying))
        monthly_churn = safe_div(churn, avg_tenure) if churn is not None and avg_tenure else None
        arpf = safe_div(net_collected, len(paying))
        projected_ltv = safe_div(monthly_margin, monthly_churn) if monthly_margin and monthly_churn else None
        realized_ltv = safe_div(gross_profit, len(paying))
        ltv = projected_ltv if projected_ltv and len(paying) >= min_sample else realized_ltv
        cac = safe_div(spend, len(paying))
        full_cac = safe_div(spend + other_marketing + commissions, len(paying))
        unknown = all_acquired.filtered(lambda j: j[filters["model"] + "_status"] != "attributed")

        def kpi(value, numerator=None, denominator=None, sample=None, missing=False, financial=False, domain=None,
                model="wahy.mi.journey", note=None):
            if financial and not can_finance:
                return None
            status = "ok"
            if missing:
                status, value = "missing", None
            elif sample is not None and sample < min_sample:
                status = "insufficient"
            return {"value": value, "numerator": numerator, "denominator": denominator, "sample": sample,
                    "status": status, "domain": domain, "model": model, "note": note}

        jd = self._journey_domain(filters)
        sd = self._spend_domain(filters)
        no_spend = not can_spend
        values = {
            "total_ad_spend": kpi(spend, missing=no_spend, domain=sd, model="wahy.mi.spend"),
            "new_leads": kpi(leads, domain=jd),
            "cpl": kpi(safe_div(spend, leads), spend, leads, leads, missing=no_spend, domain=jd),
            "cpql": kpi(safe_div(spend, len(qualified)), spend, len(qualified), len(qualified), missing=no_spend,
                        domain=jd + [("is_qualified", "=", True)]),
            "cost_per_message": kpi(safe_div(spend, platform["messages"]), spend, platform["messages"],
                                    platform["messages"], missing=no_spend, domain=sd, model="wahy.mi.spend",
                                    note=_("Messages as reported by the platforms.")),
            "trials_booked": kpi(len(booked), domain=jd + [("trial_booked_on", "!=", False)]),
            "trials_attended": kpi(len(attended), domain=jd + [("trial_attended_on", "!=", False)]),
            "cost_per_trial": kpi(safe_div(spend, len(booked)), spend, len(booked), len(booked), missing=no_spend,
                                  domain=jd + [("trial_booked_on", "!=", False)]),
            "cost_per_attended_trial": kpi(safe_div(spend, len(attended)), spend, len(attended), len(attended),
                                           missing=no_spend, domain=jd + [("trial_attended_on", "!=", False)]),
            "paying_families": kpi(len(paying), domain=jd + [("is_paying", "=", True)]),
            "paying_students": kpi(students, domain=jd + [("is_paying", "=", True)]),
            "cac_family": kpi(cac, spend, len(paying), len(paying), missing=no_spend,
                              domain=jd + [("is_paying", "=", True)]),
            "cac_student": kpi(safe_div(spend, students), spend, students, students, missing=no_spend,
                               domain=jd + [("is_paying", "=", True)]),
            "cac_full": kpi(full_cac, spend + other_marketing + commissions, len(paying), len(paying),
                            missing=no_spend, financial=True, domain=jd + [("is_paying", "=", True)],
                            note=None if other_marketing else _("Other marketing and sales costs are not set in "
                                                                "Marketing Intelligence settings.")),
            "trial_attendance_rate": kpi(safe_div(len(attended), len(booked)), len(attended), len(booked), len(booked),
                                         domain=jd + [("trial_booked_on", "!=", False)]),
            "trial_to_paid": kpi(safe_div(len(paying_after_trial), len(attended)), len(paying_after_trial),
                                 len(attended), len(attended), domain=jd + [("trial_attended_on", "!=", False)]),
            "lead_to_paid": kpi(safe_div(len(paying), leads), len(paying), leads, leads, domain=jd),
            "roas": kpi(safe_div(net_collected, spend), net_collected, spend, len(paying), missing=no_spend,
                        financial=True, domain=jd + [("is_paying", "=", True)]),
            "marketing_roi": kpi(safe_div(gross_profit - spend, spend), gross_profit - spend, spend, len(paying),
                                 missing=no_spend, financial=True, domain=jd + [("is_paying", "=", True)]),
            "ltv": kpi(ltv, sample=len(paying), financial=True, domain=jd + [("is_paying", "=", True)],
                       note=_("Projected from margin and churn") if ltv == projected_ltv and ltv else
                       _("Realized to date (not enough history to project)")),
            "ltv_cac": kpi(safe_div(ltv, cac) if ltv is not None else None, ltv, cac, len(paying), missing=no_spend,
                           financial=True, domain=jd + [("is_paying", "=", True)]),
            "cac_payback_months": kpi(safe_div(cac, monthly_margin) if cac is not None and monthly_margin and monthly_margin > 0 else None,
                                      cac, monthly_margin, len(paying), missing=no_spend, financial=True,
                                      domain=jd + [("is_paying", "=", True)]),
            "arps": kpi(safe_div(net_collected, students), net_collected, students, students, financial=True,
                        domain=jd + [("is_paying", "=", True)]),
            "arpf": kpi(arpf, net_collected, len(paying), len(paying), financial=True,
                        domain=jd + [("is_paying", "=", True)]),
            "retention_rate": kpi(1 - churn if churn is not None else None, len(paying) - len(churned), len(paying),
                                  len(paying), domain=jd + [("is_paying", "=", True)]),
            "churn_rate": kpi(churn, len(churned), len(paying), len(paying),
                              domain=jd + [("is_paying", "=", True), ("churned", "=", True)]),
            "renewal_rate": kpi(safe_div(len(renewed), len(paying)), len(renewed), len(paying), len(paying),
                                domain=jd + [("renewed", "=", True)]),
            "contracted_revenue": kpi(contracted, financial=True, domain=jd),
            "invoiced_revenue": kpi(invoiced, financial=True, domain=jd),
            "collected_revenue": kpi(collected, financial=True, domain=jd),
            "net_revenue": kpi(net_collected, financial=True, domain=jd,
                               note=_("Collected cash minus refunds paid out. Credit notes and discounts reduce "
                                      "what is collected.")),
            "refunds": kpi(refunds, financial=True, domain=jd),
            "discounts": kpi(discounts, financial=True, domain=jd),
            "service_cost": kpi(service_cost, financial=True, domain=jd,
                                note=_("%(hours).1f lesson hours have no teacher rate.", hours=missing_hours)
                                if missing_hours else None),
            "gross_profit": kpi(gross_profit, financial=True, domain=jd),
            "contribution_margin": kpi(after_ads, missing=no_spend, financial=True, domain=jd),
            "contribution_margin_pct": kpi(safe_div(after_ads, net_collected), after_ads, net_collected, len(paying),
                                           missing=no_spend, financial=True, domain=jd),
            "net_profit": kpi(net_profit, missing=no_spend or not get_param(self.env, "overhead_monthly"),
                              financial=True, domain=jd,
                              note=_("Set the monthly operating costs in settings to see net profit.")
                              if not get_param(self.env, "overhead_monthly") else None),
            "unknown_share": kpi(safe_div(len(unknown), len(all_acquired)), len(unknown), len(all_acquired),
                                 len(all_acquired), domain=self._journey_domain(filters, ads_only=False)
                                 + [(filters["model"] + "_status", "!=", "attributed")]),
        }
        return {
            "filters": {k: (v.isoformat() if isinstance(v, date) else v) for k, v in filters.items()},
            "kpis": {code: value for code, value in values.items() if value is not None},
            "platform_reported": platform if can_spend else {},
            "currency_id": self.env.company.currency_id.id,
            "can_finance": can_finance, "can_spend": can_spend,
            "sample": {"leads": leads, "paying": len(paying)},
        }

    # -- breakdowns -------------------------------------------------------
    DIMENSIONS = {
        "platform": ("platform", "platform"),
        "account": ("account_id", "account_id"),
        "campaign": ("campaign_id", "campaign_id"),
        "ad": ("ad_id", "ad_id"),
        "country": ("country_id", "country_id"),
        "program": ("subject_id", "program_id"),
        "owner": (None, "owner_id"),
        "language": (None, "language"),
        "package": (None, "package_id"),
        "month": ("date:month", "acquired_on:month"),
    }

    @api.model
    def breakdown(self, filters, dimension, limit=50):
        filters = self._normalize(filters)
        spend_key, journey_key = self.DIMENSIONS[dimension]
        prefix = filters["model"]
        if journey_key in ("platform", "account_id", "campaign_id", "ad_id"):
            journey_key = "%s_%s" % (prefix, journey_key)
        can_spend, can_finance = self._can(SPEND_GROUPS), self._can(FINANCE_GROUPS)
        rows = defaultdict(lambda: {"spend": 0.0, "leads": 0, "trials": 0, "attended": 0, "paying": 0, "students": 0,
                                    "net_collected": 0.0, "service_cost": 0.0, "lost": 0})
        labels = {}

        def key_of(value):
            if hasattr(value, "_name"):
                labels[(value._name, value.id)] = value.display_name
                return (value._name, value.id)
            return value

        if spend_key and can_spend:
            for value, total in self.env["wahy.mi.spend"]._read_group(self._spend_domain(filters), [spend_key],
                                                                       ["spend_company:sum"]):
                rows[key_of(value)]["spend"] += total or 0.0
        journeys = self.env["wahy.mi.journey"].search(self._journey_domain(filters))
        costs = self._service_costs(journeys.family_id.ids)
        group_field = journey_key.split(":")[0]
        for journey in journeys:
            value = journey[group_field]
            if journey_key.endswith(":month"):
                value = value.replace(day=1) if value else False
            row = rows[key_of(value)]
            row["leads"] += 1
            row["trials"] += bool(journey.trial_booked_on)
            row["attended"] += bool(journey.trial_attended_on)
            row["lost"] += journey.stage in ("lost", "disqualified")
            if journey.is_paying:
                row["paying"] += 1
                row["students"] += journey.student_count
                row["net_collected"] += journey.net_collected_amount
            cost = costs.get(journey.family_id.id)
            if cost:
                row["service_cost"] += cost["teacher"] + cost["trial"]
        field = self.env["wahy.mi.journey"]._fields.get(group_field)
        selection = dict(field._description_selection(self.env)) if field and field.type == "selection" else {}
        result = []
        for key, row in rows.items():
            if isinstance(key, tuple):
                label, ident = labels.get(key), key[1]
            elif isinstance(key, date):
                label, ident = key.strftime("%Y-%m"), key.isoformat()
            else:
                label, ident = selection.get(key, key) if key else _("Unknown"), key
            profit = row["net_collected"] - row["service_cost"] - row["spend"]
            result.append({
                "key": ident, "label": label or _("Unknown"), **row,
                "cac": safe_div(row["spend"], row["paying"]) if can_spend else None,
                "cpl": safe_div(row["spend"], row["leads"]) if can_spend else None,
                "conversion": safe_div(row["paying"], row["leads"]),
                "roas": safe_div(row["net_collected"], row["spend"]) if can_finance and can_spend else None,
                "profit": profit if can_finance and can_spend else None,
                "spend": row["spend"] if can_spend else None,
                "net_collected": row["net_collected"] if can_finance else None,
                "service_cost": row["service_cost"] if can_finance else None,
            })
        result.sort(key=lambda r: ((r["spend"] or 0) + (r["net_collected"] or 0), r["leads"]), reverse=True)
        return result[:limit]

    @api.model
    def cohorts(self, filters, months=12):
        filters = self._normalize(filters)
        start = (filters["date_to"].replace(day=1) - relativedelta(months=months - 1))
        cohort_filters = dict(filters, date_from=start)
        journeys = self.env["wahy.mi.journey"].search(self._journey_domain(cohort_filters))
        can_spend, can_finance = self._can(SPEND_GROUPS), self._can(FINANCE_GROUPS)
        spend_by_month = {}
        if can_spend:
            for month, total in self.env["wahy.mi.spend"]._read_group(self._spend_domain(cohort_filters), ["date:month"],
                                                                       ["spend_company:sum"]):
                spend_by_month[month.replace(day=1)] = total or 0.0
        acquired = {j.family_id.id: j.acquired_on for j in journeys}
        windows = (30, 90, 180, 365)
        table = defaultdict(lambda: {"families": 0, "paying": 0, **{"d%s" % w: 0.0 for w in windows}})
        for journey in journeys:
            month = journey.acquired_on.replace(day=1)
            table[month]["families"] += 1
            table[month]["paying"] += journey.is_paying
        for family_id, paid_on, amount in self._cash_events(list(acquired)):
            month = acquired[family_id].replace(day=1)
            age = (paid_on - acquired[family_id]).days
            for window in windows:
                if age <= window:
                    table[month]["d%s" % window] += amount or 0.0
        today = fields.Date.context_today(self)
        result = []
        for month in sorted(table):
            row = table[month]
            spend = spend_by_month.get(month, 0.0)
            entry = {"month": month.strftime("%Y-%m"), "families": row["families"], "paying": row["paying"],
                     "spend": spend if can_spend else None}
            for window in windows:
                mature = (today - month).days >= window
                value = row["d%s" % window] if can_finance else None
                entry["d%s" % window] = value
                entry["roas_d%s" % window] = safe_div(value, spend) if can_finance and can_spend and value is not None else None
                entry["mature_d%s" % window] = mature
            result.append(entry)
        return result

    @api.model
    def lost_reasons(self, filters):
        filters = self._normalize(filters)
        selection = dict(self.env["wahy.family"]._fields["closure_reason"]._description_selection(self.env))
        domain = self._journey_domain(filters) + [("stage", "in", ("lost", "disqualified"))]
        return [{"key": reason, "label": selection.get(reason, _("Not given")), "count": count}
                for reason, count in self.env["wahy.mi.journey"]._read_group(domain, ["closure_reason"], ["__count"])]
