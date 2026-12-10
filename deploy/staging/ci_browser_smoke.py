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
        manifest = context.request.get(BASE + "/web/manifest.webmanifest")
        assert manifest.ok
        assert manifest.json()["theme_color"] == "#004335"
        assert manifest.json()["name"] == "Wahy ERP"
        print("WAHY_STAGING_BROWSER_OK")
    finally:
        context.close()
        browser.close()
