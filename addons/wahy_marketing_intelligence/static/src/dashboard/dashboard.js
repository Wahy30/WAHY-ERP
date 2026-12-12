import { Component, onWillStart, proxy, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { localization } from "@web/core/l10n/localization";
import { registry } from "@web/core/registry";
import { useChart } from "@web/core/utils/chart_hook";
import { useService } from "@web/core/utils/hooks";
import { formatMonetary } from "@web/views/fields/formatters";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

const GOLD = "#c8a15a";
const EMERALD = "#004335";
const CARD_GROUPS = [
    {
        title: _t("Acquisition"),
        codes: ["total_ad_spend", "new_leads", "cpl", "cpql", "cost_per_message", "cac_family", "cac_student", "cac_full"],
    },
    {
        title: _t("Funnel"),
        codes: ["trials_booked", "trials_attended", "cost_per_trial", "cost_per_attended_trial", "trial_attendance_rate",
            "trial_to_paid", "lead_to_paid", "paying_families", "paying_students"],
    },
    {
        title: _t("Revenue and profit"),
        codes: ["contracted_revenue", "invoiced_revenue", "collected_revenue", "net_revenue", "refunds", "discounts",
            "service_cost", "gross_profit", "contribution_margin", "contribution_margin_pct", "net_profit"],
    },
    {
        title: _t("Return and lifetime"),
        codes: ["roas", "marketing_roi", "ltv", "ltv_cac", "cac_payback_months", "arpf", "arps",
            "retention_rate", "churn_rate", "renewal_rate", "unknown_share"],
    },
];
const HEADLINE = ["total_ad_spend", "net_revenue", "roas", "cac_student", "cac_family", "new_leads",
    "trials_booked", "trials_attended", "paying_families", "contribution_margin"];

function isoDate(date) {
    return date.toISOString().slice(0, 10);
}

export class WahyMarketingDashboard extends Component {
    static template = "wahy_marketing_intelligence.Dashboard";
    props = useProps(standardActionServiceProps);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        const today = new Date();
        const start = new Date(today.getTime() - 29 * 86400000);
        this.state = proxy({
            loading: true,
            data: null,
            showDefinitions: false,
            showFilters: window.innerWidth >= 768,
            tab: "campaigns",
            filters: {
                date_from: isoDate(start), date_to: isoDate(today), model: false,
                platforms: [], account_ids: [], campaign_ids: [], country_ids: [], owner_ids: [], program_ids: [],
            },
        });
        this.isRtl = localization.direction === "rtl";
        this.chart = useChart(() => this.chartConfig());
        onWillStart(() => this.load());
    }

    async load() {
        this.state.loading = true;
        try {
            this.state.data = await this.orm.call("wahy.mi.dashboard", "get_data", [this.state.filters]);
            if (!this.state.filters.model) {
                this.state.filters.model = this.state.data.filters.model;
            }
        } finally {
            this.state.loading = false;
        }
    }

    // -- filters -------------------------------------------------------------
    setDate(field, ev) {
        this.state.filters[field] = ev.target.value;
        this.load();
    }
    setPreset(days) {
        const end = new Date();
        this.state.filters.date_to = isoDate(end);
        this.state.filters.date_from = isoDate(new Date(end.getTime() - (days - 1) * 86400000));
        this.load();
    }
    setModel(ev) {
        this.state.filters.model = ev.target.value;
        this.load();
    }
    setSelect(field, ev) {
        const value = ev.target.value;
        const numeric = field !== "platforms";
        this.state.filters[field] = value ? [numeric ? parseInt(value, 10) : value] : [];
        this.load();
    }
    selected(field) {
        const values = this.state.filters[field];
        return values && values.length ? String(values[0]) : "";
    }
    isSelected(field, id) {
        return this.selected(field) === String(id);
    }
    toggleFilters() {
        this.state.showFilters = !this.state.showFilters;
    }
    toggleDefinitions() {
        this.state.showDefinitions = !this.state.showDefinitions;
    }
    setTab(tab) {
        this.state.tab = tab;
    }
    get definitionCodes() {
        return Object.keys(this.data.kpis || {});
    }
    funnelWidth(step) {
        return `width:${Math.max(6, (step.value / this.funnelMax) * 100)}%`;
    }
    countryWidth(row) {
        return `width:${(row.leads / this.countryMax) * 100}%`;
    }
    cardTitle(code) {
        const kpi = this.kpi(code) || {};
        return this.definition(code).formula + (kpi.note ? `\n${kpi.note}` : "");
    }
    clearFilters() {
        Object.assign(this.state.filters, {
            platforms: [], account_ids: [], campaign_ids: [], country_ids: [], owner_ids: [], program_ids: [],
        });
        this.load();
    }

    // -- formatting ------------------------------------------------------------
    get data() {
        return this.state.data || {};
    }
    get currencyId() {
        return this.data.currency_id;
    }
    definition(code) {
        return (this.data.definitions || {})[code] || { name: code, unit: "number", formula: "" };
    }
    kpi(code) {
        return (this.data.kpis || {})[code];
    }
    money(value) {
        if (value === null || value === undefined) {
            return "—";
        }
        return formatMonetary(value, { currencyId: this.currencyId, digits: [16, value >= 1000 ? 0 : 2] });
    }
    format(code, value) {
        if (value === null || value === undefined) {
            return "—";
        }
        const unit = this.definition(code).unit;
        if (unit === "money") {
            return this.money(value);
        }
        if (unit === "percent") {
            return `${(value * 100).toFixed(1)}%`;
        }
        if (unit === "ratio") {
            return `${value.toFixed(2)}×`;
        }
        if (unit === "months") {
            return `${value.toFixed(1)} ${_t("months")}`;
        }
        return Number.isInteger(value) ? value.toLocaleString() : value.toFixed(2);
    }
    percent(value) {
        return value === null || value === undefined ? "—" : `${(value * 100).toFixed(1)}%`;
    }
    ratio(value) {
        return value === null || value === undefined ? "—" : `${value.toFixed(2)}×`;
    }
    trend(code) {
        const kpi = this.kpi(code);
        if (!kpi || kpi.change === null || kpi.change === undefined) {
            return null;
        }
        const good = this.definition(code).higher_is_better ? kpi.change >= 0 : kpi.change <= 0;
        return {
            text: `${kpi.change >= 0 ? "▲" : "▼"} ${Math.abs(kpi.change * 100).toFixed(0)}%`,
            cls: good ? "o_wahy_mi_up" : "o_wahy_mi_down",
        };
    }
    groupCodes(group) {
        return group.codes.filter((code) => this.kpi(code));
    }
    get headline() {
        return HEADLINE.filter((code) => this.kpi(code));
    }
    get cardGroups() {
        return CARD_GROUPS.filter((group) => this.groupCodes(group).length);
    }
    get funnelMax() {
        return Math.max(1, ...(this.data.funnel || []).map((step) => step.value));
    }
    get bestCampaigns() {
        return (this.data.campaigns || []).filter((c) => c.spend).slice().sort((a, b) =>
            (b.profit ?? -(b.cac ?? 1e12)) - (a.profit ?? -(a.cac ?? 1e12))).slice(0, 5);
    }
    get worstCampaigns() {
        return (this.data.campaigns || []).filter((c) => c.spend).slice().sort((a, b) =>
            (a.profit ?? -(a.cac ?? 1e12)) - (b.profit ?? -(b.cac ?? 1e12))).slice(0, 5);
    }
    get breakdownRows() {
        return this.data[this.state.tab] || [];
    }
    get countryMax() {
        return Math.max(1, ...(this.data.countries || []).map((c) => c.leads));
    }
    get qualityClass() {
        const score = this.data.quality?.score ?? 0;
        return score >= 80 ? "text-success" : score >= 50 ? "text-warning" : "text-danger";
    }
    stateLabel(state) {
        return {
            ok: _t("Connected"), not_connected: _t("Not connected"), expired: _t("Expired"),
            permission: _t("Missing permission"), error: _t("Error"),
        }[state] || state;
    }

    // -- chart -----------------------------------------------------------------
    chartConfig() {
        const series = this.data.series || { labels: [], spend: [], revenue: [], leads: [] };
        const datasets = [];
        if (series.spend?.length) {
            datasets.push({ type: "bar", label: _t("Ad spend"), data: series.spend, backgroundColor: GOLD, borderRadius: 6, yAxisID: "y" });
        }
        if (series.revenue?.length) {
            datasets.push({ type: "line", label: _t("Collected from ad customers"), data: series.revenue, borderColor: EMERALD,
                backgroundColor: "rgba(0, 67, 53, 0.12)", fill: true, tension: 0.35, yAxisID: "y" });
        }
        datasets.push({ type: "line", label: _t("New leads"), data: series.leads, borderColor: "#8a6d3b",
            borderDash: [6, 4], tension: 0.3, yAxisID: "y1" });
        return {
            type: "bar",
            data: { labels: series.labels, datasets },
            options: {
                maintainAspectRatio: false,
                responsive: true,
                interaction: { mode: "index", intersect: false },
                plugins: { legend: { position: "bottom", rtl: this.isRtl } },
                scales: {
                    x: { reverse: this.isRtl, grid: { display: false } },
                    y: { position: this.isRtl ? "right" : "left", beginAtZero: true },
                    y1: { position: this.isRtl ? "left" : "right", beginAtZero: true, grid: { drawOnChartArea: false } },
                },
            },
        };
    }

    // -- drill down ------------------------------------------------------------
    openKpi(code) {
        const kpi = this.kpi(code);
        if (!kpi || !kpi.domain) {
            return;
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: this.definition(code).name,
            res_model: kpi.model,
            domain: kpi.domain,
            views: [[false, "list"], [false, "pivot"], [false, "form"]],
        });
    }
    openFunnel(step) {
        if (step.domain) {
            this.action.doAction({
                type: "ir.actions.act_window", name: step.label, res_model: "wahy.mi.journey", domain: step.domain,
                views: [[false, "list"], [false, "form"]],
            });
        }
    }
    openRow(dimension, row) {
        const prefix = this.state.filters.model || "first";
        const field = { campaigns: `${prefix}_campaign_id`, ads: `${prefix}_ad_id`, countries: "country_id",
            owners: "owner_id", platforms: `${prefix}_platform` }[dimension];
        if (!field) {
            return;
        }
        const domain = [["acquired_on", ">=", this.state.filters.date_from], ["acquired_on", "<=", this.state.filters.date_to],
            [field, "=", row.key || false]];
        this.action.doAction({
            type: "ir.actions.act_window", name: row.label, res_model: "wahy.mi.journey", domain,
            views: [[false, "list"], [false, "pivot"], [false, "form"]],
        });
    }
    openAction(xmlid) {
        this.action.doAction(xmlid);
    }

    // -- export ----------------------------------------------------------------
    exportExcel() {
        const filters = encodeURIComponent(JSON.stringify(this.state.filters));
        window.open(`/wahy/mi/export.xlsx?filters=${filters}`, "_blank");
    }
    exportPdf() {
        this.action.doAction({
            type: "ir.actions.report", report_type: "qweb-pdf",
            report_name: "wahy_marketing_intelligence.report_dashboard",
            data: { filters: this.state.filters },
        });
    }
}

registry.category("actions").add("wahy_marketing_intelligence.dashboard", WahyMarketingDashboard);
