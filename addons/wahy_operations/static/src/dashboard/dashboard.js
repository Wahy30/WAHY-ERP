import { Component, onWillDestroy, onWillStart, proxy, usePlugin, useProps } from "@odoo/owl";
import { ORM } from "@web/core/orm_plugin";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const count = new Intl.NumberFormat("ar-EG-u-nu-latn", { maximumFractionDigits: 1 });
const date = new Intl.DateTimeFormat("ar-EG-u-nu-latn", { month: "short", day: "numeric", timeZone: "UTC" });
const civilDate = (value) => new Date(value + "T12:00:00Z");

export class WahyDashboard extends Component {
    static template = "wahy_operations.Dashboard";
    props = useProps();
    state = proxy({ data: null, start: "", end: "", teacher: "", currency: "", days: 30, loading: true, error: false });
    orm = usePlugin(ORM);

    setup() {
        this.action = useService("action");
        this.request = 0;
        onWillStart(() => this.load());
        onWillDestroy(() => this.request++);
    }

    async load() {
        const id = ++this.request;
        this.state.loading = true;
        this.state.error = false;
        try {
            const data = await this.orm.call("wahy.family", "dashboard_snapshot", [], {
                date_from: this.state.start || null,
                date_to: this.state.end || null,
                teacher_id: Number(this.state.teacher) || null,
            });
            if (id !== this.request) {
                return;
            }
            this.state.data = data;
            this.state.start = data.start;
            this.state.end = data.end;
            const currencies = data.finance?.currencies || [];
            if (!currencies.some(({ currency }) => currency === this.state.currency)) {
                this.state.currency = currencies[0]?.currency || "";
            }
        } catch {
            if (id === this.request) {
                this.state.error = true;
            }
        } finally {
            if (id === this.request) {
                this.state.loading = false;
            }
        }
    }

    setPeriod(days) {
        const end = civilDate(this.state.data.today);
        const start = new Date(end.getTime());
        start.setUTCDate(start.getUTCDate() - days + 1);
        this.state.start = start.toISOString().slice(0, 10);
        this.state.end = end.toISOString().slice(0, 10);
        this.state.days = days;
        return this.load();
    }

    setDate(which, event) {
        this.state[which] = event.target.value;
        this.state.days = 0;
    }

    setTeacher(event) {
        this.state.teacher = event.target.value;
        return this.load();
    }

    setCurrency(event) {
        this.state.currency = event.target.value;
    }

    format(item) {
        if (item.value === null) {
            return "—";
        }
        if (item.unit === "money") {
            return new Intl.NumberFormat("ar-EG-u-nu-latn", { style: "currency", currency: item.currency }).format(item.value);
        }
        const value = count.format(item.value);
        return item.unit === "percent" ? value + "٪" : item.unit === "hours" ? value + " س" : value;
    }

    shortDate(value) {
        return value ? date.format(civilDate(value)) : "—";
    }

    variation(item) {
        const difference = item.value - item.previous;
        return difference > 0 ? "+" + count.format(difference) : count.format(difference);
    }

    relative(value, maximum) {
        return maximum && value ? Math.max(3, Math.round(100 * Math.abs(value) / maximum)) + "%" : "0%";
    }

    max(items) {
        return Math.max(0, ...items.map((item) => Math.abs(item.value)));
    }

    get currency() {
        return this.state.data?.finance?.currencies.find((entry) => entry.currency === this.state.currency);
    }

    activityMax(buckets) {
        return Math.max(0, ...buckets.map(({ lessons, trials }) => lessons + trials));
    }

    openHealth() {
        return this.action.doAction("wahy_operations.action_health");
    }

    open(item, row = null) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: item.label,
            res_model: item.model,
            ...(row ? { res_id: row.id } : {}),
            views: row ? [[false, "form"]] : [[false, "list"], [false, "form"]],
            domain: item.domain,
            context: { create: false },
            target: "current",
        });
    }
}
registry.category("actions").add("wahy_operations.dashboard", WahyDashboard);
