"""A sign-up link the reception or sales assistant sends in the chat.

The link carries only a random token. It proves the person filling the form is the one in that WhatsApp chat, so
the form completes that same family. It can't change the family's number or name, shows nothing the family gave
before, works once (used only when a form is sent successfully, so a WhatsApp link preview doesn't spend it), and
runs out after the days set in Settings.
"""
import secrets
from datetime import timedelta

from odoo import api, fields, models

PARAM_LINK_DAYS = "wahy_signup.link_days"


class SignupLink(models.Model):
    _name = "wahy.signup.link"
    _description = "Wahy: sign-up link sent in a chat"
    _order = "id desc"

    conversation_id = fields.Many2one("wahy.conversation", required=True, readonly=True, index=True,
                                      ondelete="cascade")
    family_id = fields.Many2one("wahy.family", required=True, readonly=True, index=True, ondelete="cascade")
    token = fields.Char(required=True, readonly=True, copy=False, groups="base.group_system")
    expires_at = fields.Datetime(required=True, readonly=True)
    used_at = fields.Datetime(readonly=True)
    signup_id = fields.Many2one("wahy.signup", readonly=True, ondelete="set null")

    _token_unique = models.Constraint("UNIQUE(token)", "Token already used.")

    @api.model
    def _wahy_days(self):
        days = self.env["ir.config_parameter"].sudo().get_int(PARAM_LINK_DAYS)
        return days if days > 0 else 7

    @api.model
    def _wahy_for_conversation(self, conv):
        """The chat's open link, or a new one. Returns the link (sudo)."""
        conv = conv.sudo()._inbox_anchor() if hasattr(conv, "_inbox_anchor") else conv.sudo()
        now = fields.Datetime.now()
        link = self.sudo().search([("conversation_id", "=", conv.id), ("used_at", "=", False),
                                   ("expires_at", ">", now + timedelta(hours=12))], limit=1)
        if not link:
            link = self.sudo().create({
                "conversation_id": conv.id, "family_id": conv.family_id.id,
                "token": secrets.token_urlsafe(24), "expires_at": now + timedelta(days=self._wahy_days())})
        return link

    def _wahy_url(self):
        self.ensure_one()
        base = self.env["ir.config_parameter"].sudo().get_str("web.base.url") or ""
        return f"{base.rstrip('/')}/join/t/{self.sudo().token}"

    @api.model
    def _wahy_chat_names(self, conv):
        """Student names the assistant took down in this chat (trial requests for a student not yet on file).
        Names of students already on file are never returned: the page must not show a family's saved data."""
        conv = conv.sudo()
        thread = conv.search(conv._thread_domain()) if hasattr(conv, "_thread_domain") else conv
        requests = self.env["wahy.agent.booking.request"].sudo().search(
            [("conversation_id", "in", thread.ids), ("child_id", "=", False), ("student_name", "!=", False)],
            order="id")
        return list(dict.fromkeys(" ".join(n.split())[:80] for n in requests.mapped("student_name") if n))

    def _wahy_prefill(self):
        """What the form may fill in from this chat: only details the family wrote in the chat itself (the unified
        analysis keeps each one only when it is in the message text, and the trial requests keep the names the
        family gave). Nothing saved on the family's file is sent to the page."""
        self.ensure_one()
        link = self.sudo()
        conv = link.conversation_id
        family = link.family_id
        known = {" ".join((c.name or "").split()).lower() for c in family.child_ids}
        result, students = {}, {}
        thread = conv.search(conv._thread_domain()) if conv and hasattr(conv, "_thread_domain") else conv
        if thread and "wahy_analysis_ids" in thread._fields:
            analyses = self.env["wahy.agent.analysis"].sudo().search(
                [("message_id", "in", thread.ids), ("declared", "!=", False)], order="id")
            for analysis in analyses:
                said = analysis.declared or {}
                for key in ("parent_name", "email"):
                    if said.get(key):
                        result[key] = said[key]
                for item in said.get("students") or []:
                    name = " ".join(str(item.get("name") or "").split())[:80]
                    if name and name.lower() not in known:
                        row = students.setdefault(name.lower(), {"name": name})
                        if item.get("age"):
                            row["age"] = item["age"]
        for name in self._wahy_chat_names(conv):
            if name.lower() not in known:
                students.setdefault(name.lower(), {"name": name})
        result["students"] = list(students.values())[:5]
        return result

    @api.model
    def _wahy_from_token(self, token):
        """A live, unused link for this token, or an empty recordset. Never tells why."""
        if not token or len(token) > 64:
            return self.browse()
        return self.sudo().search([("token", "=", token), ("used_at", "=", False),
                                   ("expires_at", ">", fields.Datetime.now())], limit=1)
