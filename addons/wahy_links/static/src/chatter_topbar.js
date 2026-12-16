/** Give the icon-only View Activities button its name as a tooltip. Does nothing when that button isn't there. */
import { useEffect } from "@odoo/owl";
import { Chatter } from "@mail/chatter/web_portal_project/chatter";
import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";

patch(Chatter.prototype, {
    setup() {
        super.setup(...arguments);
        useEffect(() => {
            for (const button of document.querySelectorAll(".o-mail-Chatter-topbar .o_ChatterTopbar_button:not([title])")) {
                button.title = _t("View Activities");
                button.setAttribute("aria-label", button.title);
            }
            for (const button of document.querySelectorAll(".o-mail-Chatter-topbar .o-mail-Chatter-whatsapp:not([aria-label])")) {
                button.setAttribute("aria-label", button.title || "WhatsApp");
            }
        });
    },
});
