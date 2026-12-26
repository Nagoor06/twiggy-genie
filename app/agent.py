"""Explicit dialogue states. Only the consent transition can reach place_order."""
import re

from . import language as nlu
from . import store
from .catalog import DISHES, RuleError, conflict
from .commerce import change_preference, customer
from .protocol import connected, invoke


def summary(name, data):
    if name == "search_restaurants":
        return f"{len(data['restaurants'])} restaurants matched"
    if name == "get_menu":
        return f"{data['restaurant']['name']} · {len(data['dishes'])} eligible dishes"
    if "status" in data:
        return data["status"].replace("_", " ").title()
    return f"{sum(x['quantity'] for x in data['items'])} portions · ₹{data['total']}"


def message(kind, text, **fields):
    return {"kind": kind, "text": text, **fields}


def question(text="What dish or cuisine are you in the mood for?", **fields):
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
        self.state["revision"] = cart["revision"]
        warning = " This needs two confirmations because it’s above ₹2,000." if snap["requires_second_confirmation"] else ""
        return message("preview", f"{prefix}{show_cart(cart)} from {cart['restaurant']['name']} "
                       f"for ₹{cart['total']}. About {cart['eta_minutes']} min to "
                       f"{cart['address']}, {cart['city']}.{warning} Shall I place this order?", cart=cart)

    async def consent(self, token):
        if not token:
            return question("What would you like me to preview before ordering?")
        receipt = await self.call("place_order", confirmation_id=token,
                                  confirm_high_value=self.state.pop("second", False))
        if receipt["status"] == "RECONFIRM_REQUIRED":
            self.state.update(pending=receipt["confirmation_id"], second=True)
            return message("reconfirm", f"₹{receipt['total']:,} is above ₹2,000. "
                           "Please confirm a second time. Place this order?")
        self.state.clear()
        order = receipt["order"]
        return message("placed", f"Order {order['order_id']} placed! I’ll keep you updated here.",
                       order=order)

    async def change(self, cart, did, qty, mode, replace=None, prefix=""):
        rules = self.state.get("rules", {})
        updated = await self.call("add_to_cart", dish_id=did, quantity=qty, mode=mode,
                                  replace_dish_id=replace, expected_revision=cart["revision"], **rules)
        return await self.preview(updated, prefix)

    def settings(self, patch):
        self.state.clear()
        names = {"veg": "Vegetarian", "nonveg": "Non-vegetarian", "jain": "Jain", "eggetarian": "Eggetarian"}
        if patch:
            try:
                self.profile, cart = change_preference(self.uid, self.profile, patch)
            except RuleError as exc:
                return message("profile_conflict", f"{exc} I kept your original preferences. "
                               "Review your cart or clear it before changing settings.")
            suffix = " I kept your cart." if cart.items else " Nothing added to your cart."
            if "diet" in patch:
                label = "Diet set to " + names[self.profile.diet] + "."
            elif "budget" in patch:
                label = f"Budget set to ₹{self.profile.budget}."
            else:
                label = f"Delivery city set to {self.profile.city}."
        else:
            label, suffix = "Here are your current preferences.", " Use Edit to make changes."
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
                return message("switch", f"{dish['name']} from {dish['restaurant']} costs ₹{qty*dish['price']}. "
                               f"Replace your ₹{cart['total']} cart from {cart['restaurant']['name']}? "
                               "Say “replace cart” or “keep cart”.")
        return await self.change(cart, dish["id"], qty, "add")

    async def turn(self, raw, *, voice=False):
        text = nlu.normalize(raw)
        patch = nlu.profile_command(text)
        if patch is not None:
            return self.settings(patch)
        switch = self.state.pop("switch", None)
        if text in {"keep cart", "replace cart", "replace my cart", "switch restaurant"}:
            self.state.pop("pending", None)
            self.state.pop("second", None)
        if text == "keep cart" or (switch and text in nlu.NO):
            return message("kept", "Your cart is unchanged. Want to review it or keep browsing?")
        if switch and text in nlu.YES:
            self.state["switch"] = switch
            return message("switch", "Please say “replace cart” to swap your items or “keep cart” to leave them as they are.")
        if text in {"replace cart", "replace my cart", "switch restaurant"}:
            if not switch:
                return message("kept", "Choose an alternative first. Your cart is unchanged.")
            did, qty, revision = switch
            cart = await self.call("view_cart")
            if cart["revision"] != revision:
                return message("kept", "Your cart changed. Review it before replacing anything.")
            return await self.change(cart, did, qty, "replace_cart")
        if voice and (text in nlu.YES or text == "confirm total"):
            if not self.state.get("pending"):
                return question("Please review your cart before confirming an order.")
            required = "confirm total" if self.state.get("second") else "confirm order"
            if text != required:
                return message("voice_check", f'For checkout, say “{required}” or use the button below.',
                               second=bool(self.state.get("second")))
            text = "yes"
        pending = self.state.pop("pending", None)
        more = self.state.pop("offer_options", False)
        if text in nlu.YES:
            if more and not pending:
                text = "show options"
            else:
                return await self.consent(pending)
        self.state.pop("second", None)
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
            return await self.preview(cart)
        if text in {"empty cart", "clear cart", "clear my cart", "start over", "remove all"}:
            self.state.clear()
            return await self.change(cart, "", 0, "clear")
        self.state.setdefault("rules", {"exclude_allergens": []})
        self.state["revision"] = cart["revision"]
        browsing_more = text in {"show more", "show more options", "more options", "next", "more", "next page"}
        if browsing_more or text in {"cheapest first", "fastest first"}:
            page = self.state.get("browse", {})
            self.state.pop("options", None)
            return await self.select(cart, page.get("prefs", {}), page.get("qty", 1), None, True,
                                     False, page.get("sort", "") if browsing_more else text,
                                     page.get("offset", 0) if browsing_more else 0)
        self.state.pop("browse", None)
        rest, rules = nlu.limits(text, self.state.get("rules", {}))
        self.state.update(rules=rules, revision=cart["revision"])
        places = self.state.pop("places", [])
        if re.search(r"\b(restaurants|places to eat|nearby places|open places|restaurants near me)\b", rest):
            filters = nlu.preferences(rest)
            results = await self.call("search_restaurants", **filters,
                                      **{k:v for k,v in rules.items() if k != "max_total"},
                                      max_price=min(self.profile.budget,rules.get("max_total", self.profile.budget)))
            shops = [{k:r[k] for k in ("id","name","cuisine","rating","eta_minutes","min_price")}
                     for r in results["restaurants"]]
            if not shops:
                return message("no_options", "No restaurants matched. Check your filters or try a different city.")
            self.state.pop("options", None)
            self.state["places"] = [r["id"] for r in shops]
            return message("restaurants", f"I found {len(shops)} open in {self.profile.city}. "
                           f"Try {shops[0]['name']} or choose a restaurant to see its menu.", restaurants=shops)
        if places:
            ordinal = re.fullmatch(r"(?:show |open )?(?:the )?(first|second|third|fourth|fifth|[1-9]|1[0-9]|20)(?: one| restaurant| menu)?", rest)
            if ordinal:
                words = ["first", "second", "third", "fourth", "fifth"]
                pos = int(ordinal[1])-1 if ordinal[1].isdigit() else words.index(ordinal[1])
                if pos >= len(places):
                    return question("Which of the listed restaurants should I open?")
                rest = "show menu " + places[pos].lower()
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
        options = self.state.pop("options", [])
        choice = re.fullmatch(r"(?:add |the |i(?:’|')ll take the )?(first|second|third|fourth|fifth|[1-5])(?: one| option)?", rest)
        if choice and options:
            pos = ["first", "second", "third", "fourth", "fifth"]
            idx = int(choice[1]) - 1 if choice[1].isdigit() else pos.index(choice[1])
            if idx >= len(options):
                return question("Which of the listed dishes would you like?")
            return await self.choose(cart, options[idx], self.state.get("option_qty", 1))
        if options:
            named = [o for o in options if rest.removeprefix("add ") in {
                o["id"].lower(), o["name"].lower(), o["name"].lower().split(" (")[0]}]
            if len(named) == 1:
                return await self.choose(cart, named[0], self.state.get("option_qty", 1))
        qty = nlu.quantity(rest)
        swap = bool(re.search(r"\b(swap|replace|switch|instead|less spicy|milder|more spicy|spicier)\b", rest))
        remove = rest.startswith(("remove ", "delete ", "drop "))
        resize = bool(re.search(r"\b(make (?:it|that)|change (?:it )?to|double|quantity|two instead)\b", rest))
        if (swap or remove or resize) and not items:
            return question("Your cart is empty. Which dish should I start with?")
        target = None
        if swap or remove or resize:
            hits = [x for x in items if x["id"].lower() in rest or
                    any(w in rest.split() for w in x["name"].lower().split() if len(w) > 3)]
            if len(items) == 1:
                target = items[0]
            elif len(hits) == 1:
                target = hits[0]
            else:
                return question("Which cart item do you mean, " + show_cart(cart) + "?")
            if remove:
                return await self.change(cart, target["id"], 0, "set")
            if resize and qty and not swap:
                return await self.change(cart, target["id"], qty, "set")
            if swap:
                rest = re.split(r"\b(?:for|with|to)\b", rest)[-1]
        if resize and not swap and not qty:
            return question("How many portions should I put in your cart?")
        qty = qty or (target["quantity"] if target else 1)
        prefs = nlu.preferences(rest)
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
        if prefs.get("query","").startswith("R") and "dish_query" not in prefs and not surprise:
            browse = True
        if not (prefs or browse or surprise or
                re.search(r"\b(veg|vegetarian|jain|something|anything)\b", rest) and
                ("diet" in rules or "max_total" in rules or "max_eta_minutes" in rules) or
                re.search(r"\b(lunch|dinner|breakfast|snack|meal|food|khana)\b", rest)):
            prefs = await nlu.interpret(raw)
            if not prefs:
                return question()
        return await self.select(cart, prefs, qty, target, browse, surprise, rest)

    async def select(self, cart, prefs, qty, target, browse, surprise, text, offset=0):
        rules = self.state["rules"]
        # Browsing compares whole meals. The current cart is touched only after a selection.
        explicit_pick = bool(re.fullmatch(r"D[0-9]{4}", prefs.get("query", "")))
        used = 0 if browse or explicit_pick else cart["total"] - (target["subtotal"] if target else 0)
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
            if explicit_pick:
                return message("no_options", "This dish is outside your current filters. Check preferences, or start a new chat to remove temporary filters.")
            if browse and not prefs:
                return message("no_options", "No dishes match these limits. Check your budget, city and exclusions, or start a new chat to reset temporary filters.")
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
            self.state.update(options=visible, option_qty=qty,
                              browse=dict(prefs=prefs, qty=qty, sort=text, offset=offset+len(visible)))
            lead = "Your cart stays as it is while you browse." if cart["items"] else f"Here are my picks in {self.profile.city}."
            return message("options", lead + " Choose a dish by name or number.", options=visible,
                           portions=qty, more=offset+len(visible)<len(options), limit=cap)
        r, d = candidates[0]
        menu = await self.call("get_menu", restaurant_id=r["id"])
        if not menu["restaurant"]["is_open"] or not any(x["id"] == d["id"] for x in menu["dishes"]):
            raise RuleError("That dish is no longer available.")
        if explicit_pick and not target:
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
            if not matches and " " in name:
                quote["dish_query"] = name.split()[0]
                matches = (await self.call("search_restaurants", **quote))["restaurants"]
                alternative = True
            if matches:
                dish = min((d for r in matches for d in r["matches"]), key=lambda d: d["price"])
                cost = qty * dish["price"] + used
                why = f"I couldn’t find {name} here. An alternative, " if alternative else ""
                high = " It also needs two confirmations above ₹2,000." if cost > 2000 else ""
                if cost > cap:
                    return message("over_budget", f"{why}{qty} × {dish['name']} would be ₹{cost:,}, "
                                   f"over your ₹{cap} limit.{high} Nothing added. Would you like fewer portions?",
                                   quoted_total=cost, alternative=alternative)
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
