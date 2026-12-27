"""Explicit dialogue states. Only the consent transition can reach place_order."""
import re
import secrets
import time

from . import language as nlu
from . import store, dialogue, matching
from .catalog import DISHES, RESTAURANTS, RuleError, conflict
from .commerce import change_preference, customer
from .conversation import Action, CHECKOUT, Conversation, LISTS, Phase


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
    def __init__(self, uid, invoke, emit):
        self.uid, self.invoke, self.emit = uid, invoke, emit
        self.profile = customer(uid)
        self.flow = Conversation(store.chat_state(uid))
        self.state = self.flow.data

    async def call(self, name, **kwargs):
        await self.emit("tool", {"name": name})
        try:
            data = await self.invoke(name, kwargs)
        except RuleError:
            await self.emit("result", {"name": name, "summary": "Request blocked"})
            raise
        await self.emit("result", {"name": name, "summary": summary(name, data)})
        return data

    def review_prompt(self, cart, prefix=""):
        if self.flow.phase == Phase.FINAL:
            if self.state["high"]:
                return message("reconfirm", f"Final check: ₹{cart['total']:,}. Shall I place this order?",
                               second=True, confirmation_step=2, total=cart["total"])
            return message("voice_check", f"Final check: {show_cart(cart)} for ₹{cart['total']:,}. "
                           "Shall I place this order?", second=True, confirmation_step=2, cart=cart)
        warning = (" I’ll ask for two confirmations." if self.state["voice_required"] else
                   " This needs two confirmations because it’s above ₹2,000." if self.state["high"] else "")
        return message("preview", f"{prefix}{show_cart(cart)} from {cart['restaurant']['name']} "
                       f"for ₹{cart['total']}. About {cart['eta_minutes']} min to "
                       f"{cart['address']}, {cart['city']}.{warning} Shall I place this order?", cart=cart,
                       voice_checkout=self.state["voice_required"], confirmation_step=1)

    async def preview(self, cart, prefix=""):
        self.flow.enter(Phase.READY, revision=cart["revision"])
        if not cart["items"]:
            self.flow.reset()
            return message("cart", "Your cart is empty.", cart=cart)
        snap = await self.call("preview_order", expected_revision=cart["revision"])
        self.flow.enter(Phase.REVIEW, pending=snap["confirmation_id"], expires=snap["expires_at"],
                        voice_required=self.voice_turn, high=snap["requires_second_confirmation"])
        return self.review_prompt(cart, prefix)

    async def checkout(self, cart, action):
        """Repetition reads the current check without extending or advancing it."""
        state = self.state
        if not cart["items"] or time.time() >= state["expires"]:
            self.flow.reset()
            return question("Your order preview expired. Review your cart to start again.")
        if action != Action.APPROVE:
            return self.review_prompt(cart)
        first = self.flow.phase == Phase.REVIEW
        voice = state["voice_required"] or self.voice_turn
        if first and voice and not state["high"]:
            self.flow.enter(Phase.FINAL, pending=state["pending"], expires=state["expires"],
                            voice_required=True, high=False)
            return self.review_prompt(cart)
        token, high, expires = state["pending"], state["high"], state["expires"]
        self.flow.enter(Phase.READY)
        receipt = await self.call("place_order", confirmation_id=token, confirm_high_value=high and not first)
        if receipt["status"] == "RECONFIRM_REQUIRED":
            self.flow.enter(Phase.FINAL, pending=receipt["confirmation_id"], expires=expires,
                            voice_required=voice, high=True)
            return self.review_prompt(cart)
        order = receipt["order"]
        self.flow.reset()
        self.flow.enter(Phase.TRACKING, order_id=order["order_id"])
        return message("placed", f"Order {order['order_id']} placed! I’ll keep you updated here.", order=order)

    async def change(self, cart, did, qty, mode, replace=None, prefix=""):
        rules = self.state.get("rules", {})
        updated = await self.call("add_to_cart", dish_id=did, quantity=qty, mode=mode,
                                  replace_dish_id=replace, expected_revision=cart["revision"], **rules)
        return await self.preview(updated, prefix)

    def settings(self, patch, *, clear_revision=None):
        previous_rules = self.state.get("rules", {})
        quote = self.state.get("quote")
        self.flow.reset()
        names = {"veg": "Vegetarian", "nonveg": "Non-vegetarian", "jain": "Jain", "eggetarian": "Eggetarian"}
        if patch:
            try:
                self.profile, cart = change_preference(self.uid, self.profile, patch, clear_revision=clear_revision)
            except RuleError as exc:
                return message("profile_conflict", f"{exc} I kept your original preferences. "
                               "Review your carts before changing settings.")
            suffix = " I kept your cart." if cart.items else " Nothing added to your cart."
            if "city" in patch and "diet" in patch:
                label = f"Delivery city set to {self.profile.city}. Diet set to {names[self.profile.diet]}."
            elif "diet" in patch:
                label = "Diet set to " + names[self.profile.diet] + "."
            elif "budget" in patch:
                label = f"Budget set to ₹{self.profile.budget}."
                self.state.update(revision=cart.revision, rules={k:v for k,v in previous_rules.items() if k != "max_total"})
                self.state["rules"].setdefault("exclude_allergens", [])
                if quote and not quote["replacing"] and quote["total"]<=self.profile.budget and len(cart.items)==1:
                    count = quote["qty"]
                    self.flow.enter(Phase.CONFIRM_QUANTITY, quantity=cart.items[0].id, count=count)
                    return dialogue.prompt(f"{label} I kept your cart. Change {cart.items[0].name} to {count} portions?",
                                           f"Make it {count}","Keep cart",kind="profile")
            else:
                label = f"Delivery city set to {self.profile.city}."
        else:
            label, suffix = "Here are your current preferences.", " Use Edit to make changes."
        if not patch:
            suffix = f" Your per-order budget is ₹{self.profile.budget:,}. Use Edit to make changes."
        if clear_revision is not None:
            suffix = " Your new cart is empty."
        return message("profile", label + suffix, settings={
            "diet": names[self.profile.diet], "budget": self.profile.budget,
            "city": self.profile.city, "allergens": self.profile.allergens})

    async def choose(self, cart, dish, qty):
        """An option is a quote. Changing restaurants needs separate consent."""
        if cart["items"]:
            cap = min(cart["budget"], self.state["rules"].get("max_total", cart["budget"]))
            if (cart["restaurant"]["id"] != dish["restaurant_id"] or
                    cart["total"] + qty * dish["price"] > cap):
                other = cart.get("saved")
                separate = cart["restaurant"]["id"] != dish["restaurant_id"]
                price = qty*dish["price"]
                if other and other["restaurant"]["id"] == dish["restaurant_id"]:
                    self.flow.enter(Phase.COMPARE)
                    return dialogue.prompt(f"You already have a cart at {dish['restaurant']}. Switch to it before adding {dish['name']}?",
                                           "Switch carts","Keep cart")
                can_compare = bool(separate and not other)
                self.flow.enter(Phase.SWITCH, proposal=[dish["id"], qty, cart["revision"]], can_compare=can_compare)
                return message("switch", f"{qty} × {dish['name']} from {dish['restaurant']} costs ₹{price:,}. "
                               f"Replace your ₹{cart['total']:,} cart from {cart['restaurant']['name']}" +
                               (" or keep both carts?" if can_compare else "?"),
                               can_compare=can_compare)
        if cart.get("saved") and cart["saved"]["restaurant"]["id"] == dish["restaurant_id"]:
            return dialogue.prompt("That restaurant has a saved cart. Switch to it first?", "Switch carts","Keep cart")
        return await self.change(cart, dish["id"], qty, "add")

    def clarify(self, cart, repeat=False):
        phase = self.flow.phase
        if phase == Phase.PORTIONS:
            count = self.state.get("portions")
            if count:
                unit = "portion" if count == 1 else "portions"
                return dialogue.prompt(f"Which dish would you like {count} {unit} of?", "Show options", "Keep cart")
            return dialogue.prompt("Your cart is empty. How many portions should I look for?",
                                   "Make it 2", "Make it 3")
        if phase == Phase.CLEAR_CONFIRM:
            return dialogue.prompt(f"Should I clear your ₹{cart['total']:,} food cart? Say yes or no.",
                                   "Clear cart", "Keep cart")
        if phase in {Phase.CITY, Phase.MOVE}:
            patch = self.state.get("patch", {})
            city = patch.get("city")
            diet = patch.get("diet")
            diet_label = {"veg": "vegetarian", "nonveg": "non-vegetarian"}.get(diet, diet)
            change = f" and set your diet to {diet_label}" if diet else ""
            if phase == Phase.MOVE:
                what = ("both carts" if cart["items"] else "your saved cart") if cart.get("saved") else f"your ₹{cart['total']:,} cart"
                return dialogue.prompt(f"To switch to {city}{change}, I’d need to empty {what}. "
                                       "Say “clear and switch” to do that, or “keep cart” to stay here.",
                                       "Clear and switch", "Keep cart", kind="profile_conflict")
            if city:
                return dialogue.prompt(f"Did you mean to switch to {city}{change}?", city, "No")
            return dialogue.prompt("Which delivery city should I use? I can deliver in Bengaluru, Chennai, "
                                   "Delhi, Hyderabad, Mumbai or Pune.", "Edit preferences")
        if phase == Phase.SWITCH:
            choices = "Replace your current cart or keep it?"
            if self.state["can_compare"]:
                choices = "Keep both carts, replace the current one or keep it unchanged?"
            return message("switch", choices, can_compare=self.state["can_compare"])
        if phase == Phase.BUDGET:
            return dialogue.budget_followup(self.state, cart)
        if phase == Phase.COMPARE:
            return dialogue.prompt("Which cart should I review, the first or the second?",
                                   "Review cart", "Switch carts")
        if phase == Phase.CONFIRM_QUANTITY:
            return dialogue.prompt(f"Change the quantity to {self.state['count']} portions?",
                                   f"Make it {self.state['count']}", "Keep cart")
        if phase in LISTS or phase == Phase.QUANTITY:
            return dialogue.retry(self.state, cart)
        if repeat and self.state.get("last_prompt"):
            return question(self.state["last_prompt"])
        if phase == Phase.ALTERNATIVES:
            return dialogue.prompt("Would you like to see other dishes?", "Show options", "Review cart")
        if cart["items"]:
            return dialogue.prompt("Please review your cart before confirming an order.", "Review cart", "Show options")
        return question("Please review a cart before confirming an order. What would you like to find?")

    async def turn(self, raw, *, voice=False):
        self.voice_turn = voice
        cart = await self.call("view_cart")
        previous = self.flow.phase
        changed = self.flow.bind(cart["revision"])
        decision = self.flow.resolve(raw, voice)
        action, text = decision.action, decision.text
        phase = self.flow.phase
        if changed and previous in CHECKOUT and (action in {Action.CLARIFY, Action.REPEAT} or
                                                  (voice and nlu.voice_affirmation(raw))):
            return question("Your cart changed. Review it again before confirming.")
        if action == Action.ANOTHER:
            # Keep the last search filters but discard any outstanding checkout.
            search = self.state["surprise"]
            self.flow.enter(Phase.READY)
            return await self.select(cart, search["prefs"], search["qty"], None, True, True, "surprise me")
        if phase in CHECKOUT:
            if action in {Action.APPROVE, Action.REPEAT, Action.CLARIFY}:
                return await self.checkout(cart, action)
            # A new request or edit always voids the previous approval.
            self.flow.enter(Phase.READY)
        if action in {Action.REPEAT, Action.CLARIFY}:
            return self.clarify(cart, action == Action.REPEAT)
        if action in {Action.KEEP, Action.DECLINE}:
            self.flow.enter(Phase.READY)
            if action == Action.KEEP:
                return dialogue.prompt("Okay, I left your cart unchanged.", "Review cart", "Show options", kind="kept")
            return message("declined", "I won’t place the order. You can still edit your cart.")
        if action == Action.ASK_BUDGET:
            self.flow.enter(Phase.BUDGET, quote=self.state.get("quote"))
            return dialogue.budget_followup(self.state, cart)
        if action == Action.SET_BUDGET:
            patch = nlu.profile_command("set budget to " + text)
            if not patch:
                return question("Which budget between 1 and 100,000 rupees should I use?")
            return self.settings(patch)
        if action == Action.EXPIRED:
            self.flow.enter(Phase.READY)
            return dialogue.prompt("That request expired. I kept your settings and cart. What would you like to do?",
                                   "Review cart", "Edit preferences")
        if action == Action.INCOMPLETE:
            self.flow.enter(Phase.READY)
            return dialogue.prompt("I left your cart unchanged. I can help with food, but I don’t manage payment cards. "
                                   "What would you like to do?", "Review cart", "Clear cart", "Keep cart")
        if action == Action.ASK_CLEAR:
            if phase == Phase.CLEAR_CONFIRM and not voice:
                return dialogue.prompt("I can’t delete payment cards. To empty the food cart, choose Clear cart below.",
                                       "Clear cart", "Keep cart")
            if not cart["items"]:
                self.flow.enter(Phase.READY)
                return dialogue.prompt("Your active food cart is already empty.", "Show options")
            self.flow.enter(Phase.CLEAR_CONFIRM, until=time.time()+45)
            return self.clarify(cart)
        if action == Action.ASK_CITY:
            self.flow.enter(Phase.CITY, patch=decision.patch, until=time.time()+60)
            return self.clarify(cart)
        if action == Action.MOVE:
            return self.settings(decision.patch, clear_revision=cart["revision"])
        if action == Action.PROFILE:
            patch = decision.patch or {}
            if (patch.get("city", self.profile.city) != self.profile.city
                    and (cart["items"] or cart.get("saved"))):
                self.flow.enter(Phase.MOVE, patch=patch, until=time.time()+60)
                return self.clarify(cart)
            return self.settings(patch)
        if action == Action.REVIEW:
            return await self.preview(cart)
        if action == Action.CLEAR:
            self.flow.reset()
            if not cart["items"]:
                return message("cart", "Your active cart is already empty.", cart=cart)
            result = await self.change(cart, "", 0, "clear")
            result["text"] = "Your cart is empty." if not cart.get("saved") else "I cleared the active cart. Your saved cart is still available."
            return result
        if action == Action.SWITCH:
            if not cart.get("saved"):
                return dialogue.prompt("You have no second cart yet. Choose another restaurant to compare.", "Restaurants","Review cart")
            return await self.change(cart, "", 1, "activate_saved", prefix="Switched carts. ")
        if action in {Action.REPLACE, Action.BOTH}:
            if action == Action.BOTH and not self.state["can_compare"]:
                return self.clarify(cart)
            did, qty, _ = self.state["proposal"]
            if action == Action.BOTH:
                return await self.change(cart, did, qty, "compare", prefix="Both carts saved. Reviewing ")
            return await self.change(cart, did, qty, "replace_cart")
        if action in {Action.TRACK, Action.CANCEL_ORDER}:
            order_id = re.search(r"\bTG-[0-9a-f]{12}\b", raw, re.I)
            requested = order_id[0] if order_id else self.state.get("order_id")
            order = await self.call("track_order", order_id=requested)
            if action == Action.CANCEL_ORDER:
                order = await self.call("cancel_order", order_id=order["order_id"])
            self.flow.enter(Phase.TRACKING, order_id=order["order_id"])
            return message("tracking", f"{order['order_id']} · {order['status'].replace('_',' ').title()}.", order=order)
        if action == Action.COMPARE:
            if cart.get("saved"):
                self.flow.enter(Phase.COMPARE)
                def describe(c):
                    return f"{c['restaurant']['name']} · ₹{c['total']:,} · {c['eta_minutes']} min" if c["items"] else "Empty"
                return dialogue.prompt(f"First (active): {describe(cart)}. Second: {describe(cart['saved'])}. Which cart would you like to review?",
                                       "Review cart","Switch carts")
            return dialogue.prompt("Choose an item from a different restaurant and tap Keep both carts to compare.",
                                   "Show restaurants","Review cart")
        if action == Action.NEXT:
            return await self.page(cart, text)
        if action == Action.REFINE:
            if phase == Phase.RESTAURANTS:
                return await self.request(cart, raw, "show restaurants " + text, refine=True)
            page = self.state.get("browse")
            if not page:
                return self.clarify(cart)
            rest, rules = self.flow.search_limits(text, refine=True)
            prefs = dict(page["prefs"])
            for key in ("min_spice", "max_spice"):
                if "spicy" in rest or "mild" in rest:
                    prefs.pop(key, None)
            prefs.update(nlu.preferences(rest))
            self.flow.enter(Phase.READY, rules=rules, breakfast=prefs.get("breakfast", False))
            return await self.select(cart, prefs, page["qty"], None, True, False, page["sort"])
        if action == Action.ACCEPT_QUANTITY:
            return await self.resize(cart, str(self.state["count"]))
        if action == Action.PICK_DISH:
            options = self.state["options"]
            if decision.index >= len(options):
                return self.clarify(cart)
            return await self.choose(cart, options[decision.index], self.state["option_qty"])
        if action == Action.PICK_SHOP:
            places = self.state["places"]
            if decision.index >= len(places):
                return self.clarify(cart)
            text = "show menu " + RESTAURANTS[places[decision.index]].name.lower()
        if action == Action.ALTERNATIVES:
            text = "show options"
        if action == Action.RESIZE:
            return await self.resize(cart, text)
        if phase in {Phase.CLEAR_CONFIRM, Phase.MOVE, Phase.CITY}:
            self.flow.enter(Phase.READY)
        return await self.request(cart, raw, text)

    async def page(self, cart, text):
        if text == "cheaper options":
            text = "cheapest first"
        more = text not in {"cheapest first", "fastest first"}
        if self.flow.phase == Phase.RESTAURANTS:
            shops = self.state.get("shops", [])
            if not shops:
                return self.clarify(cart)
            if more:
                return self.restaurant_page(shops, self.state["shop_offset"])
            field = "min_price" if text == "cheapest first" else "eta_minutes"
            return self.restaurant_page(sorted(shops, key=lambda r:r[field]))
        page = self.state.get("browse") or {}
        if more and not page:
            return dialogue.prompt("That’s the end of this list. Choose a dish or start another search.",
                                   "Show options", "Show restaurants")
        return await self.select(cart, page.get("prefs", {}), page.get("qty", 1), None, True,
                                 False, page.get("sort", "") if more else text,
                                 page.get("offset", 0) if more else 0)

    async def resize(self, cart, text):
        qty, uncertain = matching.edit_quantity(text, True)
        if not 1 <= qty <= 99:
            return question("How many portions would you like, from 1 to 99?")
        if self.flow.phase == Phase.PORTIONS:
            if uncertain:
                return dialogue.prompt(f"Did you mean {qty} portions? Say the number again to confirm.",
                                       f"Make it {qty}", "Keep cart")
            self.flow.enter(Phase.PORTIONS, portions=qty)
            return self.clarify(cart)
        target = next((d for d in cart["items"] if d["id"] == self.state["quantity"]), None)
        if self.state.get("proposal"):
            return await self.resize_proposal(cart, self.state["proposal"], qty, uncertain)
        if not target:
            self.flow.enter(Phase.READY)
            return question("Which dish should I change?")
        return await self.resize_item(cart, target, qty, uncertain)

    async def resize_proposal(self, cart, proposal, qty, uncertain):
        selected = DISHES[proposal[0]]
        option = dict(selected.model_dump(), restaurant=RESTAURANTS[selected.restaurant_id].name)
        warning = dialogue.budget_reply(self.flow, cart, option, qty, replacing=True, uncertain=uncertain)
        return warning or await self.choose(cart, option, qty)

    async def resize_item(self, cart, target, qty, uncertain):
        warning = dialogue.budget_reply(self.flow, cart, target, qty, uncertain=uncertain)
        if warning:
            return warning
        if uncertain:
            self.flow.enter(Phase.CONFIRM_QUANTITY, quantity=target["id"], count=qty)
            return dialogue.prompt(f"Did you mean {qty} portions of {target['name']}? "
                                   f"That would be ₹{qty*target['price']:,} for this item.",
                                   f"Make it {qty}", "Keep cart")
        return await self.change(cart, target["id"], qty, "set")

    async def request(self, cart, raw, text, refine=False):
        """Resolve a new request against the catalogue after contextual routing."""
        items = cart["items"]
        early = dialogue.early_reply(text, self.state, cart)
        if early:
            return early
        proposal = self.state.get("proposal")
        rest, rules = self.flow.search_limits(text, refine=refine)
        self.state.update(rules=rules, revision=cart["revision"])
        places = self.state.get("places", [])
        options = self.state.get("options", [])
        breakfast = bool(re.search(r"\b(breakfast|tiffin|morning meal|nashta)\b", rest))
        other = bool(re.search(r"\b(?:other|different|another) (?:places?|restaurants?)\b", rest))
        if re.search(r"\b(restaurants|places to eat|nearby places|open places|restaurants near me)\b", rest) or other:
            filters = dict(self.state.get("shop_filters", {})) if refine else {}
            if "spicy" in rest or "mild" in rest:
                filters.pop("max_spice", None)
                filters.pop("min_spice", None)
            filters.update(nlu.preferences(rest))
            if breakfast or (other and self.state.get("breakfast")):
                filters["breakfast"] = True
            self.flow.enter(Phase.READY, breakfast=filters.get("breakfast", False), shop_filters=filters)
            results = await self.call("search_restaurants", **filters,
                                      **{k:v for k,v in rules.items() if k != "max_total"},
                                      max_price=min(self.profile.budget,rules.get("max_total", self.profile.budget)))
            shops = [{k:r[k] for k in ("id","name","cuisine","rating","eta_minutes","min_price")}
                     for r in results["restaurants"]
                     if not (other and cart["restaurant"] and r["id"] == cart["restaurant"]["id"])]
            if not shops:
                return message("no_options", "No restaurants matched. Check your filters or try a different city.")
            return self.restaurant_page(shops)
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
        if len(restaurants)>1:
            self.flow.enter(Phase.RESTAURANTS, places=restaurants, breakfast=self.state.get("breakfast", False))
            return dialogue.retry(self.state,cart)
        if restaurants:
            requested = origin[1].strip() if origin else ""
            words, _ = matching.dish_terms(requested)
            rest = "show menu " + restaurants[0].lower() + (" " + " ".join(words) if words else "")
            breakfast = self.state.get("breakfast", False)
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
            return await self.resize_proposal(cart, proposal, spoken_qty, homophone)
        qty = spoken_qty or nlu.quantity(rest)
        swap = bool(re.search(r"\b(swap|replace|switch|instead|less spicy|milder|more spicy|spicier)\b", rest))
        remove = rest.startswith(("remove ", "delete ", "drop "))
        resize = spoken_qty is not None or bool(re.search(r"\b(make (?:it|that)|change (?:it )?to|double|quantity|two instead)\b", rest))
        if not items and rest in {"quantity", "change quantity", "set quantity", "change the quantity"}:
            self.flow.enter(Phase.PORTIONS)
            return self.clarify(cart)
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
                return await self.resize_item(cart, target, qty, homophone)
            if swap:
                rest = re.split(r"\b(?:for|with|to)\b", rest)[-1]
        if resize and not swap and not qty:
            self.flow.enter(Phase.QUANTITY, quantity=target["id"])
            return dialogue.prompt(f"How many portions of {target['name']} would you like?", "Make it 2", "Make it 3", "Keep cart")
        if self.flow.phase == Phase.PORTIONS and (terms or text in {"show options", "show me options"}):
            qty = qty or self.state.get("portions")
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
        browse = browse or fuzzy or breakfast or bool(prefs.get("snack"))
        # A fresh recommendation while a cart exists should not add a duplicate
        # or silently limit discovery to the current restaurant.
        if items and not target:
            if surprise:
                browse = True
            elif not prefs.get("dish_query") and not prefs.get("query"):
                browse = browse or bool(prefs and re.search(r"\b(?:meal|something|ideas)\b", rest))
        if prefs.get("query","").startswith("R") and "dish_query" not in prefs and not surprise:
            browse = True
        if not (prefs or browse or surprise or
                re.search(r"\b(veg|vegetarian|jain|something|anything)\b", rest) and
                ("diet" in rules or "max_total" in rules or "max_eta_minutes" in rules) or
                re.search(r"\b(lunch|dinner|breakfast|snack|meal|food|khana)\b", rest)):
            prefs = await nlu.interpret(raw)
            if not prefs:
                if self.flow.phase == Phase.PORTIONS:
                    return self.clarify(cart)
                return dialogue.retry(self.state, cart)
        self.flow.enter(Phase.READY, breakfast=breakfast)
        return await self.select(cart, prefs, qty, target, browse, surprise, rest, guessed=fuzzy)

    def restaurant_page(self, shops, offset=0):
        if offset >= len(shops):
            return dialogue.prompt("That’s the last page of restaurants. Pick one from this page or change the sort order.",
                                   "Cheapest first", "Fastest first", "Show restaurants")
        current = shops[offset:offset+3]
        self.flow.enter(Phase.RESTAURANTS, places=[r["id"] for r in current], shops=shops,
                        shop_offset=offset+len(current), breakfast=self.state.get("breakfast", False),
                        shop_filters=self.state.get("shop_filters", {}))
        label = "breakfast places" if self.state.get("breakfast") else "restaurants"
        lead = (f"I found {len(shops)} open {label} in {self.profile.city}." if not offset else
                f"More {label} in {self.profile.city}.")
        return message("restaurants", lead+" Choose a restaurant by name or number.",
                       restaurants=shops[offset:], more=offset+len(current)<len(shops))

    def show_choices(self, options, qty, lead, more=False, page=None):
        self.flow.enter(Phase.DISHES, options=options, option_qty=qty, browse=page,
                        breakfast=self.state.get("breakfast", False))
        return message("options", lead, options=options, portions=qty, more=more,
                       limit=min(self.profile.budget,self.state["rules"].get("max_total",self.profile.budget)))

    def surprise_pick(self, candidates, cart):
        """Sample highly ranked dishes without repeating sizes or other branches."""
        def base(dish):
            return dish["name"].split(" (")[0].casefold()

        occupied = {base(d) for basket in (cart, cart.get("saved")) if basket for d in basket["items"]}
        unique = {}
        for restaurant, dish in candidates:
            name = base(dish)
            if name not in occupied:
                unique.setdefault(name, (restaurant, dish))
        history = self.state.setdefault("recent_picks", [])
        unseen = [name for name in unique if name not in history]
        if unseen:
            # Ranking has already accounted for meal time, ratings and delivery.
            # Prefer a different kind of dish within the top group, e.g. a
            # vada after a dosa, before suggesting a second kind of dosa.
            top = unseen[:3]
            last = history[-1].split()[-1] if history else None
            selected = secrets.choice([name for name in top if name.split()[-1] != last] or top)
        else:
            # Rotate the least recently seen eligible dish only after exhausting
            # the current pool. A one-dish pool must not loop forever.
            selected = next((name for name in history[:-1] if name in unique), None)
            if selected is None:
                return None
            history.remove(selected)
        history.append(selected)
        return unique[selected]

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
        sort = {"cheapest first": "price", "fastest first": "eta"}.get(text)
        if sort:
            args["sort_by"] = sort
        results = await self.call("search_restaurants", **args)
        meal, favourites = nlu.category_now()
        def rank(pair):
            r, d = pair
            if sort:
                price, eta = d["price"], d["eta_minutes"]
                return (price, eta, -d["rating"], d["id"]) if sort == "price" else (eta, price, -d["rating"], d["id"])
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
        if not query and prefs.get("cuisine") != "Desserts" and (not browse or surprise):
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
        if surprise and not target:
            pick = self.surprise_pick(candidates, cart)
            if pick is None:
                return dialogue.prompt("I’m out of different picks that fit these preferences. "
                                       "Would you like to browse the menu?", "Show options", "Edit preferences")
            r, d = pick
            candidates = [pick]
            if browse:
                lead = f"My next {meal} pick is {d['name']} from {r['name']}."
                if cart["items"]:
                    lead += " Your cart is unchanged."
                result = self.show_choices([{**d, "restaurant": r["name"]}], qty, lead)
                result["surprise"] = True
                self.state["surprise"] = {"prefs": prefs, "qty": qty}
                return result
        if browse:
            options, seen = [], set()
            for r, d in candidates:
                base = d["name"].split(" (")[0]
                if base not in seen:
                    options.append({**d, "restaurant": r["name"]})
                    seen.add(base)
            if offset >= len(options):
                return dialogue.prompt("That’s the last page of dishes. Choose from this page or try another menu.",
                                       "Cheapest first", "Fastest first", "Show restaurants")
            visible = options[offset:offset+4]
            page = dict(prefs=prefs, qty=qty, sort=text, offset=offset+len(visible))
            rid = prefs.get("query")
            if rid in RESTAURANTS:
                lead = f"Here’s the menu at {RESTAURANTS[rid].name}."
            elif guessed:
                lead = f"I heard “{query}”. Are these the dishes you meant?"
            elif prefs.get("breakfast"):
                lead = f"Breakfast picks in {self.profile.city}."
            elif prefs.get("snack"):
                lead = f"Snack ideas in {self.profile.city}."
            else:
                lead = f"Here are my picks in {self.profile.city}."
            if cart["items"]:
                lead += " Your cart is unchanged."
            if sort:
                lead += " " + text.capitalize() + "."
            result = self.show_choices(visible, qty, lead+" Choose by name or number.",
                                       offset+len(visible)<len(options), page=page)
            result.update(sort=sort, sortable=True)
            return result
        r, d = candidates[0]
        menu = await self.call("get_menu", restaurant_id=r["id"])
        if not menu["restaurant"]["is_open"] or not any(x["id"] == d["id"] for x in menu["dishes"]):
            raise RuleError("That dish is no longer available.")
        if (explicit_pick or alternative) and not target:
            return await self.choose(cart, {**d, "restaurant": r["name"]}, qty)
        result = await self.change(cart, d["id"], qty, "swap" if target else "add",
                                   target["id"] if target else None,
                                   f"My {meal} pick is " if surprise else "")
        if surprise:
            result["surprise"] = True
            self.state["surprise"] = {"prefs": prefs, "qty": qty}
        return result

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
            city = self.profile.city
            open_here = any(r.city == city and r.cuisine == "Desserts" and r.is_open for r in RESTAURANTS.values())
            reason = (f"No dessert in {city} matches your preferences at this price." if open_here
                      else f"No dessert restaurants are open in the {city} demo menu.")
            return dialogue.prompt(f"{reason} Show other foods up to ₹{args['max_price']}?",
                                   "Show options", "Edit preferences", kind="unavailable")
        return message("unavailable", f"I couldn’t find {name} in {self.profile.city} that fits your "
                       "diet, exclusions, time and budget. Would you like other options?")


async def run_turn(bot, text, *, voice=False):
    """Share state management between the MCP server and the in-tab simulator."""
    try:
        response = await bot.turn(text, voice=voice)
    except RuleError as exc:
        response = message("blocked", str(exc))
    if response["kind"] in ("refuse", "unavailable"):
        bot.flow.enter(Phase.ALTERNATIVES)
    if response["kind"] == "blocked" and bot.flow.phase in CHECKOUT:
        bot.flow.enter(Phase.READY)
    bot.state["last_prompt"] = response["text"]
    response["conversation"] = bot.flow.public()
    store.chat_state(bot.uid, bot.state)
    return response


async def respond(uid, token, text, emit, *, voice=False):
    from .protocol import connected, invoke

    async with connected(token) as session:
        async def call_tool(name, args):
            return await invoke(session, name, args)

        return await run_turn(Genie(uid, call_tool, emit), text, voice=voice)
