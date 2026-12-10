import { Component, useProps } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

export class WahyLauncher extends Component {
    static template = "wahy_core.Launcher";
    props = useProps();

    setup() {
        this.menu = useService("menu");
    }

    get entries() {
        // Only include menus returned by the server for this user.
        // Actual model security is still enforced by Odoo on every RPC.
        return this.menu.getAll().filter(
            (item) => item.xmlid === "wahy_teachers.menu_wahy_teachers" && item.actionID
        );
    }

    open(entry) {
        return this.menu.selectMenu(entry);
    }
}

registry.category("actions").add("wahy_core.launcher", WahyLauncher);
