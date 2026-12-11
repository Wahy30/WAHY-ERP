import { patch } from "@web/core/utils/patch";
import { WahyLauncher } from "@wahy_core/launcher/launcher";

patch(WahyLauncher.prototype, {
    async loadInsights() {
        try {
            this.state.insights = await this.orm.call("wahy.session", "wahy_home_snapshot", []);
        } catch {
            // The home page stays usable without live numbers.
            this.state.insights = null;
        }
    },
});
