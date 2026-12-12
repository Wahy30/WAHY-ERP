from collections import defaultdict
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models

from .common import PLATFORMS, get_param, safe_div
from .kpi import SPEND_GROUPS


class WahyMarketingDashboard(models.AbstractModel):
    _name = "wahy.mi.dashboard"
    _description = "Marketing Intelligence Dashboard"

    @api.model
    def get_data(self, filters=None):
        engine = self.env["wahy.mi.kpi.engine"]
        result = engine.compute(filters)
        filters = engine._normalize(result["filters"])
        definitions = self.env["wahy.mi.kpi.definition"].search([])
        result["definitions"] = {d.code: {"name": d.name, "formula": d.formula, "description": d.description or "",
                                          "unit": d.unit, "category": d.category, "higher_is_better": d.higher_is_better,
                                          "sequence": d.sequence}
                                 for d in definitions}
        result["campaigns"] = engine.breakdown(filters, "campaign", limit=100)
        result["platforms"] = engine.breakdown(filters, "platform")
        result["countries"] = engine.breakdown(filters, "country", limit=15)
        result["ads"] = engine.breakdown(filters, "ad", limit=10)
        result["owners"] = engine.breakdown(filters, "owner", limit=20)
        result["cohorts"] = engine.cohorts(filters)
        result["lost_reasons"] = engine.lost_reasons(filters)
        result["series"] = self._series(filters)
        result["funnel"] = self._funnel(result["kpis"])
        result["quality"] = self._quality(result["kpis"])
        result["recommendations"] = self._recommendations(result)
        result["options"] = self._options()
        result["company_currency"] = {"id": self.env.company.currency_id.id, "symbol": self.env.company.currency_id.symbol,
                                      "position": self.env.company.currency_id.position, "name": self.env.company.currency_id.name}
        result["filters"] = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in filters.items()}
        return result

    def _options(self):
        can_spend = any(self.env.user.has_group(g) for g in SPEND_GROUPS)
        options = {"platforms": [{"id": key, "name": label} for key, label in PLATFORMS]}
        if can_spend:
            options["accounts"] = [{"id": a.id, "name": a.display_name} for a in self.env["wahy.mi.ad.account"].search([])]
            options["campaigns"] = [{"id": c.id, "name": c.display_name} for c in self.env["wahy.mi.campaign"].search([], limit=500)]
        else:
            options["accounts"], options["campaigns"] = [], []
        countries = self.env["wahy.mi.journey"]._read_group([("country_id", "!=", False)], ["country_id"], [])
        options["countries"] = [{"id": c.id, "name": c.display_name} for (c,) in countries]
        owners = self.env["wahy.mi.journey"]._read_group([("owner_id", "!=", False)], ["owner_id"], [])
        options["owners"] = [{"id": u.id, "name": u.display_name} for (u,) in owners]
        options["programs"] = [{"id": s.id, "name": s.display_name} for s in self.env["wahy.subject"].sudo().search([])]
        return options

    def _series(self, filters):
        engine = self.env["wahy.mi.kpi.engine"]
        end = filters["date_to"]
        start = (end.replace(day=1) - relativedelta(months=11))
        window = dict(filters, date_from=start)
        months = [(start + relativedelta(months=i)) for i in range(12)]
        spend = defaultdict(float)
        if engine._can(SPEND_GROUPS):
            for month, total in self.env["wahy.mi.spend"]._read_group(engine._spend_domain(window), ["date:month"],
                                                                      ["spend_company:sum"]):
                spend[month.replace(day=1)] += total or 0.0
        revenue = defaultdict(float)
        can_finance = engine._can(("base.group_system", "wahy_marketing_intelligence.group_mi_executive",
                                   "wahy_marketing_intelligence.group_mi_accountant",
                                   "wahy_marketing_intelligence.group_mi_marketing_manager"))
        if can_finance:
            journeys = self.env["wahy.mi.journey"].search(engine._journey_domain(dict(filters, date_from=start - relativedelta(years=3))))
            for _family, paid_on, amount in engine._cash_events(journeys.family_id.ids):
                if paid_on >= start:
                    revenue[paid_on.replace(day=1)] += amount or 0.0
        leads = defaultdict(int)
        for month, count in self.env["wahy.mi.journey"]._read_group(engine._journey_domain(window), ["acquired_on:month"],
                                                                    ["__count"]):
            leads[month.replace(day=1)] += count
        return {"labels": [m.strftime("%Y-%m") for m in months],
                "spend": [round(spend[m], 2) for m in months] if engine._can(SPEND_GROUPS) else [],
                "revenue": [round(revenue[m], 2) for m in months] if can_finance else [],
                "leads": [leads[m] for m in months]}

    def _funnel(self, kpis):
        steps = [("new_leads", _("Leads")), ("trials_booked", _("Trials booked")),
                 ("trials_attended", _("Trials attended")), ("paying_families", _("Paying families"))]
        first = (kpis.get("new_leads") or {}).get("value") or 0
        funnel = []
        for code, label in steps:
            kpi = kpis.get(code) or {}
            funnel.append({"code": code, "label": label, "value": kpi.get("value") or 0,
                           "share": safe_div(kpi.get("value") or 0, first), "domain": kpi.get("domain")})
        return funnel

    def _quality(self, kpis):
        accounts = self.env["wahy.mi.ad.account"].search([]) if self.env["wahy.mi.ad.account"].has_access("read") else []
        rows = []
        for account in accounts:
            rows.append({"id": account.id, "name": account.name, "platform": account.platform,
                         "mode": account.connection_mode, "state": account.connection_state,
                         "last_sync": fields.Datetime.to_string(account.last_success_at) if account.last_success_at else False,
                         "error": account.last_error or ""})
        last = max((a.last_success_at for a in accounts if a.last_success_at), default=False) if accounts else False
        unknown = (kpis.get("unknown_share") or {}).get("value")
        unmatched = 0.0
        if accounts:
            today = fields.Date.context_today(self)
            groups = self.env["wahy.mi.spend"]._read_group([("date", ">=", today - timedelta(days=30)), ("is_stale", "=", False)],
                                                           ["campaign_id"], ["spend_company:sum"])
            total = sum(t or 0 for _c, t in groups)
            unmatched = safe_div(sum(t or 0 for c, t in groups if not c), total) or 0.0
        score = 100.0
        if unknown:
            score -= min(40, unknown * 100 * 0.6)
        score -= min(20, unmatched * 100)
        score -= 15 * len([a for a in rows if a["state"] in ("expired", "error", "permission")])
        return {"accounts": rows, "last_sync": fields.Datetime.to_string(last) if last else False,
                "unknown_share": unknown, "unmatched_spend_share": unmatched, "score": max(0, round(score))}

    def _recommendations(self, data):
        min_sample = get_param(self.env, "min_sample")
        tips = []
        campaigns = [c for c in data["campaigns"] if c.get("spend")]
        eligible = [c for c in campaigns if c["paying"] >= max(3, min_sample // 3) and c.get("cac")]
        if len(eligible) >= 2:
            best = min(eligible, key=lambda c: c["cac"])
            worst = max(eligible, key=lambda c: c["cac"])
            if worst["cac"] > best["cac"] * 1.5:
                tips.append({"level": "info", "text": _(
                    "%(best)s gets paying families for %(best_cac).0f each, against %(worst_cac).0f for %(worst)s. "
                    "Consider moving budget toward %(best)s on the platform.",
                    best=best["label"], best_cac=best["cac"], worst=worst["label"], worst_cac=worst["cac"]),
                    "sample": best["paying"] + worst["paying"]})
        for campaign in campaigns:
            if campaign["leads"] >= min_sample and not campaign["paying"]:
                tips.append({"level": "warning", "text": _(
                    "%(name)s brought %(leads)s leads and no paying family yet. Check the lead quality and the "
                    "follow-up before spending more.", name=campaign["label"], leads=campaign["leads"]),
                    "sample": campaign["leads"]})
        attendance = (data["kpis"].get("trial_attendance_rate") or {})
        if attendance.get("value") is not None and attendance.get("status") == "ok" and attendance["value"] < 0.6:
            tips.append({"level": "warning", "text": _(
                "Only %(rate).0f%% of booked trials were attended. Reminders before the trial usually help.",
                rate=attendance["value"] * 100), "sample": attendance.get("sample")})
        unknown = data["quality"].get("unknown_share")
        if unknown and unknown > 0.2:
            tips.append({"level": "info", "text": _(
                "%(share).0f%% of new customers have no known ad source. Add UTM parameters to every ad link and "
                "record the source when adding a customer by hand.", share=unknown * 100),
                "sample": (data["kpis"].get("unknown_share") or {}).get("denominator")})
        for tip in tips:
            tip["completeness"] = data["quality"]["score"]
        return tips[:6]


class WahyMarketingReport(models.AbstractModel):
    _name = "report.wahy_marketing_intelligence.report_dashboard"
    _description = "Marketing Intelligence PDF"

    @api.model
    def _get_report_values(self, docids, data=None):
        filters = (data or {}).get("filters") or {}
        values = self.env["wahy.mi.dashboard"].get_data(filters)
        definitions = values["definitions"]
        kpis = sorted(values["kpis"].items(), key=lambda item: definitions.get(item[0], {}).get("sequence", 999))
        return {"doc_ids": docids, "data": values, "kpis": kpis, "definitions": definitions,
                "company": self.env.company, "currency": self.env.company.currency_id}
