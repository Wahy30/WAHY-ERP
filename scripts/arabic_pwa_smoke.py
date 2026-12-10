"""Verify native PWA identity and Arabic RTL in isolated CI."""
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

BASE = "http://127.0.0.1:8069"
ACTION = f"{BASE}/odoo/action-{int(os.environ['WAHY_TEACHER_ACTION_ID'])}"
OUT = Path("browser-artifacts")
OUT.mkdir(exist_ok=True)

with sync_playwright() as p:
    browser = p.chromium.launch()
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="ar")
    try:
        page = context.new_page()
        page.set_default_timeout(90_000)
        page.goto(f"{BASE}/web/login?db=wahy_ci&login=admin", wait_until="domcontentloaded")
        page.locator("input[name=login]").fill("admin")
        page.locator("input[name=password]").fill(os.environ["WAHY_BROWSER_PASSWORD"])
        page.locator("button[type=submit]").click()
        expect(page.locator(".o_web_client")).to_be_visible()
        manifest = context.request.get(f"{BASE}/web/manifest.webmanifest")
        assert manifest.ok, manifest.status
        data = manifest.json()
        assert data["name"] == "Wahy ERP", data.get("name")
        assert data["display"] == "standalone"
        assert data["start_url"] == "/odoo"
        assert data["theme_color"] == "#004335"
        for size in (192, 512):
            icon = context.request.get(f"{BASE}/wahy/icon/{size}.png")
            assert icon.ok and icon.headers["content-type"] == "image/png"
            raw = icon.body()
            assert raw[:8] == b"\x89PNG\r\n\x1a\n"
            assert int.from_bytes(raw[16:20], "big") == size
            assert int.from_bytes(raw[20:24], "big") == size
        page.goto(ACTION, wait_until="domcontentloaded")
        expect(page.locator(".o_list_view")).to_be_visible()
        expect(page.locator(".o_web_client")).to_have_css("direction", "rtl")
        expect(page.locator(".o_list_view")).to_contain_text("الحد الأسبوعي (بالدقائق)")
        expect(page.locator(".o_data_row").filter(has_text="Synthetic browser teacher")).to_be_visible()
        page.screenshot(path=str(OUT / "teacher-list-arabic-desktop.png"))
        mobile = browser.new_context(storage_state=context.storage_state(),
            viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, locale="ar")
        try:
            mp = mobile.new_page()
            mp.goto(ACTION, wait_until="domcontentloaded")
            expect(mp.locator(".o_list_view")).to_be_visible(timeout=90_000)
            expect(mp.locator(".o_web_client")).to_have_css("direction", "rtl")
            mp.screenshot(path=str(OUT / "teacher-list-arabic-mobile.png"))
        finally:
            mobile.close()
        print("WAHY_ARABIC_PWA_OK")
    finally:
        context.close()
        browser.close()
