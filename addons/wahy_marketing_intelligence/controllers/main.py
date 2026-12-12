import hmac
import io
import json
import os

from odoo import _, fields, http
from odoo.http import request
from odoo.http.stream import content_disposition

MAX_PAYLOAD = 32 * 1024
LEAD_FIELDS = ("utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term", "campaign_id", "adset_id",
               "ad_id", "fbclid", "gclid", "gbraid", "wbraid", "ttclid", "sccid", "landing_page")


class WahyMarketingController(http.Controller):

    @http.route("/wahy/mi/lead", type="http", auth="public", methods=["POST"], csrf=False,
                max_content_length=MAX_PAYLOAD)
    def website_lead(self):
        """Website registration forms post the visitor's name, phone and link parameters here.
        Disabled unless WAHY_MI_LEAD_SECRET is set on the server; the form backend sends it in
        the X-Wahy-Secret header. The lead is matched to an existing customer by phone."""
        secret = os.environ.get("WAHY_MI_LEAD_SECRET")
        if not secret:
            raise request.not_found()
        if not hmac.compare_digest(request.httprequest.headers.get("X-Wahy-Secret", ""), secret):
            return request.make_json_response({"status": "unauthorized"}, status=401)
        try:
            payload = json.loads(request.httprequest.get_data() or b"{}")
        except (ValueError, RecursionError):
            return request.make_json_response({"status": "invalid_json"}, status=400)
        if not isinstance(payload, dict):
            return request.make_json_response({"status": "invalid_json"}, status=400)
        from odoo.addons.wahy_respondio.models.conversation import normalized_phone
        phone = normalized_phone(str(payload.get("phone") or ""))
        name = str(payload.get("name") or "").strip()[:120]
        if not phone or not name:
            return request.make_json_response({"status": "missing_name_or_phone"}, status=422)
        env = request.env(su=True)
        families = env["wahy.family"].search([("respondio_phone", "=", phone)], limit=2)
        if len(families) > 1:
            return request.make_json_response({"status": "ambiguous_phone"}, status=409)
        created = False
        if not families:
            families = env["wahy.family"].create({"name": name, "phone": phone, "notes": _("Website form")})
            created = True
        params = {key: payload.get(key) for key in LEAD_FIELDS}
        env["wahy.mi.touchpoint"]._from_params(families, params, "website")
        return request.make_json_response({"status": "created" if created else "matched"})

    @http.route("/wahy/mi/export.xlsx", type="http", auth="user", methods=["GET"])
    def export_xlsx(self, filters=None):
        import xlsxwriter
        try:
            filters = json.loads(filters or "{}")
        except ValueError:
            filters = {}
        data = request.env["wahy.mi.dashboard"].get_data(filters)
        output = io.BytesIO()
        book = xlsxwriter.Workbook(output, {"in_memory": True})
        title = book.add_format({"bold": True, "font_color": "#004335", "font_size": 14})
        head = book.add_format({"bold": True, "bg_color": "#F5EBD7", "border": 1})
        money = book.add_format({"num_format": "#,##0.00"})
        pct = book.add_format({"num_format": "0.0%"})
        rtl = request.env.user.lang and request.env.user.lang.startswith("ar")

        sheet = book.add_worksheet(_("KPIs")[:31])
        sheet.right_to_left() if rtl else None
        sheet.write(0, 0, _("Marketing Intelligence %(start)s to %(end)s", start=data["filters"]["date_from"],
                            end=data["filters"]["date_to"]), title)
        headers = [_("KPI"), _("Value"), _("Previous period"), _("Sample"), _("Status"), _("Formula")]
        for col, label in enumerate(headers):
            sheet.write(2, col, label, head)
        row = 3
        definitions = data["definitions"]
        for code, kpi in sorted(data["kpis"].items(), key=lambda item: definitions.get(item[0], {}).get("sequence", 99)):
            definition = definitions.get(code, {})
            fmt = pct if definition.get("unit") == "percent" else money
            sheet.write(row, 0, definition.get("name", code))
            if kpi["value"] is not None:
                sheet.write_number(row, 1, kpi["value"], fmt)
            if kpi.get("previous") is not None:
                sheet.write_number(row, 2, kpi["previous"], fmt)
            sheet.write(row, 3, kpi.get("sample") if kpi.get("sample") is not None else "")
            sheet.write(row, 4, kpi["status"])
            sheet.write(row, 5, definition.get("formula", ""))
            row += 1
        sheet.set_column(0, 0, 34)
        sheet.set_column(1, 4, 16)
        sheet.set_column(5, 5, 60)

        for name, rows in ((_("Campaigns"), data["campaigns"]), (_("Platforms"), data["platforms"]),
                           (_("Countries"), data["countries"]), (_("Sales owners"), data["owners"])):
            sheet = book.add_worksheet(name[:31])
            sheet.right_to_left() if rtl else None
            columns = [("label", _("Name")), ("spend", _("Spend")), ("leads", _("Leads")), ("trials", _("Trials")),
                       ("attended", _("Attended")), ("paying", _("Paying families")), ("students", _("Students")),
                       ("cac", _("CAC")), ("net_collected", _("Net collected")), ("roas", _("ROAS")),
                       ("profit", _("Profit after ads"))]
            for col, (_key, label) in enumerate(columns):
                sheet.write(0, col, label, head)
            for r, item in enumerate(rows, start=1):
                for col, (key, _label) in enumerate(columns):
                    value = item.get(key)
                    if isinstance(value, (int, float)):
                        sheet.write_number(r, col, value, money if key not in ("leads", "trials", "attended", "paying", "students") else None)
                    elif value is not None:
                        sheet.write(r, col, str(value))
            sheet.set_column(0, 0, 36)
            sheet.set_column(1, len(columns), 14)

        sheet = book.add_worksheet(_("Cohorts")[:31])
        cols = ["month", "families", "paying", "spend", "d30", "d90", "d180", "d365"]
        for col, label in enumerate([_("Month"), _("Families"), _("Paying"), _("Spend"), "30", "90", "180", "365"]):
            sheet.write(0, col, label, head)
        for r, item in enumerate(data["cohorts"], start=1):
            for col, key in enumerate(cols):
                value = item.get(key)
                if value is not None:
                    sheet.write(r, col, value)
        book.close()
        file_name = "wahy-marketing-%s.xlsx" % fields.Date.context_today(request.env.user)
        return request.make_response(output.getvalue(), headers=[
            ("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            ("Content-Disposition", content_disposition(file_name)),
        ])
