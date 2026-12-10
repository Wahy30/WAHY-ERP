import { Component, useProps } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const sectionMenus = new Map([
    ["wahy_operations.menu_dashboard", "fa-tachometer"],
    ["wahy_operations.menu_sales", "fa-address-book"],
    ["wahy_operations.menu_education", "fa-graduation-cap"],
    ["wahy_operations.menu_teacher_workspace", "fa-graduation-cap"],
    ["wahy_operations.menu_reports", "fa-bar-chart"],
    ["wahy_operations.menu_settings", "fa-cog"],
]);

export class WahyLauncher extends Component {
    static template = "wahy_core.Launcher";
    props = useProps();

    setup() {
        this.menu = useService("menu");
    }

    get entries() {
        // Only include menus returned by the server for this user.
        // Actual model security is still enforced by Odoo on every RPC.
        const menus = new Map(
            this.menu.getAll().filter((item) => item.actionID).map((item) => [item.xmlid, item])
        );
        const sections = Array.from(sectionMenus).flatMap(([xmlid, icon]) => {
            if (xmlid === "wahy_operations.menu_teacher_workspace" && menus.has("wahy_operations.menu_education")) {
                return [];
            }
            const entry = menus.get(xmlid);
            return entry ? [{ ...entry, icon }] : [];
        });
        const teacherMenu = menus.get("wahy_teachers.menu_wahy_teachers");
        return sections.length || !teacherMenu ? sections : [{ ...teacherMenu, icon: "fa-users" }];
    }

    open(entry) {
        return this.menu.selectMenu(entry);
    }
}

registry.category("actions").add("wahy_core.launcher", WahyLauncher);
