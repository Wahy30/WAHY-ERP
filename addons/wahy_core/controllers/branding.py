"""Brand extension of the original Odoo PWA, without replacing its service worker."""
from io import BytesIO

from PIL import Image
from odoo import http
from odoo.http import request
from odoo.tools import file_open
from odoo.addons.web.controllers.webmanifest import WebManifest


class WahyWebManifest(WebManifest):
    def _get_webmanifest(self):
        manifest = super()._get_webmanifest()
        manifest.update({
            "short_name": "Wahy ERP",
            "theme_color": "#004335",
            "background_color": "#004335",
            "icons": [
                {"src": f"/wahy/icon/{size}.png", "sizes": f"{size}x{size}", "type": "image/png"}
                for size in (192, 512)
            ],
        })
        return manifest


class WahyIcons(http.Controller):
    @http.route("/wahy/icon/<int:size>.png", type="http", auth="public", methods=["GET"], readonly=True)
    def icon(self, size):
        if size not in (180, 192, 512):
            return request.not_found()
        company = request.env.company.sudo()
        if company.logo and not company.uses_default_logo:
            logo = Image.open(company.logo.open()).convert("RGBA")
        else:
            with file_open("wahy_core/static/img/wahy-logo.png", "rb") as source:
                logo = Image.open(source).convert("RGBA")
        logo.thumbnail((int(size * .82), int(size * .82)), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (size, size), "#004335")
        canvas.alpha_composite(logo, ((size - logo.width) // 2, (size - logo.height) // 2))
        output = BytesIO()
        canvas.convert("RGB").save(output, "PNG")
        return request.make_response(output.getvalue(), headers=[
            ("Content-Type", "image/png"), ("Cache-Control", "public, max-age=3600")
        ])
