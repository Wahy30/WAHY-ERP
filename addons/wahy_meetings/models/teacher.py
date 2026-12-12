import base64
import hashlib
import hmac
from urllib.parse import urlencode

import requests

from odoo import _, fields, models
from odoo.exceptions import AccessError, UserError

TIMEOUT = 30


class WahyTeacher(models.Model):
    _inherit = "wahy.teacher"

    wahy_zoom_refresh_token = fields.Char(groups="base.group_system", copy=False)
    wahy_zoom_account = fields.Char(string="Own Zoom Account", readonly=True, copy=False,
                                    help="Lessons of this teacher are created on this Zoom account.")

    # Connecting the teacher's own (free) Zoom account -----------------------
    def _wahy_zoom_state(self):
        self.ensure_one()
        secret = self.env["ir.config_parameter"].sudo().get_str("database.secret") or ""
        digest = hmac.new(secret.encode(), f"teacher-{self.id}".encode(), hashlib.sha256).hexdigest()[:32]
        return f"{self.id}.{digest}"

    def _wahy_zoom_redirect(self):
        base = self.env["ir.config_parameter"].sudo().get_str("web.base.url") or ""
        return base.rstrip("/") + "/wahy/zoom/teacher"

    def _wahy_check_own_or_manager(self):
        self.ensure_one()
        manager = self.env.user.has_group("wahy_core.group_wahy_management") or self.env.user.has_group(
            "wahy_core.group_wahy_owner") or self.env.user.has_group("base.group_system")
        if not manager and self.sudo().user_id != self.env.user:
            raise AccessError(_("Only the teacher or the management can connect this Zoom account."))

    def action_connect_zoom(self):
        self._wahy_check_own_or_manager()
        company = self.env.company.sudo()
        if not company.zoom_client:
            raise UserError(_("Add the Zoom app's Client ID and Secret in the company settings first."))
        query = urlencode({"response_type": "code", "client_id": company.zoom_client,
                           "redirect_uri": self._wahy_zoom_redirect(), "state": self._wahy_zoom_state()})
        return {"type": "ir.actions.act_url", "url": "https://zoom.us/oauth/authorize?" + query, "target": "self"}

    def action_disconnect_zoom(self):
        self._wahy_check_own_or_manager()
        self.sudo().write({"wahy_zoom_refresh_token": False, "wahy_zoom_account": False})
        return True

    def _wahy_zoom_post_token(self, payload):
        company = self.env.company.sudo()
        basic = base64.b64encode(f"{company.zoom_client}:{company.zoom_client_secret}".encode()).decode()
        response = requests.post("https://zoom.us/oauth/token", timeout=TIMEOUT, data=payload,
                                 headers={"Authorization": "Basic " + basic})
        return response.json() if response.content else {}

    def _wahy_zoom_finish_connect(self, code):
        self.ensure_one()
        data = self._wahy_zoom_post_token({"grant_type": "authorization_code", "code": code,
                                           "redirect_uri": self._wahy_zoom_redirect()})
        if not data.get("access_token"):
            raise UserError(_("Zoom did not accept the connection. Try again."))
        me = requests.get("https://api.zoom.us/v2/users/me", timeout=TIMEOUT,
                          headers={"Authorization": "Bearer " + data["access_token"]})
        info = me.json() if me.content else {}
        self.sudo().write({"wahy_zoom_refresh_token": data.get("refresh_token"),
                           "wahy_zoom_account": info.get("email") or info.get("id") or _("Connected")})

    def _wahy_zoom_token(self):
        """Fresh token for the teacher's own Zoom account; Zoom replaces the refresh token each time."""
        self.ensure_one()
        teacher = self.sudo()
        if not teacher.wahy_zoom_refresh_token:
            return False
        data = self._wahy_zoom_post_token({"grant_type": "refresh_token",
                                           "refresh_token": teacher.wahy_zoom_refresh_token})
        if not data.get("access_token"):
            raise UserError(_("%s's Zoom connection has stopped. Ask the teacher to connect Zoom again.",
                              teacher.name))
        teacher.wahy_zoom_refresh_token = data.get("refresh_token") or teacher.wahy_zoom_refresh_token
        return data["access_token"]


class WahyTeacherLogin(models.Model):
    _inherit = "wahy.teacher"

    wahy_has_login = fields.Boolean(string="Has Odoo Login", compute="_compute_wahy_has_login",
                                    search="_search_wahy_has_login")

    def _compute_wahy_has_login(self):
        for teacher in self:
            teacher.wahy_has_login = bool(teacher.sudo().user_id)

    def _search_wahy_has_login(self, operator, value):
        with_login = self.sudo().search([("user_id", "!=", False)]).ids
        values = value if isinstance(value, (list, tuple, set)) else [value]
        wanted = {bool(v) for v in values}
        if operator in ("!=", "not in"):
            wanted = {True, False} - wanted
        if wanted == {True, False}:
            return []
        return [("id", "in" if True in wanted else "not in", with_login)]

    def action_create_teacher_login(self):
        """Give the teacher an Odoo login with the Teacher role, so meetings can recognize them.
        No email is sent; the manager sets or sends the password afterwards."""
        self._wahy_check_own_or_manager()
        for teacher in self.sudo():
            if teacher.user_id:
                continue
            if not teacher.email:
                raise UserError(_("Add %s's email on the teacher profile first; it becomes their login.",
                                  teacher.name))
            Users = self.env["res.users"].with_context(no_reset_password=True, mail_create_nosubscribe=True)
            existing = Users.with_context(active_test=False).search([("login", "=", teacher.email.strip().lower())],
                                                                    limit=1)
            if existing:
                raise UserError(_("The login %s is already used by another account.", teacher.email))
            user = Users.create({
                "name": teacher.name, "login": teacher.email.strip().lower(), "email": teacher.email,
                "group_ids": [(6, 0, [self.env.ref("base.group_user").id,
                                      self.env.ref("wahy_core.group_wahy_teacher").id])],
            })
            teacher.user_id = user
        return True
