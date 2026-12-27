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

        page.reload()
        ready()
        page.locator("[data-page=talk]").click()
        # Exercise the shared UI buttons themselves. An option selection skips
        # the get_menu step used by a direct recommendation.
        def settle():
            page.wait_for_function("!busy")
            expect(page.locator(".reply").last).not_to_contain_text("couldn’t finish")
            assert not errors, errors

        def type_turn(text):
            page.locator("#prompt").fill(text)
            page.locator("#send").click()
            settle()

        def shortcut(label):
            page.locator("#chat-ideas").get_by_role("button", name=label).click()
            settle()

        def city(name):
            page.locator(".mobile-prefs").click()
            page.locator("#settings [name=city]").select_option(name)
            page.locator("#settings button.primary").click()
            expect(page.locator("#profile")).to_be_hidden()
            page.wait_for_function("!busy")
            expect(page.locator("#city")).to_have_text(name)
            expect(page.locator("#mobile-city")).to_have_text(name)
            assert page.evaluate("api('cart').then(c=>c.city)") == name

        for label in ("Surprise me", "Light bites", "Spicy & bold"):
            shortcut(label)
            expect(page.locator(".receipt").last).to_contain_text("Bengaluru")
            type_turn("clear cart")
            assert not page.evaluate("api('cart').then(c=>c.items)")
        shortcut("Sweet treats")
        expect(page.locator(".picks")).to_have_count(1)
        before = page.locator(".bubble").count()
        for label in ("Fastest first", "Cheapest first", "Fastest first"):
            page.locator(".picks + .actions").get_by_role("button", name=label).click()
            settle()
            expect(page.locator(".picks")).to_have_count(1)
            expect(page.locator(".bubble")).to_have_count(before)
            expect(page.locator(".reply-text").last).to_contain_text(label)
            expect(page.locator(".picks + .actions").get_by_role("button", name=label)).to_have_count(0)
        city("Hyderabad")
        expect(page.locator(".city-history > summary")).to_contain_text("Bengaluru")
        expect(page.locator(".city-history .option").first).to_be_hidden()
        expect(page.locator(".city-history .option").first).to_be_disabled()
        for label in ("Surprise me", "Light bites"):
            shortcut(label)
            expect(page.locator(".receipt").last).to_contain_text("Hyderabad")
            type_turn("clear cart")
        shortcut("Sweet treats")
        expect(page.locator(".reply-text").last).to_contain_text("Hyderabad")
        page.locator(".reply").last.get_by_role("button", name="Show options").click()
        settle()
        page.locator(".reply").last.locator(".option").first.click()
        settle()
        expect(page.locator(".receipt").last).to_contain_text("Hyderabad")
        type_turn("Yes")
        assert len(page.evaluate("api('orders')")) == 1
        type_turn("hello")
        type_turn("snake ideas")
        expect(page.locator(".reply-text").last).to_contain_text("Snack ideas in Hyderabad")
        type_turn("give me one day")
        assert not page.evaluate("api('cart').then(c=>c.items)")
        type_turn("1 biryani")
        expect(page.locator(".receipt").last).to_contain_text("Biryani")
        expect(page.locator(".receipt").last).to_contain_text("Hyderabad")
        assert len(page.evaluate("api('orders')")) == 1
        assert not errors and not unexpected, (errors, unexpected)
        print("Pages shortcuts, sorting, city change and Hyderabad transcript passed.", flush=True)
        page.reload()
        ready()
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

        say("order a dosa")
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
