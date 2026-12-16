/** Give the icon-only chat bar buttons their name as a tooltip (View Activities comes from another module with no
 * title). Watches the page because the bar is drawn after the record loads. Does nothing when the buttons aren't there. */
import { whenReady } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";

const SELECTOR = ".o-mail-Chatter-topbar .o_ChatterTopbar_button:not([title]), .o-mail-Chatter-topbar .o-mail-Chatter-whatsapp:not([aria-label])";

function nameButtons() {
    for (const button of document.querySelectorAll(SELECTOR)) {
        if (!button.title) {
            button.title = button.classList.contains("o-mail-Chatter-whatsapp") ? "WhatsApp" : _t("View Activities");
        }
        button.setAttribute("aria-label", button.title);
    }
}

whenReady(() => {
    nameButtons();
    new MutationObserver(() => {
        if (document.querySelector(SELECTOR)) {
            nameButtons();
        }
    }).observe(document.body, { childList: true, subtree: true });
});
