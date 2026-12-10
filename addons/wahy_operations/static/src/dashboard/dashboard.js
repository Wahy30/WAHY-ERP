import { Component, onWillStart, usePlugin, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { ORM } from "@web/core/orm_plugin";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const metrics = [
    {
        menu: "wahy_operations.menu_families",
        model: "wahy.family",
        label: _t("Active Customers"),
        domain: [],
    },
    {
        menu: "wahy_operations.menu_trials",
        model: "wahy.session",
        label: _t("Booked Trials"),
        domain: [["kind", "=", "trial"], ["state", "=", "booked"]],
    },
    {
        menu: "wahy_operations.menu_subscriptions",
        model: "wahy.subscription",
        label: _t("Active Subscriptions"),
        domain: [["state", "=", "active"]],
    },
    {
        menu: "wahy_operations.menu_lessons",
        model: "wahy.session",
        label: _t("Scheduled Lessons"),
        domain: [["kind", "=", "lesson"], ["state", "=", "scheduled"]],
    },
    {
        menu: "wahy_operations.menu_followups",
        model: "wahy.followup",
        label: _t("Open Follow-up Tasks"),
        domain: [["state", "=", "open"]],
    },
];

export class WahyDashboard extends Component {
    static template = "wahy_operations.Dashboard";
    props = useProps();

    setup() {
        this.menu = useService("menu");
        this.action = useService("action");
        const orm = usePlugin(ORM);
        onWillStart(async () => {
            const menusByXmlId = new Map(this.menu.getAll().map((entry) => [entry.xmlid, entry]));
            this.metrics = await Promise.all(
                metrics.filter(({ menu }) => menusByXmlId.has(menu)).map(async (metric) => ({
                    ...metric,
                    count: await orm.searchCount(metric.model, metric.domain),
                }))
            );
        });
    }

    open(metric) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: metric.label,
            res_model: metric.model,
            views: [[false, "list"], [false, "form"]],
            domain: metric.domain,
            context: { create: false },
            target: "current",
        });
    }
}

registry.category("actions").add("wahy_operations.dashboard", WahyDashboard);
