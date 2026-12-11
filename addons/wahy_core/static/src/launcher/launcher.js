import { Component, onWillStart, proxy, useProps, usePlugin } from "@odoo/owl";
import { ORM } from "@web/core/orm_plugin";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";

const sectionMenus = new Map([
    ["wahy_operations.menu_dashboard", { icon: "speed", hint: _t("Numbers at a glance") }],
    ["wahy_operations.menu_sales", { icon: "handshake", hint: _t("Families, trials and follow-ups") }],
    ["wahy_operations.menu_education", { icon: "school", hint: _t("Teachers, plans and lessons") }],
    ["wahy_operations.menu_teacher_workspace", { icon: "school", hint: _t("Your lessons and students") }],
    ["wahy_management.menu_finance", { icon: "payments", hint: _t("Payroll, deductions and invoices") }],
    ["wahy_management.menu_performance", { icon: "show_chart", hint: _t("Teacher KPIs") }],
    ["wahy_management.menu_automation", { icon: "calendar_clock", hint: _t("Actions planned ahead") }],
    ["wahy_operations.menu_reports", { icon: "bar_chart", hint: _t("Attendance and pipeline") }],
    ["wahy_operations.menu_settings", { icon: "settings", hint: _t("Preferences and rules") }],
]);

const FALLBACK_LOGO = "/wahy_core/static/img/wahy-logo.png";

export class WahyLauncher extends Component {
    static template = "wahy_core.Launcher";
    props = useProps();
    state = proxy({ insights: null, logoUrl: FALLBACK_LOGO });

    setup() {
        this.menu = useService("menu");
        this.actionService = useService("action");
        this.userName = user.name;
        this.orm = usePlugin(ORM);
        onWillStart(() => Promise.all([this.loadLogo(), this.loadInsights()]));
    }

    /** Show the current company's logo from Settings > Companies; Wahy's own logo if none is set. */
    async loadLogo() {
        const company = user.activeCompany;
        if (!company) {
            return;
        }
        try {
            const [record] = await this.orm.read("res.company", [company.id], ["uses_default_logo", "write_date"]);
            if (record && !record.uses_default_logo) {
                this.state.logoUrl = `/web/image/res.company/${company.id}/logo?unique=${encodeURIComponent(record.write_date)}`;
            }
        } catch {
            // Keep the Wahy logo.
        }
    }

    /** Extended by Wahy modules that provide live numbers. */
    async loadInsights() {}

    get greeting() {
        const hour = new Date().getHours();
        if (hour < 12) {
            return _t("Good morning");
        }
        return hour < 18 ? _t("Good afternoon") : _t("Good evening");
    }

    get dates() {
        const now = new Date();
        const locale = user.lang?.replace("_", "-") || "en-US";
        const safe = (options) => {
            try {
                return new Intl.DateTimeFormat(locale, options).format(now);
            } catch {
                return "";
            }
        };
        return {
            gregorian: safe({ weekday: "long", day: "numeric", month: "long", year: "numeric" }),
            hijri: safe({ calendar: "islamic-umalqura", day: "numeric", month: "long", year: "numeric" }),
        };
    }

    get entries() {
        // Only include menus returned by the server for this user.
        // Actual model security is still enforced by Odoo on every RPC.
        const menus = new Map(
            this.menu.getAll().filter((item) => item.actionID).map((item) => [item.xmlid, item])
        );
        const sections = Array.from(sectionMenus).flatMap(([xmlid, meta]) => {
            if (xmlid === "wahy_operations.menu_teacher_workspace" && menus.has("wahy_operations.menu_education")) {
                return [];
            }
            const entry = menus.get(xmlid);
            return entry ? [{ ...entry, ...meta }] : [];
        });
        const teacherMenu = menus.get("wahy_teachers.menu_wahy_teachers");
        return sections.length || !teacherMenu ? sections : [{ ...teacherMenu, icon: "group", hint: "" }];
    }

    open(entry) {
        return this.menu.selectMenu(entry);
    }

    openAction(action) {
        return this.actionService.doAction(action);
    }
}

registry.category("actions").add("wahy_core.launcher", WahyLauncher);
