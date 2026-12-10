"""Actual staged stack through Caddy, using disposable CI credentials only."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

assert os.environ.get("CI") == "true"
assert os.environ["COMPOSE_PROJECT_NAME"] == "wahy-staging-ci"
BASE = "https://localhost"
ACTION = f"{BASE}/odoo/action-{int(os.environ['STAGING_ACTION_ID'])}"
NAME = "Synthetic staging teacher"
OUT = Path("browser-artifacts")
OUT.mkdir(exist_ok=True)

with sync_playwright() as p:
    browser = p.chromium.launch()
    # TLS chain/hostname were independently checked by curl with the temporary CA.
    # Chromium is not provisioned with that CI-only CA. No production exception.
    context = browser.new_context(
        ignore_https_errors=True,
        http_credentials={"username": os.environ["STAGING_GATE_USER"],
                          "password": os.environ["STAGING_GATE_PASSWORD"],
                          "origin": BASE},
        viewport={"width": 1440, "height": 900},
    )
    try:
        page = context.new_page()
        page.set_default_timeout(90_000)
        page.goto(BASE + "/web/login?db=wahy_staging", wait_until="domcontentloaded")
        expect(page.locator(".wahy-login-logo")).to_be_visible()
        page.locator("input[name=login]").fill("admin")
        page.locator("input[name=password]").fill(os.environ["STAGING_ADMIN_PASSWORD"])
        page.locator("button[type=submit]").click()
        expect(page.locator(".o_web_client")).to_be_visible(timeout=30_000)
        page.goto(ACTION, wait_until="domcontentloaded")
        expect(page.locator(".o_list_view")).to_be_visible()
        expect(page.locator(".o_main_navbar")).to_have_css("background-color", "rgb(0, 67, 53)")
        page.locator(".o_list_button_add").click()
        expect(page.locator(".o_form_view")).to_be_visible()
        page.locator('.o_field_widget[name="name"] input').fill(NAME)
        page.locator('.o_field_widget[name="max_weekly_minutes"] input').fill("240")
        page.locator(".o_form_button_save").click()
        expect(page.locator(".o_form_button_save")).to_be_hidden()
        page.goto(ACTION, wait_until="domcontentloaded")
        row = page.locator(".o_data_row").filter(has_text=NAME)
        expect(row).to_have_count(1)
        expect(row).to_contain_text("240")
        page.screenshot(path=str(OUT / "staging-teachers.png"))
        dashboard = f"{BASE}/odoo/action-{int(os.environ['STAGING_DASHBOARD_ID'])}"
        dashboard_errors = []
        page.on("pageerror", lambda error: dashboard_errors.append(str(error)))
        page.goto(dashboard, wait_until="domcontentloaded")
        board = page.locator("[data-wahy-dashboard]")
        try:
            expect(board.get_by_role("heading", name="لوحة قيادة الأكاديمية")).to_be_visible(timeout=25_000)
        except AssertionError:
            page.screenshot(path=str(OUT / "staging-dashboard-error.png"), full_page=True)
            errors = dashboard_errors + [page.locator("body").inner_text()[:1000]]
            for message in errors:
                for key in ("STAGING_GATE_PASSWORD", "STAGING_ADMIN_PASSWORD"):
                    message = message.replace(os.environ[key], "[redacted]")
                print("Dashboard browser diagnostics:", message[:1200], flush=True)
            raise
        expect(board.get_by_role("heading", name="الفوترة والتحصيل")).to_be_visible()
        expect(board.get_by_role("button", name="صافي الفوترة المرحّلة").filter(has_text="125")).to_be_visible()
        week = board.get_by_role("button", name="آخر 7 يوم")
        week.click()
        expect(week).to_have_attribute("aria-pressed", "true")
        expect(board.locator(".o_wahy_loading")).to_have_count(0)
        assert board.locator(".o_wahy_notice[role=alert]").count() == 0
        page.screenshot(path=str(OUT / "staging-dashboard.png"), full_page=True)
        page.set_viewport_size({"width": 390, "height": 844})
        assert board.evaluate("(el) => el.scrollWidth <= el.clientWidth + 2")
        page.screenshot(path=str(OUT / "staging-dashboard-mobile.png"), full_page=True)
        page.set_viewport_size({"width": 1440, "height": 900})
        board.get_by_role("button", name="العملاء النشطون").click()
        expect(page.locator(".o_data_row").filter(has_text="Synthetic dashboard customer")).to_have_count(1)
        print("WAHY_STAGING_DASHBOARD_OK")
        manifest = context.request.get(BASE + "/web/manifest.webmanifest")
        assert manifest.ok
        assert manifest.json()["theme_color"] == "#004335"
        assert manifest.json()["name"] == "Wahy ERP"
        print("WAHY_STAGING_BROWSER_OK")
    finally:
        context.close()
        browser.close()
