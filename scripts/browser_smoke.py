"""Browser acceptance smoke test for disposable CI only."""
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

BASE = "http://127.0.0.1:8069"
ACTION = f"{BASE}/odoo/action-{int(os.environ['WAHY_TEACHER_ACTION_ID'])}"
NAME = "Synthetic browser teacher"
ARTIFACTS = Path("browser-artifacts")
ARTIFACTS.mkdir(exist_ok=True)


def check_list(page):
    page.goto(ACTION, wait_until="domcontentloaded")
    expect(page.locator(".o_list_view")).to_be_visible(timeout=90_000)


with sync_playwright() as p:
    browser = p.chromium.launch()
    desktop = browser.new_context(viewport={"width": 1440, "height": 900})
    page = desktop.new_page()
    page.set_default_timeout(45_000)
    page.on("pageerror", lambda error: print(f"BROWSER_PAGE_ERROR: {error}", flush=True))
    page.on("console", lambda msg: print(f"BROWSER_CONSOLE_ERROR: {msg.text}", flush=True) if msg.type == "error" else None)
    try:
        page.goto(f"{BASE}/web/login?db=wahy_ci", wait_until="domcontentloaded")
        page.locator("input[name=login]").fill("admin")
        page.locator("input[name=password]").fill(os.environ["WAHY_BROWSER_PASSWORD"])
        page.locator("button[type=submit]").click()
        expect(page.locator(".o_web_client")).to_be_visible(timeout=90_000)
        expect(page.locator(".o_main_navbar")).to_have_css("background-color", "rgb(0, 67, 53)")
        page.goto(f"{BASE}/odoo/action-{int(os.environ['WAHY_LAUNCHER_ACTION_ID'])}", wait_until="domcontentloaded")
        expect(page.locator(".wahy-launcher")).to_be_visible(timeout=20_000)
        tile = page.locator('.wahy-launcher [data-menu-xmlid="wahy_teachers.menu_wahy_teachers"]')
        expect(tile).to_be_visible()
        page.screenshot(path=str(ARTIFACTS / "wahy-launcher-desktop.png"))
        tile.click()
        expect(page.locator(".o_list_view")).to_be_visible()
        page.locator(".o_list_button_add").click()
        expect(page.locator(".o_form_view")).to_be_visible()
        page.locator('.o_field_widget[name="name"] input').fill(NAME)
        page.locator('.o_field_widget[name="max_weekly_minutes"] input').fill("180")
        page.locator(".o_form_button_save").click()
        expect(page.locator(".o_form_button_save")).to_be_hidden()
        check_list(page)
        row = page.locator(".o_data_row").filter(has_text=NAME)
        expect(row).to_have_count(1)
        expect(row).to_contain_text("180")
        page.screenshot(path=str(ARTIFACTS / "teacher-list-desktop.png"))
        row.click()
        expect(page.locator(".o_form_view")).to_be_visible()
        expect(page.locator('.o_field_widget[name="name"] input')).to_have_value(NAME)
        expect(page.get_by_text("Log note", exact=True).first).to_be_visible()
        page.reload(wait_until="domcontentloaded")
        expect(page.locator('.o_field_widget[name="name"] input')).to_have_value(NAME, timeout=90_000)
        page.screenshot(path=str(ARTIFACTS / "teacher-form-desktop.png"))
        mobile = browser.new_context(
            storage_state=desktop.storage_state(),
            viewport={"width": 390, "height": 844},
            is_mobile=True, has_touch=True, device_scale_factor=2,
        )
        try:
            mobile_page = mobile.new_page()
            mobile_page.set_default_timeout(45_000)
            check_list(mobile_page)
            expect(mobile_page.locator(".o_data_row").filter(has_text=NAME)).to_be_visible()
            mobile_page.screenshot(path=str(ARTIFACTS / "teacher-list-mobile.png"))
        finally:
            mobile.close()
        print("WAHY_NATIVE_BROWSER_OK")
    except Exception:
        page.screenshot(path=str(ARTIFACTS / "browser-failure.png"))
        print(f"BROWSER_FAILURE_URL: {page.url}", flush=True)
        raise
    finally:
        desktop.close()
        browser.close()
