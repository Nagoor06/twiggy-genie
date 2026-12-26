"""Explicit dialogue states. Only the consent transition can reach place_order."""
import re
import time

from . import language as nlu
from . import store, dialogue, matching
from .catalog import DISHES, RESTAURANTS, RuleError, conflict
from .commerce import HIGH_VALUE, change_preference, customer
from .protocol import connected, invoke


def summary(name, data):
    if name == "search_restaurants":
        return f"{len(data['restaurants'])} restaurants matched"
    if name == "get_menu":
        return f"{data['restaurant']['name']} · {len(data['dishes'])} eligible dishes"
    if "status" in data:
        return data["status"].replace("_", " ").title()
    count = sum(x["quantity"] for x in data["items"])
    return f"{count} portion{'s' if count != 1 else ''} · ₹{data['total']}"


def message(kind, text, **fields):
    return {"kind": kind, "text": text, **fields}


def question(text, **fields):
    return message("clarify", text, **fields)


def show_cart(cart):
    return ", ".join(f"{d['quantity']} × {d['name']}" for d in cart["items"])


class Genie:
    def __init__(self, uid, session, emit):
        self.uid, self.session, self.emit = uid, session, emit
        self.profile = customer(uid)
        self.state = store.chat_state(uid)

    async def call(self, name, **kwargs):
        await self.emit("tool", {"name": name})
        try:
            data = await invoke(self.session, name, kwargs)
        except RuleError:
            await self.emit("result", {"name": name, "summary": "Request blocked"})
            raise
        await self.emit("result", {"name": name, "summary": summary(name, data)})
        return data

    async def preview(self, cart, prefix=""):
        if not cart["items"]:
            self.state.clear()
            return message("cart", "Your cart is empty.", cart=cart)
        snap = await self.call("preview_order", expected_revision=cart["revision"])
        self.state["pending"] = snap["confirmation_id"]
        self.state["second"] = False
        self.state.pop("voice_stage", None)
        self.state["preview_expiry"] = snap["expires_at"]
        self.state["voice_required"] = self.voice_turn
        self.state["revision"] = cart["revision"]
        warning = (" I’ll ask for two confirmations." if self.voice_turn else
                   " This needs two confirmations because it’s above ₹2,000." if snap["requires_second_confirmation"] else "")
        return message("preview", f"{prefix}{show_cart(cart)} from {cart['restaurant']['name']} "
                       f"for ₹{cart['total']}. About {cart['eta_minutes']} min to "
                       f"{cart['address']}, {cart['city']}.{warning} Shall I place this order?", cart=cart,
                       voice_checkout=self.voice_turn, confirmation_step=1)

    async def consent(self, token):
        if not token:
            return question("What would you like me to preview before ordering?")
        receipt = await self.call("place_order", confirmation_id=token,
                                  confirm_high_value=self.state.pop("second", False))
        if receipt["status"] == "RECONFIRM_REQUIRED":
            self.state.update(pending=receipt["confirmation_id"], second=True)
            return message("reconfirm", f"Final check: ₹{receipt['total']:,}. Shall I place this order?",
                           second=True, confirmation_step=2)
        self.state.clear()
        order = receipt["order"]
        return message("placed", f"Order {order['order_id']} placed! I’ll keep you updated here.",
                       order=order)

    async def change(self, cart, did, qty, mode, replace=None, prefix=""):
        rules = self.state.get("rules", {})
        updated = await self.call("add_to_cart", dish_id=did, quantity=qty, mode=mode,
                                  replace_dish_id=replace, expected_revision=cart["revision"], **rules)
        for key in ("quantity", "quote", "switch", "proposal", "options", "browse", "places", "breakfast"):
            self.state.pop(key, None)
        return await self.preview(updated, prefix)

    def settings(self, patch):
        previous_rules = self.state.get("rules", {})
        quote = self.state.get("quote")
        self.state.clear()
        names = {"veg": "Vegetarian", "nonveg": "Non-vegetarian", "jain": "Jain", "eggetarian": "Eggetarian"}
        if patch:
            try:
                self.profile, cart = change_preference(self.uid, self.profile, patch)
            except RuleError as exc:
                return message("profile_conflict", f"{exc} I kept your original preferences. "
                               "Review your carts before changing settings.")
            suffix = " I kept your cart." if cart.items else " Nothing added to your cart."
            if "diet" in patch:
                label = "Diet set to " + names[self.profile.diet] + "."
            elif "budget" in patch:
                label = f"Budget set to ₹{self.profile.budget}."
                self.state.update(revision=cart.revision, rules={k:v for k,v in previous_rules.items() if k != "max_total"})
                self.state["rules"].setdefault("exclude_allergens", [])
                if quote and not quote["replacing"] and quote["total"]<=self.profile.budget and len(cart.items)==1:
                    count = quote["qty"]
                    return dialogue.prompt(f"{label} I kept your cart. Change {cart.items[0].name} to {count} portions?",
                                           f"Make it {count}","Keep cart",kind="profile")
            else:
                label = f"Delivery city set to {self.profile.city}."
        else:
            label, suffix = "Here are your current preferences.", " Use Edit to make changes."
        if not patch:
            suffix = f" Your per-order budget is ₹{self.profile.budget:,}. Use Edit to make changes."
        return message("profile", label + suffix, settings={
            "diet": names[self.profile.diet], "budget": self.profile.budget,
            "city": self.profile.city, "allergens": self.profile.allergens})

    async def choose(self, cart, dish, qty):
        """An option is a quote. Changing restaurants needs separate consent."""
        if cart["items"]:
            cap = min(cart["budget"], self.state["rules"].get("max_total", cart["budget"]))
            if (cart["restaurant"]["id"] != dish["restaurant_id"] or
                    cart["total"] + qty * dish["price"] > cap):
                self.state["switch"] = [dish["id"], qty, cart["revision"]]
                self.state["proposal"] = self.state["switch"]
                other = cart.get("saved")
                separate = cart["restaurant"]["id"] != dish["restaurant_id"]
                price = qty*dish["price"]
                if other and other["restaurant"]["id"] == dish["restaurant_id"]:
                    self.state.pop("switch", None)
                    self.state.pop("proposal", None)
                    return dialogue.prompt(f"You already have a cart at {dish['restaurant']}. Switch to it before adding {dish['name']}?",
                                           "Switch carts","Keep cart")
                can_compare = separate and not other
                return message("switch", f"{qty} × {dish['name']} from {dish['restaurant']} costs ₹{price:,}. "
                               f"Replace your ₹{cart['total']:,} cart from {cart['restaurant']['name']}" +
                               (" or keep both carts?" if can_compare else "?"),
                               can_compare=can_compare)
        if cart.get("saved") and cart["saved"]["restaurant"]["id"] == dish["restaurant_id"]:
            return dialogue.prompt("That restaurant has a saved cart. Switch to it first?", "Switch carts","Keep cart")
        return await self.change(cart, dish["id"], qty, "add")

    async def turn(self, raw, *, voice=False):
        self.voice_turn = voice
        text = nlu.conversation_text(raw, bool(self.state.get("switch")))
        explicit_voice_yes = voice and nlu.voice_affirmation(raw)
        if explicit_voice_yes and self.state.get("pending") and not self.state.get("switch"):
            text = "yes"
        if not explicit_voice_yes and text in nlu.YES | {"confirm total"} and text != nlu.normalize(raw):
            text = "review order"
        if self.state.pop("asking_budget", False) and re.fullmatch(r"(?:₹|rs\.? ?)?\d{1,6}(?: rupees)?|one thousand", text):
            text = "set budget to " + text
        if text in {"set budget", "change budget", "change my budget", "update budget", "update my budget", "make budget", "set my budget"}:
            for key in ("pending","second","switch","proposal"):
                self.state.pop(key, None)
            self.state["asking_budget"] = True
            return dialogue.budget_followup(self.state, await self.call("view_cart"))
        if re.match(r"^(?:change (?:it|that) to|make (?:it|that)) (?:nonveg|vegetarian|veg) ",text):
            text = re.sub(r"^(?:change (?:it|that) to|make (?:it|that)) ", "show ", text)
        if text in {"no mind", "nevermind", "never mind", "leave it", "forget it", "no never mind"}:
            for key in ("pending", "second", "quantity", "quote", "switch", "proposal", "options", "places", "browse", "breakfast", "offer_options"):
                self.state.pop(key, None)
            return dialogue.prompt("Okay, I left your cart unchanged.", "Review cart", "Show options", kind="kept")
        text = re.sub(r"\b(?:break fast|brake fast|break first|break upon|breakfasts)\b", "breakfast", text)
        if re.search(r"\b(add|show|view|review)\b", text):
            text = re.sub(r"\b(my |the )?card$", "cart", text)
        if text == "review cart":
            text = "review order"
        if text == "edit preferences":
            return self.settings({})
        patch = nlu.profile_command(text) if text not in {"change budget","change my budget"} else None
        if patch is not None:
            return self.settings(patch)
        switch = self.state.pop("switch", None)
        proposal = self.state.get("proposal")
        if text == "switch carts":
            cart = await self.call("view_cart")
            if not cart.get("saved"):
                self.state.pop("pending",None)
                return dialogue.prompt("You have no second cart yet. Choose another restaurant to compare.", "Restaurants","Review cart")
            return await self.change(cart, "", 1, "activate_saved", prefix="Switched carts. ")
        if text == "keep cart":
            self.state.pop("quantity", None)
            self.state.pop("quote", None)
            self.state.pop("proposal", None)
        if text in {"keep cart", "replace cart", "replace my cart", "switch restaurant", "keep both carts"}:
            self.state.pop("pending", None)
            self.state.pop("second", None)
        if text == "keep cart" or (switch and text in nlu.NO):
            return message("kept", "Your cart is unchanged. Want to review it or keep browsing?")
        if switch and text in nlu.YES:
            self.state["switch"] = switch
            return message("switch", "Say “replace cart” to swap your items or “keep cart” to leave them as they are.")
        if text in {"replace cart", "replace my cart", "switch restaurant", "keep both carts"}:
            if not switch:
                return message("kept", "Choose an alternative first. Your cart is unchanged.")
            did, qty, revision = switch
            cart = await self.call("view_cart")
            if cart["revision"] != revision:
                return message("kept", "Your cart changed. Review it before replacing anything.")
            if text == "keep both carts":
                return await self.change(cart, did, qty, "compare", prefix="Both carts saved. Reviewing ")
            return await self.change(cart, did, qty, "replace_cart")
        voice_approval = explicit_voice_yes or (not voice and text in nlu.YES and self.state.get("voice_required"))
        if voice_approval and self.state.get("pending"):
            self.state["voice_required"] = True
            # Both ordinary and high-value voice orders require two distinct user turns.
            # The commerce preview remains revision-bound and single-use.
            cart = await self.call("view_cart")
            if (cart["revision"] != self.state.get("revision") or
                    not cart["items"] or time.time() >= self.state.get("preview_expiry", 0)):
                self.state.clear()
                return question("Your order preview changed or expired. Say review order to start again.")
            if not self.state.get("second") and not self.state.get("voice_stage"):
                if cart["total"] > HIGH_VALUE:
                    return await self.consent(self.state.pop("pending"))
                self.state["voice_stage"] = 1
                return message("voice_check", f"Final check: {show_cart(cart)} for ₹{cart['total']:,}. "
                               "Shall I place this order?", second=True, confirmation_step=2, cart=cart)
            text = "yes"
        elif voice and text in nlu.YES and self.state.get("pending"):
            # A normalization/fuzzy transformation must never authorize checkout.
            return question("I didn’t hear a clear confirmation. Say yes or confirm order.")
        elif explicit_voice_yes and not self.state.get("pending"):
            # No pending review: explicit order commands start a preview; bare
            # approval cannot create anything or replay a completed checkout.
            if self.state.get("offer_options"):
                text = "show options"
            elif text != "preview order":
                return question("Please review your cart before confirming an order.")
        pending = self.state.pop("pending", None)
        more = self.state.pop("offer_options", False)
        if text in nlu.YES:
            if more and not pending:
                text = "show options"
            else:
                return await self.consent(pending)
        self.state.pop("second", None)
        self.state.pop("voice_stage", None)
        self.state.pop("voice_required", None)
        if text in nlu.NO:
            return message("declined", "I won’t place the order. You can still edit your cart.")
        order_id = re.search(r"\bTG-[0-9a-f]{12}\b", raw, re.I)
        if re.search(r"\b(track|status|where is|where’s|cancel (?:my |the |last )?order|cancel tg)\b", text):
            order = await self.call("track_order", order_id=order_id[0] if order_id else None)
            if text.startswith("cancel"):
                order = await self.call("cancel_order", order_id=order["order_id"])
            return message("tracking", f"{order['order_id']} · {order['status'].replace('_',' ').title()}.", order=order)
        cart = await self.call("view_cart")
        items = cart["items"]
        if self.state.get("revision") != cart["revision"]:
            self.state.clear()
        if text in {"preview", "checkout", "preview order", "review order", "show cart",
                    "view cart", "place order", "order now", "show my cart"}:
            for key in ("quantity", "quote", "proposal", "places", "options", "browse"):
                self.state.pop(key,None)
            return await self.preview(cart)
        if text in {"empty cart", "clear cart", "clear my cart", "delete my cart", "empty my cart", "delete cart", "start over", "remove all"}:
            self.state.clear()
            return await self.change(cart, "", 0, "clear")
        self.state.setdefault("rules", {"exclude_allergens": []})
        self.state["revision"] = cart["revision"]
        early = dialogue.early_reply(text, self.state, cart)
        if early:
            return early
        if text in {"compare carts","both carts","show both carts","my carts"}:
            if cart.get("saved"):
                second = cart["saved"]
                def describe(c):
                    return f"{c['restaurant']['name']} · ₹{c['total']:,} · {c['eta_minutes']} min" if c["items"] else "Empty"
                return dialogue.prompt(f"Active: {describe(cart)}. Other: {describe(second)}. Which cart would you like to review?",
                                       "Review cart","Switch carts")
            return dialogue.prompt("Choose an item from a different restaurant and tap Keep both carts to compare.",
                                   "Show restaurants","Review cart")
        if text == "cheaper options":
            text = "cheapest first"
            self.state.pop("proposal",None)
            self.state.pop("quantity",None)
            self.state.pop("quote",None)
        browsing_more = text in {"show more", "show more options", "more options", "next", "more", "next page"}
        if browsing_more or text in {"cheapest first", "fastest first"}:
            if self.state.get("places") and self.state.get("shops"):
                shops = self.state["shops"]
                offset = self.state.get("shop_offset",0) if browsing_more else 0
                if not browsing_more:
                    field = "min_price" if text=="cheapest first" else "eta_minutes"
                    shops = sorted(shops,key=lambda r:r[field])
                return self.restaurant_page(shops,offset)
            page = self.state.get("browse", {})
            self.state.pop("options", None)
            return await self.select(cart, page.get("prefs", {}), page.get("qty", 1), None, True,
                                     False, page.get("sort", "") if browsing_more else text,
                                     page.get("offset", 0) if browsing_more else 0)
        rest, rules = nlu.limits(text, self.state.get("rules", {}))
        self.state.update(rules=rules, revision=cart["revision"])
        places = self.state.get("places", [])
        options = self.state.get("options", [])
        breakfast = bool(re.search(r"\b(breakfast|tiffin|morning meal|nashta)\b", rest))
        other = bool(re.search(r"\b(?:other|different|another) (?:places?|restaurants?)\b", rest))
        if re.search(r"\b(restaurants|places to eat|nearby places|open places|restaurants near me)\b", rest) or other:
            filters = nlu.preferences(rest)
            if breakfast or (other and self.state.get("breakfast")):
                filters["breakfast"] = True
            self.state["breakfast"] = filters.get("breakfast", False)
            results = await self.call("search_restaurants", **filters,
                                      **{k:v for k,v in rules.items() if k != "max_total"},
                                      max_price=min(self.profile.budget,rules.get("max_total", self.profile.budget)))
            shops = [{k:r[k] for k in ("id","name","cuisine","rating","eta_minutes","min_price")}
                     for r in results["restaurants"]
                     if not (other and cart["restaurant"] and r["id"] == cart["restaurant"]["id"])]
            if not shops:
                return message("no_options", "No restaurants matched. Check your filters or try a different city.")
            for key in ("options", "browse", "quantity", "quote", "proposal"):
                self.state.pop(key, None)
            return self.restaurant_page(shops)
        position = matching.ordinal(rest)
        # Separate an explicit source from any requested food. A name such as
        # Biryani Hub must never silently add biryani from a different kitchen.
        origin = re.fullmatch(r"(.*?)\b(?:from|at) (.+)", rest)
        source = origin[2].strip() if origin else rest
        restaurants = matching.restaurant_names(source, self.profile.city, places)
        if not restaurants and places:
            restaurants = matching.restaurant_names(source, self.profile.city, [])
        if origin and not restaurants and not nlu.preferences(rest).get("query"):
            return dialogue.prompt(f"I couldn’t match that restaurant in {self.profile.city}. Which menu should I open?",
                                   "Show restaurants","Review cart")
        if places and position is not None:
            if position >= len(places):
                return dialogue.retry(self.state, cart)
            restaurants = [places[position]]
        if len(restaurants)>1:
            self.state.pop("options",None)
            self.state["places"] = restaurants
            self.state.pop("shops", None)
            return dialogue.retry(self.state,cart)
        if restaurants:
            requested = origin[1].strip() if origin else ""
            words, _ = matching.dish_terms(requested)
            rest = "show menu " + restaurants[0].lower() + (" " + " ".join(words) if words else "")
            breakfast = self.state.get("breakfast", False)
        elif options and position is not None:
            if position >= len(options):
                return dialogue.retry(self.state,cart)
            return await self.choose(cart, options[position], self.state.get("option_qty",1))
        if re.search(r"\b(usual|reorder|same as last time|order again)\b", text):
            if items:
                return question("Your cart already has food. Would you like to clear it first?")
            old = await self.call("track_order")
            if old["status"] == "CANCELLED" or not old["items"]:
                return question("Your last order was cancelled. What would you like instead?")
            if len(old["items"]) != 1:
                return question("Which dish should I repeat from " + show_cart(old) + "?")
            d = old["items"][0]
            return await self.change(cart, d["id"], d["quantity"], "add", prefix="Your last pick was ")
        terms, uncertain = matching.dish_terms(rest)
        if options and not restaurants:
            named = [o for o in options if rest.removeprefix("add ") in {
                o["id"].lower(), o["name"].lower(), o["name"].lower().split(" (")[0]}]
            if len(named) == 1:
                return await self.choose(cart, named[0], self.state.get("option_qty", 1))
            if terms and not re.search(r"\b(show|list|find|menu|swap|replace|remove|delete|under|change|make|instead|other|options)\b",rest):
                hits = [o for o in options if set(terms).issubset(o["name"].lower().split())]
                if len(hits)==1 and not uncertain and nlu.quantity(rest) is None:
                    return await self.choose(cart,hits[0],self.state.get("option_qty",1))
                if hits and (uncertain or len(hits)>1):
                    return self.show_choices(hits, self.state.get("option_qty",1),
                                             "I found these matches. Which number did you mean?")
        following = self.state.get("quantity")
        spoken_qty, homophone = matching.edit_quantity(rest, bool(following))
        if spoken_qty is not None and not 1 <= spoken_qty <= 99:
            return question("How many portions would you like, from 1 to 99?")
        # Revisions protect both a pending restaurant change and a follow-up quote.
        if proposal and spoken_qty and proposal[2] == cart["revision"]:
            selected = DISHES[proposal[0]]
            option = dict(selected.model_dump(), restaurant=RESTAURANTS[selected.restaurant_id].name)
            warning = dialogue.budget_reply(self.state, cart, option, spoken_qty, replacing=True, uncertain=homophone)
            if warning:
                return warning
            return await self.choose(cart,option,spoken_qty)
        qty = spoken_qty or nlu.quantity(rest)
        swap = bool(re.search(r"\b(swap|replace|switch|instead|less spicy|milder|more spicy|spicier)\b", rest))
        remove = rest.startswith(("remove ", "delete ", "drop "))
        resize = spoken_qty is not None or bool(re.search(r"\b(make (?:it|that)|change (?:it )?to|double|quantity|two instead)\b", rest))
        if (swap or remove or resize) and not items:
            return question("Your cart is empty. Which dish should I start with?")
        target = None
        if swap or remove or resize:
            hits = [x for x in items if x["id"].lower() in rest or
                    any(w in rest.split() for w in x["name"].lower().split() if len(w) > 3)]
            if following and spoken_qty and any(d["id"]==following for d in items):
                target = next(d for d in items if d["id"]==following)
            elif len(items) == 1:
                target = items[0]
            elif len(hits) == 1:
                target = hits[0]
            else:
                return question("Which cart item do you mean, " + show_cart(cart) + "?")
            if remove and not hits and not re.fullmatch(r"(?:delete|remove|drop) (?:it|that|the item|this|that item)",rest):
                return dialogue.prompt("Which item should I remove? Say its name or use Clear cart.", "Review cart","Clear cart")
            if remove:
                return await self.change(cart, target["id"], 0, "set")
            if resize and qty and not swap:
                warning = dialogue.budget_reply(self.state, cart, target, qty, uncertain=homophone)
                if warning:
                    return warning
                if homophone:
                    self.state["quantity"] = target["id"]
                    return dialogue.prompt(f"Did you mean {qty} portions of {target['name']}? "
                                           f"That would be ₹{qty*target['price']:,} for this item.",
                                           f"Make it {qty}", "Keep cart")
                return await self.change(cart, target["id"], qty, "set")
            if swap:
                rest = re.split(r"\b(?:for|with|to)\b", rest)[-1]
        if resize and not swap and not qty:
            self.state["quantity"] = target["id"]
            return dialogue.prompt(f"How many portions of {target['name']} would you like?", "Make it 2", "Make it 3", "Keep cart")
        qty = qty or (target["quantity"] if target else 1)
        prefs = nlu.preferences(rest)
        fuzzy = False
        if breakfast:
            prefs["breakfast"] = True
        if terms and not prefs.get("query") and not (target and swap):
            # Enrich multiword food searches without turning dialogue filler into requirements.
            existing = prefs.get("dish_query", "")
            if not existing or ((uncertain or len(terms) > len(existing.split())) and set(existing.split()) <= set(terms)):
                prefs["dish_query"] = " ".join(terms)
                fuzzy = uncertain or not re.search(r"\b(order|add|bring|get me|give me|send)\b",rest)
                if not existing and len({n for n in nlu.NAMES if set(terms) <= set(n.split())})>1:
                    fuzzy = True
        if target and swap:
            if "less spicy" in rest or "milder" in rest:
                if target["spice_level"] == 0:
                    return question("That’s already the mildest level. Which other dish should I try?")
                prefs["max_spice"] = target["spice_level"] - 1
            elif "more spicy" in rest or "spicier" in rest:
                if target["spice_level"] == 5:
                    return question("That’s the hottest level. Which other dish should I try?")
                prefs["min_spice"] = target["spice_level"] + 1
            if not prefs:
                return question("What should I swap it for?")
        if prefs.get("nonveg_only") and self.profile.diet != "nonveg":
            return message("diet_prompt", "Your saved diet excludes non-vegetarian food. "
                           "Say “set my diet to non-vegetarian” to change it, or browse your current menu.")
        browse = bool(re.search(r"\b(show|list|find|options|menu|browse|suggestions|what are|recommendations|choices|alternatives|what else)\b", rest))
        surprise = bool(re.search(r"\b(surprise|recommend|pick for me|time of day|anything|kuch bhi)\b", rest))
        browse = browse or fuzzy or breakfast
        if prefs.get("query","").startswith("R") and "dish_query" not in prefs and not surprise:
            browse = True
        if not (prefs or browse or surprise or
                re.search(r"\b(veg|vegetarian|jain|something|anything)\b", rest) and
                ("diet" in rules or "max_total" in rules or "max_eta_minutes" in rules) or
                re.search(r"\b(lunch|dinner|breakfast|snack|meal|food|khana)\b", rest)):
            prefs = await nlu.interpret(raw)
            if not prefs:
                return dialogue.retry(self.state, cart)
        for key in ("options","places","browse","quantity","quote","proposal"):
            self.state.pop(key,None)
        self.state["breakfast"]=breakfast
        return await self.select(cart, prefs, qty, target, browse, surprise, rest, guessed=fuzzy)

    def restaurant_page(self, shops, offset=0):
        offset = offset if offset < len(shops) else 0
        current = shops[offset:offset+3]
        self.state.update(places=[r["id"] for r in current], shops=shops, shop_offset=offset+len(current))
        label = "breakfast places" if self.state.get("breakfast") else "restaurants"
        lead = (f"I found {len(shops)} open {label} in {self.profile.city}." if not offset else
                f"More {label} in {self.profile.city}.")
        return message("restaurants", lead+" Choose a restaurant by name or number.",
                       restaurants=shops[offset:], more=offset+len(current)<len(shops))

    def show_choices(self, options, qty, lead, more=False):
        self.state.update(options=options,option_qty=qty)
        self.state.pop("places", None)
        return message("options", lead, options=options, portions=qty, more=more,
                       limit=min(self.profile.budget,self.state["rules"].get("max_total",self.profile.budget)))

    async def select(self, cart, prefs, qty, target, browse, surprise, text, offset=0, guessed=False, alternative=False):
        rules = self.state["rules"]
        # Browsing compares whole meals. The current cart is touched only after a selection.
        explicit_pick = bool(re.fullmatch(r"D[0-9]{4}", prefs.get("query", "")))
        used = 0 if browse or explicit_pick or alternative else cart["total"] - (target["subtotal"] if target else 0)
        cap = min(self.profile.budget, rules.get("max_total", self.profile.budget))
        same = cart["restaurant"]["id"] if cart["restaurant"] and used else None
        query = prefs.get("dish_query") or prefs.get("query", "")
        if query:
            exact = [d for d in DISHES.values() if d.id == query or query == d.name.lower().split(" (")[0]]
            if exact and all(conflict(d, self.profile, rules.get("diet"), rules["exclude_allergens"]) for d in exact):
                reason = conflict(exact[0], self.profile, rules.get("diet"), rules["exclude_allergens"])
                return message("refuse", f"{reason} Would you like a different dish?")
        args = {**prefs, **{k: v for k, v in rules.items() if k != "max_total"},
                "max_price": max(0, (cap - used) // qty)}
        results = await self.call("search_restaurants", **args)
        meal, favourites = nlu.category_now()
        def rank(pair):
            r, d = pair
            score = 2 * d["rating"] + r["rating"] - d["eta_minutes"] / 50
            if surprise and any(w in d["name"].lower() for w in favourites):
                score += 4
            if "cheap" in text or "cheapest" in text:
                score -= d["price"]
            if "quick" in text or "fastest" in text:
                score -= d["eta_minutes"]
            prefer_meat = self.profile.diet == "nonveg" and browse and not query and not prefs and not text.endswith("first")
            return (prefer_meat and d["veg_type"] != "nonveg"), -score, d["price"], d["id"]
        candidates = [(r, d) for r in results["restaurants"] if not same or r["id"] == same
                      for d in r["matches"] if not target or d["id"] != target["id"]]
        if not query and prefs.get("cuisine") != "Desserts" and not browse:
            candidates = [pair for pair in candidates if pair[0]["cuisine"] != "Desserts"]
        candidates.sort(key=rank)
        if not candidates:
            if same and query and not target:
                return await self.select(cart, prefs, qty, None, False, surprise, text, alternative=True)
            if explicit_pick:
                return message("no_options", "This dish is outside your current filters. Check preferences, or start a new chat to remove temporary filters.")
            if browse and not prefs:
                return message("no_options", "No dishes match these limits. Check your budget, city and exclusions, or start a new chat to reset temporary filters.")
            if prefs.get("query") in RESTAURANTS and prefs.get("dish_query"):
                branch = RESTAURANTS[prefs["query"]]
                return dialogue.prompt(f"No matching {prefs['dish_query']} at {branch.name}. Your cart is unchanged.",
                                       "Show menu "+branch.name, "Other restaurants", kind="unavailable")
            return await self.unavailable(args, qty, used, cap, same)
        if browse:
            options, seen = [], set()
            for r, d in candidates:
                base = d["name"].split(" (")[0]
                if base not in seen:
                    options.append({**d, "restaurant": r["name"]})
                    seen.add(base)
            if offset >= len(options):
                offset = 0
            visible = options[offset:offset+4]
            self.state["browse"] = dict(prefs=prefs, qty=qty, sort=text, offset=offset+len(visible))
            rid = prefs.get("query")
            if rid in RESTAURANTS:
                lead = f"Here’s the menu at {RESTAURANTS[rid].name}."
            elif guessed:
                lead = f"I heard “{query}”. Are these the dishes you meant?"
            elif prefs.get("breakfast"):
                lead = f"Breakfast picks in {self.profile.city}."
            else:
                lead = f"Here are my picks in {self.profile.city}."
            if cart["items"]:
                lead += " Your cart is unchanged."
            return self.show_choices(visible, qty, lead+" Choose by name or number.", offset+len(visible)<len(options))
        r, d = candidates[0]
        menu = await self.call("get_menu", restaurant_id=r["id"])
        if not menu["restaurant"]["is_open"] or not any(x["id"] == d["id"] for x in menu["dishes"]):
            raise RuleError("That dish is no longer available.")
        if (explicit_pick or alternative) and not target:
            return await self.choose(cart, {**d, "restaurant": r["name"]}, qty)
        return await self.change(cart, d["id"], qty, "swap" if target else "add",
                                 target["id"] if target else None,
                                 f"My {meal} pick is " if surprise else "")

    async def unavailable(self, args, qty, used, cap, same):
        name = args.get("dish_query") or args.get("query") or args.get("cuisine") or "a dish"
        if same:
            return message("kept", "That doesn’t fit your existing cart. Browse other restaurants or review your cart.")
        if qty > 1:
            # Get quotes only, never silently substitute a different dish or raise the cap.
            quote = {**args, "max_price": self.profile.budget}
            matches = (await self.call("search_restaurants", **quote))["restaurants"]
            alternative = False
            if not matches and args.get("dish_query") and " " in name and not args.get("query"):
                quote["dish_query"] = name.split()[0]
                matches = (await self.call("search_restaurants", **quote))["restaurants"]
                alternative = True
            if matches:
                dish = min((d for r in matches for d in r["matches"]), key=lambda d: d["price"])
                cost = qty * dish["price"] + used
                why = f"I couldn’t find {name} here. An alternative, " if alternative else ""
                high = " It also needs two confirmations above ₹2,000." if cost > 2000 else ""
                if cost > cap or alternative:
                    count = min(qty, (cap-used)//dish["price"])
                    if count > 0:
                        # Show only real, affordable quantities. No option is added until chosen.
                        unique = {}
                        offers = sorted(((r,d) for r in matches for d in r["matches"]
                                         if d["price"]*count+used <= cap),
                                        key=lambda pair: (pair[1]["price"],-pair[1]["rating"]))
                        for r, d in offers:
                            unique.setdefault(d["name"].split(" (")[0], {**d,"restaurant":r["name"]})
                        lead = (f"I couldn’t find {name} in {self.profile.city}. " if alternative else "")
                        if cost > cap:
                            lead += f"{qty} × {dish['name']} would be ₹{cost:,}, over ₹{cap:,}.{high} "
                        lead += (f"These are different dishes for {count}." if alternative else
                                 f"These portions fit your limit for {count}.")
                        result = self.show_choices(list(unique.values())[:3], count,
                                                   lead+" Nothing added. Which would you like?")
                        if cost > cap:
                            result.update(kind="over_budget",quoted_total=cost,alternative=alternative)
                        return result
                    if cost > cap:
                        return message("over_budget", f"{why}{qty} × {dish['name']} would be ₹{cost:,}, "
                                       f"over your ₹{cap} limit.{high} Nothing added. Would you like other options?",
                                       quoted_total=cost, alternative=alternative)
        if args.get("cuisine") == "Desserts" and not args.get("query"):
            return dialogue.prompt(f"No eligible dessert in {self.profile.city} for up to ₹{args['max_price']}. "
                                   "Should I show other foods under the same limit?",
                                   "Show options", "Edit preferences", kind="unavailable")
        return message("unavailable", f"I couldn’t find {name} in {self.profile.city} that fits your "
                       "diet, exclusions, time and budget. Would you like other options?")


async def respond(uid, token, text, emit, *, voice=False):
    async with connected(token) as session:
        bot = Genie(uid, session, emit)
        try:
            response = await bot.turn(text, voice=voice)
        except RuleError as exc:
            response = message("blocked", str(exc))
        if response["kind"] in ("refuse", "unavailable"):
            bot.state["offer_options"] = True
        store.chat_state(uid, bot.state)
        return response
