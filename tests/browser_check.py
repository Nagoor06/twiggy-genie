"""Exercise phone layouts and successive voice turns in a Chromium browser."""
import os
from pathlib import Path
from playwright.sync_api import expect, sync_playwright
from .runtime import running


# Chromium's test runner has no microphone. Supply only recognition and synthesis
# events. The real app, network, SSE stream, cart and confirmation logic still run.
SPEECH = """
Object.assign(window, {starts: 0, overlap: false, listening: null, reading: null});
window.SpeechRecognition = class {
    start() {
        if (reading || listening) overlap = true;
        starts++;
        listening = this;
        this.onstart();
    }
    abort() { if (listening === this) listening = null; }
};
window.say = (words, final=true) => {
    const result = [{transcript: words}];
    result.isFinal = final;
    const rec = listening;
    const ended = rec.onend;
    rec.onresult({results: [result]});
    if (final) ended(); // Simulate a late mobile 'end' after the final transcript.
};
window.endSpeech = () => { const rec = listening; listening = null; rec.onend(); };
window.readDone = () => { const u=reading; reading=null; u.onend(); };
Object.defineProperty(window, 'speechSynthesis', {value:{
    speak(utterance){ if (listening) overlap=true; reading=utterance; },
    cancel(){ reading=null; }
}});
"""


def new_page(browser, url, w, h, script=None):
    page = browser.new_page(viewport={"width":w, "height":h}, is_mobile=w<=880, has_touch=w<=880)
    if script:
        page.add_init_script(script)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url, timeout=90000)
    expect(page.locator("#connected")).to_have_text("Ready to order", timeout=25000)
    page.evaluate("() => document.fonts.ready.then(() => true)")
    return page, errors


def visible_layout(page):
    layout = page.evaluate("""() => {
      const view = window.visualViewport;
      const dock = document.getElementById('composer').getBoundingClientRect();
      const timeline = document.getElementById('timeline');
      const header = document.querySelector('header');
      return {width:innerWidth, doc:document.documentElement.scrollWidth,
              header:header.scrollWidth, chat:timeline.scrollWidth - timeline.clientWidth,
              bottom:dock.bottom, height:view.height, left:dock.left, right:dock.right};
    }""")
    assert layout["doc"] <= layout["width"] and layout["header"] <= layout["width"],layout
    assert layout["chat"] < 2 and layout["bottom"] <= layout["height"]+1,layout
    assert layout["left"] >= 0 and layout["right"] <= layout["width"],layout


def visible_choices(page):
    for choice in page.locator(".ideas button").all():
        expect(choice).to_be_in_viewport(ratio=0.999)


def capture(page, name):
    if os.getenv("TWIGGY_CAPTURE"):
        dest = Path("test-output")
        dest.mkdir(exist_ok=True)
        page.screenshot(path=dest/(name+".png"),animations="disabled")


def check_sizes(browser, url):
    for w,h in [(320,568),(360,740),(390,844),(430,932),(844,390),(768,1024),(1440,900)]:
        page, errors = new_page(browser,url,w,h)
        expect(page.locator("#nearby .place").first).to_be_visible(timeout=15000)
        visible_layout(page)
        visible_choices(page)
        for selector in ["#mic","#send","#new","#history"]:
            expect(page.locator(selector)).to_be_visible()
        if w in (320,390,844,1440):
            capture(page,f"home-{w}")
        page.get_by_role("button",name="Spicy & bold").click()
        confirm=page.get_by_role("button",name="Yes, place order")
        expect(confirm).to_be_enabled(timeout=20000)
        expect(page.locator("#count")).to_have_text("1")
        expect(page.locator(".receipt")).to_contain_text("Total")
        visible_layout(page)
        if w==390:
            capture(page,"review-390")
        page.locator(".steps summary").first.click()
        expect(page.locator(".steps").first).to_contain_text("Reviewing your total")
        expect(page.locator("#messages")).not_to_contain_text("preview_order")
        page.locator(".steps summary").first.click()
        if w<=880:
            page.locator("#mobile-cart").click()
            expect(page.locator("#cart-sheet")).to_be_visible()
            expect(page.locator("#basket")).to_contain_text("Total")
            if w==390:
                capture(page,"cart-390")
            page.locator("#close-cart").click()
            expect(page.locator("#cart-sheet")).not_to_be_visible()
        if w in (390,1440):
            confirm.click()
            expect(page.locator(".live")).to_contain_text("Delivered",timeout=15000)
            expect(page.locator("#count")).to_have_text("0")
        else:
            page.get_by_role("button",name="Not now").click()
            expect(page.locator(".reply")).to_have_count(2)
            expect(page.locator("#send")).to_be_enabled()
        page.locator(".mobile-prefs" if w<=880 and h>=490 else "#location").click()
        page.locator("select[name=city]").select_option("Mumbai")
        page.get_by_role("button",name="Save preferences").click()
        expect(page.locator("#city")).to_have_text("Mumbai")
        page.locator("#new").click()
        expect(page.locator("#welcome")).to_be_visible()
        if w==390:
            page.locator("#prompt").fill("show me options")
            page.set_viewport_size({"width":390,"height":385})
            page.wait_for_selector("body.compact")
            visible_layout(page)
            page.locator("#send").click()
            expect(page.locator(".option").first).to_be_visible()
            visible_layout(page)
        assert not errors,errors
        page.close()
        print(f"{w}x{h}: layout, cart and preferences passed",flush=True)


def check_voice(browser, url):
    page, errors = new_page(browser,url,390,844,SPEECH)
    mic=page.locator("#mic")
    state=page.locator("#voice-state")

    def listening():
        expect(state).to_have_text("Listening",timeout=6000)

    def finish():
        expect(state).to_have_text("Speaking",timeout=12000)
        assert page.evaluate("reading !== null && listening === null")
        page.evaluate("readDone()")
        listening()

    mic.click()
    listening()
    visible_choices(page)
    capture(page,"voice-390")
    page.evaluate("endSpeech()")
    listening()
    assert page.evaluate("starts === 2")
    page.evaluate("say('Show',false)")
    expect(page.locator("#voice-hint")).to_have_text("Show")
    expect(page.locator(".bubble")).to_have_count(0)
    page.evaluate("say('Show me options')")
    finish()
    expect(page.locator(".option").first).to_be_visible()
    page.evaluate("say('the second one')")
    finish()
    expect(page.locator(".receipt")).to_have_count(1)
    page.evaluate("say('yes')")
    finish()
    expect(page.locator(".reply").last).to_contain_text("confirm order")
    expect(page.locator(".live")).to_have_count(0)
    page.evaluate("say('Not now')")
    finish()
    expect(page.locator(".bubble")).to_have_count(4)
    assert page.evaluate("!overlap")
    page.evaluate("say('Stop listening')")
    expect(mic).to_have_attribute("aria-pressed","false")
    assert page.evaluate("listening === null")
    mic.click()
    listening()
    page.locator("#audio").click()
    page.evaluate("say('Review order')")
    listening()
    assert page.evaluate("!overlap && !reading")
    page.evaluate("listening.onerror({error:'not-allowed'})")
    expect(mic).to_have_attribute("aria-pressed","false")
    expect(page.locator("#toast")).to_contain_text("Microphone access")
    mic.click()
    listening()
    mic.click()
    expect(page.locator("#voice-bar")).to_be_hidden()
    page.locator("#prompt").fill("keep this draft")
    mic.click()
    expect(page.locator("#prompt")).to_have_value("keep this draft")
    assert not errors,errors
    page.close()
    print("Speech simulation passed: multiple turns, no echo, permission denial, manual stop and draft protection.")


def check_discovery(browser, url, sizes=(320,390,1440)):
    for w in sizes:
        page,errors=new_page(browser,url,w,{320:568,390:844,1440:900}[w])
        expect(page.locator("#nearby .place").first).to_be_visible(timeout=20000)
        capture(page,f"home-{w}")
        page.locator('[data-page=places]').click()
        places=page.locator("#places .place")
        assert places.count()>2
        visible_layout(page)
        capture(page,f"places-{w}")
        title=places.first.locator("strong").inner_text()
        page.locator("#find").fill("not a restaurant")
        expect(page.locator("#places .no-results")).to_be_visible()
        page.locator("#find").fill(title)
        expect(places).to_have_count(1)
        page.locator("#find").fill("")
        page.locator("#sort").select_option("min_price")
        page.locator("#cuisines button").nth(1).click()
        expect(places.first).to_be_visible()
        places.first.click()
        food=page.locator(".menu-pick").first
        expect(food).to_be_visible(timeout=20000)
        visible_layout(page)
        capture(page,f"menu-{w}")
        food.click()
        expect(page.locator(".receipt")).to_be_visible(timeout=25000)
        expect(page.locator("#send")).to_be_enabled(timeout=15000)
        expect(page.locator("#count")).to_have_text("1")
        page.locator('[data-page=places]').click()
        expect(page.locator("#directory")).to_be_visible()
        page.locator('[data-page=talk]').click()
        expect(page.locator(".receipt")).to_be_visible()
        page.get_by_role("button",name="Not now").click()
        expect(page.locator(".reply")).to_have_count(2,timeout=15000)
        expect(page.locator("#send")).to_be_enabled(timeout=15000)
        page.get_by_role("button",name="Show options",exact=True).last.click()
        expect(page.locator(".option").first).to_be_visible(timeout=25000)
        expect(page.locator("#count")).to_have_text("1")
        visible_layout(page)
        assert not errors,errors
        page.close()
        print(f"{w}px restaurant directory passed",flush=True)


def check_screenshots(browser,url):
    page,errors=new_page(browser,url,390,844,SPEECH)
    page.locator("#talk-now").click()
    for words in ["Update my preferences to non-vegetarian","Show me the options","the second one","Show me the options"]:
        expect(page.locator("#voice-state")).to_have_text("Listening",timeout=7000)
        page.evaluate("(phrase) => window.say(phrase)",words)
        expect(page.locator("#voice-state")).to_have_text("Speaking",timeout=25000)
        if words.startswith("Update"):
            expect(page.locator("#mobile-diet")).to_have_text("Non-vegetarian")
            expect(page.locator("#count")).to_have_text("0")
            expect(page.locator(".receipt")).to_have_count(0)
            capture(page,"settings-390")
        elif words.startswith("Show"):
            assert "rupees" in page.evaluate("reading.text")
            expect(page.locator(".reply").last.locator(".option").first).to_be_visible()
            expect(page.locator(".reply").last).to_contain_text("Non-veg")
            visible_layout(page)
            capture(page,"options-390")
        else:
            expect(page.locator("#count")).to_have_text("1")
        page.evaluate("readDone()")
    assert page.evaluate('starts >= 4')
    page.locator("#stop-voice").click()
    expect(page.locator("#count")).to_have_text("1")
    page.locator("#history").click()
    expect(page.locator("#order-list")).to_contain_text("Your placed orders will appear here",timeout=15000)
    assert not errors,errors
    page.close()
    print("Screenshot prompts passed in sequence with simulated speech and no order.")


def check_keyword_chat(browser, url):
    page, errors=new_page(browser,url,390,844,SPEECH)
    page.locator("#mic").click()
    for words, expected in [
        ("add fruit custard", "Fruit Custard"),
        ("hello", "Hi!"),
        ("yeah I would like to have a breakfast", "Breakfast"),
        ("yeah okay bro other restaurants and add break upon", "Chaat Hub 1"),
        ("chat have one", "menu at Chaat Hub 1"),
        ("chat up 1", "menu at Chaat Hub 1"),
        ("no mind", "unchanged"),
        ("delete my card", "clear your"),
        ("add dosa to my card", "Replace your"),
        ("make it to", "₹544"),
        ("make it for", "₹1,088"),
        ("make it 5", "₹1,360"),
        ("problem you could exceed", "Set my budget to ₹1360")
    ]:
        expect(page.locator("#voice-state")).to_have_text("Listening",timeout=10000)
        page.evaluate("(phrase) => window.say(phrase)",words)
        expect(page.locator("#voice-state")).to_have_text("Speaking",timeout=25000)
        expect(page.locator(".reply").last).to_contain_text(expected)
        expect(page.locator("#count")).to_have_text("1")
        expect(page.locator("#mobile-budget")).to_have_text("₹500")
        visible_layout(page)
        if words in ["chat up 1", "make it to", "problem you could exceed"]:
            capture(page, "spoken-"+words.replace(" ","-"))
        page.evaluate("readDone()")
    page.locator("#stop-voice").click()
    page.locator("#mobile-cart").click()
    expect(page.locator("#basket")).to_contain_text("Fruit Custard")
    page.locator("#close-cart").click()
    page.locator("#history").click()
    expect(page.locator("#order-list")).to_contain_text("Your placed orders will appear here",timeout=20000)
    assert not errors, errors
    page.close()
    print("Keyword replay passed 13 turns. Original cart and budget preserved. No orders.")


def main():
    with running(TWIGGY_STEP_SECONDS="0.65") as client, sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or None)
        check_keyword_chat(browser,str(client.base_url))
        check_discovery(browser,str(client.base_url))
        check_screenshots(browser,str(client.base_url))
        check_sizes(browser,str(client.base_url))
        check_voice(browser,str(client.base_url))
        browser.close()


if __name__ == "__main__":
    main()
