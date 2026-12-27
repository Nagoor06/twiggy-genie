"""Smoke-test the static GitHub build with real in-browser Python and synthetic speech."""
import os
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from .browser_check import SPEECH

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://localhost/twiggy-genie/"


def run():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or None)
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        # Serve repo files exclusively under a project subdirectory. Fail if the
        # demo tries to reach the server, submit credentials or use root paths.
        unexpected = []
        errors = []

        def static(route):
            url = route.request.url
            if url.startswith(BASE) and route.request.method == "GET":
                rel = urlsplit(url[len(BASE):]).path or "index.html"
                path = (ROOT / rel).resolve()
                if path.is_relative_to(ROOT) and path.is_file():
                    return route.fulfill(path=path)
            if url.startswith("https://cdn.jsdelivr.net/pyodide/v0.29.3/full/"):
                cache = os.getenv("PYODIDE_CACHE")
                if cache:
                    return route.fulfill(path=Path(cache) / Path(urlsplit(url).path).name,
                                         headers={"Access-Control-Allow-Origin": "*"})
                return route.continue_()
            unexpected.append(url)
            route.abort()

        ctx.route("**/*", static)
        page = ctx.new_page()
        page.add_init_script(SPEECH)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("console", lambda msg: print(msg.text, flush=True) if msg.type == "error" else None)
        page.goto(BASE)

        def ready():
            expect(page.locator("#nearby button").first).to_be_visible(timeout=125000)
            expect(page.locator(".mobile-prefs")).to_have_count(1)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

        ready()
        page.locator("#account").click()
        expect(page.locator("#auth")).to_be_hidden()
        page.keyboard.press("Escape")
        page.locator("[data-page=talk]").click()
        for phrase in ["show restaurants", "the second one", "only under 450", "first", "repeat that", "no"]:
            page.locator("#prompt").fill(phrase)
            page.locator("#send").click()
            page.wait_for_function("!busy")
        expect(page.locator(".receipt")).to_have_count(2)
        assert not page.evaluate("api('orders')")
        print("Contextual selection, repeat and refusal passed.", flush=True)

        page.locator("#mic").click()
        state = page.locator("#voice-state")

        def say(text, orders=0):
            expect(state).to_have_text("Listening", timeout=6000)
            page.wait_for_function("listening !== null")
            page.evaluate("words=>say(words)", text)
            expect(state).to_have_text("Speaking", timeout=12000)
            assert page.evaluate("listening === null && !overlap")
            assert len(page.evaluate("api('orders')")) == orders
            page.evaluate("readDone()")

        say("review cart")
        say("yes")
        say("how much")
        expect(page.locator(".reply").last).to_contain_text("Final check")
        say("confirm total", 1)
        expect(page.locator(".live")).to_be_visible()
        say("confirm total", 1)
        page.locator("#stop-voice").click()
        page.reload()
        ready()
        assert not page.evaluate("api('orders')")
        assert not page.evaluate("api('cart').then(c=>c.items)")
        assert not unexpected, unexpected
        assert not errors, errors
        print("Voice consent, duplicate protection, tracking, reload and static routing passed.")
        browser.close()


if __name__ == "__main__":
    run()
