"""The reception and sales assistants can read a sign-up link for the chat; after-sales can't.

Like every other source, it goes through the context assembly with its own read time and status, so the agent's
instructions in Settings decide when to send it. A family that already confirmed its registration gets none.
"""
from odoo import fields, models

from odoo.addons.wahy_inbox_agents.models import context as ctx

ctx.SOURCES["signup_link"] = ("wahy.signup.link", "url (one-time link for this chat), expires_at", False, False)
for _role in ("reception", "sales"):
    if "signup_link" not in ctx.ROLE_SOURCES[_role]:
        ctx.ROLE_SOURCES[_role] = ctx.ROLE_SOURCES[_role] + ("signup_link",)


class AgentContext(models.AbstractModel):
    _inherit = "wahy.agent.context"

    def _read_signup_link(self, conv, student):
        if not self.env["wahy.signup"]._wahy_enabled():
            return ctx.EMPTY, None, []
        if conv.family_id.sudo().registration_state == "verified":
            return ctx.EMPTY, None, []
        link = self.env["wahy.signup.link"]._wahy_for_conversation(conv)
        return ctx.OK, {"url": link._wahy_url(), "expires_at": fields.Datetime.to_string(link.expires_at)}, []
