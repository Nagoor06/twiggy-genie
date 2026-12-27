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
        if (listening) overlap = true;
        starts++;
        listening = this;
        this.onstart();
    }
    abort() { if (listening === this) listening = null; }
};
window.say = (words, final=true, confidence=.96) => {
    const result = [{transcript: words, confidence}];
    result.isFinal = final;
    const rec = listening;
    const ended = rec.onend;
    rec.onresult({results: [result]});
    if (final) { if (listening === rec) listening = null; ended(); } // Simulate a late mobile 'end' after the final transcript.
};
window.endSpeech = () => { const rec = listening; listening = null; rec.onend(); };
window.readDone = () => { const u=reading; reading=null; u.onend(); };
Object.defineProperty(window, 'speechSynthesis', {value:{
    speak(utterance){ reading=utterance; },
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
    for choice in page.locator(".ideas:visible button").all():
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
    expect(page.locator(".reply").last).to_contain_text("Final check")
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
        expect(places.first.locator("strong")).to_be_in_viewport(ratio=0.99)
        assert page.locator("#places .poster").count()==places.count()
        assert page.evaluate("""async()=>{const i=new Image(); i.src='/static/posters.webp';
                                 await i.decode();return i.naturalWidth>800}""")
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
        expect(food).to_be_in_viewport(ratio=0.99)
        names=page.locator(".dish-head h3").all_text_contents()
        assert len(names)==len(set(names))
        variant=page.locator(".dish-card select").first
        if variant.count():
            variant.select_option(index=1)
            card=page.locator(".dish-card").filter(has=page.locator("select")).first
            amount=card.locator(".dish-footer strong").text_content()
            assert amount in variant.locator("option:checked").inner_text()
            food=card.locator(".menu-pick")
        else:
            amount=page.locator(".dish-footer strong").first.text_content()
        # An Add is a direct basket edit. Keep the selected variant, draft and
        # restaurant route intact until the customer explicitly reviews.
        page.locator("#prompt").fill("draft")
        route=page.url
        turns=[]
        page.on("request",lambda request:turns.append(request.url) if request.url.endswith("/api/chat") else None)
        if variant.count():
            selected=variant.input_value()
        with page.expect_request(lambda r:r.url.endswith("/api/cart") and r.method=="POST") as added:
            food.click()
        body=added.value.post_data_json
        assert body["mode"]=="add" and "expected_revision" in body
        expect(page.locator("#count")).to_have_text("1")
        expect(page.locator("#menu-view")).to_be_visible()
        expect(page.locator('[data-page=places]')).to_have_attribute("aria-pressed","true")
        expect(page.locator("#prompt")).to_have_value("draft")
        expect(page.locator(".dish-footer .step b")).to_have_text("1")
        if variant.count():
            expect(variant).to_have_value(selected)
        assert page.url==route
        expect(page.locator(".reply,.receipt")).to_have_count(0)
        assert page.request.get(url.rstrip("/")+"/api/cart").json()["items"][0]["id"]==body["dish_id"]
        assert not turns,turns
        visible_layout(page)
        capture(page,f"menu-added-{w}")
        if w<=880:
            page.locator("#mobile-cart").click()
        expect(page.locator("#basket")).to_contain_text(amount)
        page.locator("#basket").get_by_role("button",name="Review order").click()
        expect(page.locator(".receipt")).to_be_visible(timeout=25000)
        expect(page.locator(".receipt")).to_contain_text(amount)
        expect(page.locator("#send")).to_be_enabled(timeout=15000)
        assert len(turns)==1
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


def check_recovery(browser,url):
    """Fault injection is restricted to this isolated browser, never against the deployed service."""
    page=browser.new_page(viewport={"width":390,"height":844},is_mobile=True,has_touch=True)
    errors=[]
    page.on("pageerror",lambda exc:errors.append(str(exc)))
    page.route("**/api/session",lambda route:route.fulfill(status=503,body="waking up"),times=1)
    page.route("**/api/restaurants*",lambda route:route.fulfill(status=200,content_type="text/html",body="<h1>Starting</h1>"),times=1)
    page.goto(url+"#restaurants")
    expect(page.locator("#places .place").first).to_be_visible(timeout=12000)
    page.locator("#rating-filter").click()
    expect(page.locator("#rating-filter")).to_have_attribute("aria-pressed","true")
    expect(page.locator("#places .place").first).to_be_visible()
    assert all(float(s.split()[-1])>=4 for s in page.locator("#places .score").all_text_contents())
    page.locator("#price-filter").click()
    expect(page.locator("#places .place").first).to_be_visible()
    page.context.clear_cookies()
    page.route("**/menu",lambda route:route.fulfill(status=502,body="temporary"),times=1)
    page.locator("#places .place").first.tap()
    expect(page.locator(".menu-pick").first).to_be_visible(timeout=15000)
    assert all(int(t.strip("₹").replace(",",""))<=300 for t in page.locator(".dish-footer strong").all_text_contents())
    expect(page.locator("#mobile-budget")).to_have_text("₹500")
    page.locator("#menu-search").fill("nonexistent-food")
    expect(page.locator("#dish-grid .no-results")).to_be_visible()
    page.get_by_role("button",name="Clear search").click()
    expect(page.locator(".menu-pick").first).to_be_visible()
    page.locator("#back").click()
    page.route("**/menu",lambda route:route.abort(),times=3)
    page.locator("#places .place").first.tap()
    retry=page.get_by_role("button",name="Retry this menu")
    expect(retry).to_be_visible(timeout=12000)
    retry.click()
    expect(page.locator(".menu-pick").first).to_be_visible()
    calls=[]
    def lost_write(route):
        calls.append(route.request.method)
        route.fulfill(status=503,body="Unavailable")
    page.route("**/api/cart",lambda route:lost_write(route) if route.request.method=="POST" else route.continue_())
    page.locator(".menu-pick").first.tap()
    expect(page.locator("#toast")).to_contain_text("Check your cart")
    expect(page.locator("#menu-view")).to_be_visible()
    expect(page.locator("#count")).to_have_text("0")
    expect(page.locator(".reply")).to_have_count(0)
    expect(page.locator("#send")).to_be_enabled()
    assert calls==["POST"],calls
    assert not errors,errors
    page.close()
    print("Recovery passed for a waking server, expired cookies, interrupted menus and no order replay.")


def check_public_menus(browser,url):
    page,errors=new_page(browser,url,390,844)
    page.locator('[data-page=places]').click()
    cards=page.locator("#places .place")
    expect(cards.first).to_be_visible(timeout=25000)
    count=cards.count()
    assert count>=1
    page.context.clear_cookies()  # Reopen the first menu from a tab with an expired guest session.
    for i in range(count):
        name=cards.nth(i).locator("strong").inner_text()
        cards.nth(i).tap()
        expect(page.locator(".menu-top h2")).to_have_text(name,timeout=25000)
        expect(page.locator(".menu-pick").first).to_be_visible()
        visible_layout(page)
        expect(page.locator("#count")).to_have_text("0")
        page.locator("#back").tap()
        expect(cards).to_have_count(count)
    assert not errors,errors
    page.close()
    print("Menus verified on mobile",count,flush=True)



def check_interrupt_and_carts(browser,url):
    page,errors=new_page(browser,url,390,844,SPEECH)
    page.locator("#mic").click()
    state=page.locator("#voice-state")
    def say(words,expected):
        expect(state).to_have_text("Listening",timeout=6500)
        page.evaluate("words=>window.say(words)",words)
        expect(state, f"Voice command should be accepted: {words}").to_have_text("Speaking",timeout=20000)
        expect(page.locator(".reply").last).to_contain_text(expected)
    expect(state).to_have_text("Listening")
    page.evaluate("say('enable interruptions')")
    say("show me the restaurant","Bengaluru")
    expect(page.locator("#interrupt")).to_have_count(0)
    expect(page.locator("#voice-hint")).to_have_text("Speak a new command to interrupt")
    assert page.evaluate("reading!==null && listening!==null")
    original=page.evaluate("reading.text")
    # Tiny sounds, interim noise and low-confidence transcription never cut in.
    page.evaluate("say('uh',false)")
    assert page.evaluate("reading.text") == original
    page.evaluate("say('um')")
    page.wait_for_function("() => listening !== null")
    page.evaluate("say('more option',true,.2)")
    page.wait_for_function("() => listening !== null")
    assert page.evaluate("reading.text") == original
    expect(page.locator(".bubble")).to_have_count(1)
    page.evaluate("say('more option',false)")
    assert page.evaluate("reading.text") == original
    page.evaluate("say('more option')")
    expect(page.locator(".reply").last).to_contain_text("More restaurants",timeout=10000)
    expect(state).to_have_text("Speaking")
    expect(page.locator(".bubble")).to_have_count(2)
    capture(page,"interrupt-390")
    # Mic conflict while talking is recoverable; the spoken reply finishes.
    page.evaluate("listening.onerror({error:'audio-capture'})")
    expect(state).to_have_text("Speaking")
    assert page.evaluate("reading !== null && listening === null")
    page.evaluate("readDone()")
    expect(state).to_have_text("Listening",timeout=4000)
    for words,expected in [("make budget value 1000","₹1000"),("change preference to non vegetarian","Non-vegetarian"),
                           ("change city to Hyderabad","Hyderabad"),("add chicken biryani","₹286"),
                           ("I want it from Biryani Hub","Biryani Hub 70"),("number 3","₹270"),
                           ("keep both carts","Sprouts Chaat")]:
        say(words,expected)
        page.evaluate("readDone()")
    expect(page.locator("#mobile-city")).to_have_text("Hyderabad")
    expect(page.locator("#mobile-budget")).to_have_text("₹1,000")
    expect(page.locator("#count")).to_have_text("2")
    expect(page.locator(".compare-note")).to_contain_text("₹16 more")
    expect(page.locator("#cart-peek")).to_contain_text("2 carts")
    page.locator("#stop-voice").click()
    page.locator("#mobile-cart").click()
    other=page.locator("#other-basket")
    expect(other).to_contain_text("Tiffin Express 76")
    other.locator(".step button").last.click()
    expect(other).to_contain_text("₹572",timeout=15000)
    expect(page.locator("#basket")).to_contain_text("₹270")
    capture(page,"two-carts-390")
    other.get_by_role("button",name="Switch to this cart").click()
    expect(page.locator(".reply").last).to_contain_text("₹572",timeout=20000)
    expect(page.locator(".compare-note").last).to_contain_text("Biryani Hub")
    expect(page.locator("#send")).to_be_enabled(timeout=20000)
    page.get_by_role("button",name="Not now").last.click()
    expect(page.locator("#send")).to_be_enabled(timeout=20000)
    assert page.request.get(url.rstrip("/")+"/api/orders").json()==[]
    assert page.evaluate("!overlap && listening===null && reading===null")
    visible_layout(page)
    assert not errors,errors
    page.close()
    print("Transcript interruption, noise rejection and microphone recovery passed. Hyderabad comparison, edits and switch passed, no order.",flush=True)


def check_playback_feedback(browser,url):
    page,errors=new_page(browser,url,390,844,SPEECH)
    sent=[]
    def record(request):
        if request.method=="POST" and request.url.endswith("/api/chat"):
            sent.append(request.post_data_json["message"])
    page.on("request",record)
    state=page.locator("#voice-state")
    page.locator("#mic").click()
    expect(state).to_have_text("Listening")
    # Save the browser callbacks before the command. The mic must be
    # completely detached during synthesis, including both checkout steps.
    page.evaluate("""() => {
        const callback=listening.onresult, ended=listening.onend;
        window.deliverLate=()=>{
            const result=[{transcript:"clear my cart",confidence:.99}];
            result.isFinal=true;
            callback({results:[result]});ended();
        };
        say("Show me options");
    }""")
    expect(state).to_have_text("Speaking",timeout=12000)
    assert page.evaluate("reading !== null && listening === null")
    page.evaluate("deliverLate();readDone()")
    expect(state).to_have_text("Listening")
    page.evaluate("deliverLate()")
    page.evaluate("say('the second one')")
    expect(state).to_have_text("Speaking",timeout=12000)
    expect(page.locator(".receipt")).to_have_count(1)
    page.evaluate("deliverLate()")
    assert page.evaluate("reading !== null && listening === null")
    page.evaluate("readDone()")
    expect(state).to_have_text("Listening")
    page.evaluate("say('Not now')")
    expect(state).to_have_text("Speaking",timeout=12000)
    assert page.evaluate("reading !== null && listening === null && !overlap")
    assert sent==["Show me options","the second one","Not now"], sent
    assert page.request.get(url.rstrip("/")+"/api/orders").json()==[]
    assert not errors,errors
    page.close()
    print("Playback echo and late results sent no chat requests. Fresh choices and decline passed.",flush=True)


def check_chat_shortcuts_and_checkout(browser,url):
    for high in (False,True):
        page, errors=new_page(browser,url,390,844,SPEECH)
        page.locator("[data-page=talk]").click()
        expect(page.locator("#chat-ideas button")).to_have_count(4)
        expect(page.locator("#chat-ideas")).to_be_visible()
        expect(page.locator(".bubble")).to_have_count(0)
        for label in ("Spicy & bold","Light bites","Sweet treats","Surprise me"):
            expect(page.locator("#chat-ideas").get_by_role("button",name=label)).to_be_visible()
        state=page.locator("#voice-state")
        page.locator("#mic").click()
        def turn(phrase, expected):
            expect(state).to_have_text("Listening",timeout=5000)
            page.evaluate("phrase=>say(phrase)",phrase)
            expect(state).to_have_text("Speaking",timeout=20000)
            expect(page.locator(".reply").last).to_contain_text(expected)
        if high:
            turn("Set budget to 5000","Budget set")
            page.evaluate("readDone()")
        turn("Order 10 masala dosas" if high else "Order a dosa","Two checks required")
        assert page.evaluate("listening === null && reading !== null")
        assert page.request.get(url.rstrip("/")+"/api/orders").json()==[]
        expect(page.locator(".reply")).to_have_count(2 if high else 1)
        page.evaluate("readDone()")
        turn("Yes, continue","Final check")
        assert page.evaluate("listening === null && reading !== null")
        page.evaluate("readDone()")
        turn("Repeat that","Final check")
        assert page.request.get(url.rstrip("/")+"/api/orders").json()==[]
        assert "Final check" in page.evaluate("reading.text")
        page.evaluate("readDone()")
        turn("Yes, please place the order","placed!")
        orders=page.request.get(url.rstrip("/")+"/api/orders").json()
        assert len(orders)==1
        assert orders[0]["total"]>2000 if high else orders[0]["total"]<=2000
        expect(page.locator("#count")).to_have_text("0")
        page.evaluate("readDone()")
        turn("Confirm total","Please review")
        assert len(page.request.get(url.rstrip("/")+"/api/orders").json())==1
        assert not errors,errors
        page.close()
    print("All four chat shortcuts, two-utterance checkout, early approval rejection and replay protection passed.")


def check_voice_checkout(browser,url):
    page,errors=new_page(browser,url,390,844,SPEECH)
    page.locator("#mic").click()
    state=page.locator("#voice-state")
    def turn(words):
        expect(state).to_have_text("Listening",timeout=6000)
        page.wait_for_function("() => listening !== null")
        page.evaluate("words=>say(words)",words)
        expect(state).to_have_text("Speaking",timeout=12000)
    def finish():
        page.evaluate("readDone()")
        expect(state).to_have_text("Listening",timeout=6000)
    turn("Order a dosa")
    expect(page.locator(".receipt")).to_have_count(1)
    finish()
    turn("Yes please")
    expect(page.locator(".reply").last).to_contain_text("Final check")
    assert page.request.get(url.rstrip("/")+"/api/orders").json()==[]
    finish()
    turn("Yes place the order")
    expect(page.locator(".live")).to_be_visible(timeout=12000)
    assert len(page.request.get(url.rstrip("/")+"/api/orders").json())==1
    finish()
    turn("Confirm order")
    assert len(page.request.get(url.rstrip("/")+"/api/orders").json())==1
    finish()
    # Transient recognizer network failure recovers, without a new chat POST.
    page.evaluate("listening.onerror({error:'network'})")
    page.wait_for_function("() => listening !== null")
    expect(state).to_have_text("Listening")
    # A lost HTTP write is not replayed.
    calls=[]
    def lost(route):
        calls.append(route.request.method)
        route.abort()
    page.route("**/api/chat",lost,times=1)
    page.evaluate("say('Review order')")
    expect(page.locator("#voice-bar")).to_be_hidden(timeout=15000)
    expect(page.locator("#send")).to_be_enabled()
    assert calls==["POST"], calls
    assert len(page.request.get(url.rstrip("/")+"/api/orders").json())==1
    assert not errors,errors
    page.close()
    print("Voice checkout: two confirmations, placed once, network recovery and no replay passed.",flush=True)


def main():
    with running(TWIGGY_STEP_SECONDS="0.65") as client, sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or None)
        check_playback_feedback(browser,str(client.base_url))
        check_voice_checkout(browser,str(client.base_url))
        check_chat_shortcuts_and_checkout(browser,str(client.base_url))
        check_interrupt_and_carts(browser,str(client.base_url))
        check_public_menus(browser,str(client.base_url))
        check_recovery(browser,str(client.base_url))
        check_keyword_chat(browser,str(client.base_url))
        check_discovery(browser,str(client.base_url))
        check_screenshots(browser,str(client.base_url))
        check_sizes(browser,str(client.base_url))
        check_voice(browser,str(client.base_url))
        browser.close()


if __name__ == "__main__":
    main()
