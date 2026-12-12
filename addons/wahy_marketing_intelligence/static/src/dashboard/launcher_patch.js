import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { WahyLauncher } from "@wahy_core/launcher/launcher";

patch(WahyLauncher.prototype, {
    get entries() {
        const entries = super.entries;
        const menu = this.menu.getAll().find((item) => item.xmlid === "wahy_marketing_intelligence.menu_mi_root");
        if (menu && menu.actionID && !entries.some((entry) => entry.xmlid === menu.xmlid)) {
            entries.push({ ...menu, icon: "campaign", hint: _t("Ad spend, customers and profit") });
        }
        return entries;
    },
});
