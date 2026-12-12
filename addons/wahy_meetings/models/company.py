import base64

import requests

from odoo import _, fields, models
from odoo.exceptions import UserError

TIMEOUT = 30
GOOGLE_MEET_SCOPE = "https://www.googleapis.com/auth/meetings.space.readonly"


class ResCompany(models.Model):
    _inherit = "res.company"

    wahy_meeting_default = fields.Selection(
        [("zoom", "Zoom"), ("meet", "Google Meet")], string="Default Lesson Meeting", default="zoom",
        help="Meeting service used when a lesson link is created without choosing one.")
    wahy_zoom_account_id = fields.Char(
        string="Zoom Account ID", groups="base.group_system",
        help="For a Zoom Server-to-Server app. When it is filled, the Client ID and Secret above are used with "
             "this account, and no Zoom sign-in is needed.")
    wahy_zoom_webhook_secret = fields.Char(
        string="Zoom Webhook Secret Token", groups="base.group_system",
        help="Secret Token from the Zoom app's Event Subscriptions. Zoom then tells the system the moment "
             "the teacher and the student join or leave each lesson.")
    wahy_zoom_webhook_url = fields.Char(string="Zoom Webhook Address", compute="_compute_wahy_zoom_webhook_url")

    def _compute_wahy_zoom_webhook_url(self):
        base = self.env["ir.config_parameter"].sudo().get_param("web.base.url", "")
        for company in self:
            company.wahy_zoom_webhook_url = base.rstrip("/") + "/wahy/zoom/webhook"

    def _wahy_zoom_token(self):
        """Fresh Zoom access token. Zoom replaces the refresh token on every refresh, so keep the new one."""
        company = self.sudo()
        if not (company.zoom_client and company.zoom_client_secret
                and (company.wahy_zoom_account_id or company.zoom_company_refresh_token)):
            raise UserError(_("Connect Zoom first: Settings > Companies > Zoom."))
        basic = base64.b64encode(f"{company.zoom_client}:{company.zoom_client_secret}".encode()).decode()
        if company.wahy_zoom_account_id:
            payload = {"grant_type": "account_credentials", "account_id": company.wahy_zoom_account_id}
        else:
            payload = {"grant_type": "refresh_token", "refresh_token": company.zoom_company_refresh_token}
        response = requests.post("https://zoom.us/oauth/token", timeout=TIMEOUT, data=payload,
                                 headers={"Authorization": "Basic " + basic})
        data = response.json() if response.content else {}
        if not data.get("access_token"):
            raise UserError(_("Zoom refused the connection. Connect Zoom again from the company settings."))
        if not company.wahy_zoom_account_id:
            company.write({
                "zoom_company_access_token": data["access_token"],
                "zoom_company_refresh_token": data.get("refresh_token") or company.zoom_company_refresh_token,
            })
        return data["access_token"]

    def _wahy_google_token(self):
        company = self.sudo()
        if not (company.hangout_client_id and company.hangout_client_secret and company.hangout_company_refresh_token):
            raise UserError(_("Connect Google Meet first: Settings > Companies > Google Meet."))
        company.action_google_meet_company_refresh_token()
        return company.hangout_company_access_token

    def action_google_meet_company_authenticate(self):
        """Also ask Google for read access to Meet attendance records."""
        action = super().action_google_meet_company_authenticate()
        if action.get("url") and GOOGLE_MEET_SCOPE not in action["url"]:
            action["url"] = action["url"].replace("&state=", "+" + GOOGLE_MEET_SCOPE + "&state=", 1)
        return action
