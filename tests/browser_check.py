"""Optional Playwright checks. Run with python -m tests.browser_check."""
import os

from playwright.sync_api import expect, sync_playwright

from .runtime import running


def main():
    with running(TWIGGY_STEP_SECONDS="1") as client, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or None)
        for width, height in ((1440, 900), (390, 844)):
            page = browser.new_page(viewport={"width": width, "height": height})
            exceptions = []
            page.on("pageerror", lambda e: exceptions.append(str(e)))
            page.goto(str(client.base_url))
            expect(page.locator("#connected")).to_have_text("Connected to Twiggy MCP")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.get_by_role("button", name="Spicy & bold").click()
            confirm = page.get_by_role("button", name="Yes, place order")
            expect(confirm).to_be_enabled()
            expect(page.locator("#count")).to_have_text("1")
            page.locator(".trace summary").first.click()
            expect(page.locator(".trace").first).to_contain_text("preview_order")
            confirm.click()
            expect(page.locator(".live")).to_contain_text("Delivered",timeout=12000)
            expect(page.locator("#count")).to_have_text("0")
            page.locator("#location").click()
            page.locator("select[name=city]").select_option("Mumbai")
            page.get_by_role("button", name="Save preferences").click()
            expect(page.locator("#city")).to_have_text("Mumbai")
            assert not exceptions, exceptions
            page.close()
        browser.close()


if __name__ == "__main__":
    main()
