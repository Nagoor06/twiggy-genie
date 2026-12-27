"""One dialogue state per customer. Only a reviewed cart can accept consent."""
from dataclasses import dataclass
from enum import StrEnum, auto
import re
import time

from . import language as nlu, matching


class Phase(StrEnum):
    READY = auto()
    RESTAURANTS = auto()
    DISHES = auto()
    QUANTITY = auto()
    PORTIONS = auto()
    CONFIRM_QUANTITY = auto()
    BUDGET = auto()
    SWITCH = auto()
    COMPARE = auto()
    ALTERNATIVES = auto()
    REVIEW = auto()
    FINAL = auto()
    TRACKING = auto()
    CLEAR_CONFIRM = auto()
    CITY = auto()
    MOVE = auto()


class Action(StrEnum):
    REQUEST = auto()
    REPEAT = auto()
    CLARIFY = auto()
    NEXT = auto()
    ANOTHER = auto()
    PICK_SHOP = auto()
    PICK_DISH = auto()
    RESIZE = auto()
    ACCEPT_QUANTITY = auto()
    REFINE = auto()
    SET_BUDGET = auto()
    ASK_BUDGET = auto()
    REPLACE = auto()
    BOTH = auto()
    KEEP = auto()
    COMPARE = auto()
    SWITCH = auto()
    ALTERNATIVES = auto()
    REVIEW = auto()
    APPROVE = auto()
    DECLINE = auto()
    TRACK = auto()
    CANCEL_ORDER = auto()
    CLEAR = auto()
    ASK_CLEAR = auto()
    ASK_CITY = auto()
    MOVE = auto()
    INCOMPLETE = auto()
    EXPIRED = auto()
    PROFILE = auto()


# The same short reply has different effects depending on the open question.
# Unlisted answers clarify. In particular there is no global "yes" handler.
ANSWERS = {
    Phase.RESTAURANTS: {"number": Action.PICK_SHOP, "more": Action.NEXT},
    Phase.DISHES: {"number": Action.PICK_DISH, "more": Action.NEXT},
    Phase.QUANTITY: {"number": Action.RESIZE, "no": Action.KEEP},
    Phase.PORTIONS: {"number": Action.RESIZE, "no": Action.KEEP},
    Phase.CONFIRM_QUANTITY: {"yes": Action.ACCEPT_QUANTITY, "number": Action.RESIZE, "no": Action.KEEP},
    Phase.BUDGET: {"number": Action.SET_BUDGET, "no": Action.KEEP},
    Phase.SWITCH: {"no": Action.KEEP, "replace": Action.REPLACE, "both": Action.BOTH},
    Phase.COMPARE: {"first": Action.REVIEW, "second": Action.SWITCH},
    Phase.ALTERNATIVES: {"yes": Action.ALTERNATIVES, "more": Action.ALTERNATIVES},
    Phase.REVIEW: {"yes": Action.APPROVE, "continue": Action.APPROVE},
    Phase.FINAL: {"yes": Action.APPROVE},
    Phase.CLEAR_CONFIRM: {"no": Action.KEEP},
    Phase.CITY: {"no": Action.KEEP},
    Phase.MOVE: {"no": Action.KEEP},
    Phase.TRACKING: {"status": Action.TRACK, "cancel_it": Action.CANCEL_ORDER},
}

HINTS = {
    Phase.RESTAURANTS: "Say a restaurant name or number",
    Phase.DISHES: "Say a dish name or number",
    Phase.QUANTITY: "Say how many portions you want",
    Phase.CONFIRM_QUANTITY: "Say “yes”, another quantity or “keep cart”",
    Phase.BUDGET: "Say the new budget in rupees",
    Phase.CLEAR_CONFIRM: "Say yes to empty the active cart or no to keep it",
    Phase.CITY: "Say the delivery city",
    Phase.MOVE: "Say “clear and switch” or “keep cart”",
    Phase.COMPARE: "Say “first” or “second”",
    Phase.ALTERNATIVES: "Say “yes” for other options",
    Phase.REVIEW: "First check: say “yes” or “confirm order”",
    Phase.FINAL: "Final check: say “yes” or “confirm total”",
}

CHECKOUT = {Phase.REVIEW, Phase.FINAL}
LISTS = {Phase.RESTAURANTS, Phase.DISHES}


@dataclass(frozen=True)
class Decision:
    action: Action
    text: str
    index: int | None = None
    patch: dict | None = None


class Conversation:
    def __init__(self, saved):
        # Never infer an approval stage from legacy flags or an unknown state.
        self.data = saved
        try:
            Phase(saved.get("phase"))
        except ValueError:
            self.reset()

    @property
    def phase(self):
        return Phase(self.data["phase"])

    def enter(self, phase, **slots):
        """Replace the prior question and all of its slots, including any approval."""
        shared = {key: self.data[key] for key in ("rules", "revision", "search_cap", "recent_picks") if key in self.data}
        self.data.clear()
        self.data.update(shared, phase=phase, **slots)

    def reset(self):
        # Menu history is independent of the basket. A new chat clears it.
        recent = self.data.get("recent_picks", [])
        self.data.clear()
        self.enter(Phase.READY, recent_picks=recent)

    def bind(self, revision):
        changed = self.data.get("revision", revision) != revision
        if changed:
            self.reset()
        self.data["revision"] = revision
        self.data.setdefault("rules", {"exclude_allergens": []})
        return changed

    def search_limits(self, text, *, refine=False):
        """A search may narrow an existing budget until the cart changes."""
        previous = self.data.get("rules", {})
        rest, current = nlu.limits(text, {})
        revision = self.data.get("revision")
        cap = self.data.get("search_cap")
        if cap and cap["revision"] != revision:
            # The chosen item is now in the cart. Its limits apply to edits too.
            self.data.pop("search_cap")
            cap = None
        if "max_total" in current or cap:
            prefs = nlu.preferences(rest)
            topic = prefs.get("cuisine") or prefs.get("dish_query")
            if not topic and prefs.get("snack"):
                topic = "snacks"
            if not topic and re.search(r"\b(?:meal|breakfast|surprise)\b", rest):
                topic = "meal"
            if "max_total" in current:
                prior = cap["prior"] if cap else previous.get("max_total")
                self.data["search_cap"] = ({"topic": topic, "revision": revision, "prior": prior}
                                           if topic else None)
            elif (cap and not refine and topic and topic != cap["topic"]
                  and self.phase in {Phase.ALTERNATIVES, Phase.DISHES}
                  and not re.search(r"\b(?:same|instead|also|that limit|that budget)\b", rest)):
                # A different search restores the pre-search limit even if there
                # was already a basket. Keep the user's diet and exclusions.
                previous = dict(previous)
                if cap["prior"] is None:
                    previous.pop("max_total", None)
                else:
                    previous["max_total"] = cap["prior"]
                self.data.pop("search_cap")
        if not previous:
            return rest, current
        return nlu.limits(text, previous)

    def public(self):
        """Only UI guidance crosses the wire, never a checkout capability."""
        hint = HINTS.get(self.phase, "")
        if self.phase == Phase.PORTIONS:
            hint = "Say a dish name" if self.data.get("portions") else "Say how many portions you want"
        if self.phase == Phase.SWITCH:
            hint = "Say “replace cart” or “keep cart”"
            if self.data.get("can_compare"):
                hint = "Say “replace cart”, “keep both carts” or “keep cart”"
        return {"state": self.phase, "hint": hint}

    def resolve(self, raw, voice):
        phase = self.phase
        text = nlu.conversation_text(raw, phase == Phase.SWITCH)
        original = nlu.normalize(raw)

        def decide(action, index=None, patch=None):
            return Decision(action, text, index, patch)

        def answer(event, index=None):
            action = ANSWERS.get(phase, {}).get(event)
            if action is None:
                action = Action.DECLINE if event == "no" else Action.CLARIFY
            return decide(action, index)

        if text in {"repeat", "repeat that", "say it again", "say that again", "come again",
                    "pardon me", "what did you say", "read that again", "repeat the question"}:
            return decide(Action.REPEAT)
        if phase in CHECKOUT:
            if text in {"what is the total", "what's the total", "how much", "read the total", "total"}:
                return decide(Action.REPEAT)
            if text in {"cancel it", "cancel order", "cancel my order", "cancel checkout", "don't place it"}:
                return decide(Action.DECLINE)
            if re.fullmatch(r"yes[, ]+continue(?: please)?", original):
                return answer("continue") if voice or self.data.get("voice_required") else decide(Action.CLARIFY)
        if text in {"no mind", "nevermind", "never mind", "leave it", "forget it", "no never mind", "keep cart"}:
            return decide(Action.KEEP)
        if text in nlu.NO:
            return answer("no")
        if phase in {Phase.CLEAR_CONFIRM, Phase.CITY, Phase.MOVE}:
            fresh = time.time() < self.data.get("until", 0)
            if fresh and phase == Phase.CLEAR_CONFIRM:
                # An explicit second voice command can resolve the cart/card
                # homophone. Never generalize this to card or payment requests.
                if original in {"yes", "yes please", "yes clear it", "empty it"} or (
                        voice and text in {"clear card", "clear the card", "clear my card"}):
                    return decide(Action.CLEAR)
            if phase == Phase.MOVE and text in {"clear and switch", "clear cart and switch",
                                                "clear the cart and switch", "clear both and switch"}:
                return decide(Action.MOVE, patch=self.data["patch"]) if fresh else decide(Action.EXPIRED)
            if fresh and phase == Phase.CITY and original in {"yes", "yes please", "correct"}:
                if self.data.get("patch", {}).get("city"):
                    return decide(Action.PROFILE, patch=self.data["patch"])
            if not fresh and original in nlu.YES:
                return decide(Action.EXPIRED)

        if text in {"another pick", "surprise me again", "another surprise", "surprise me with something else"} or (
                self.data.get("surprise") and text in {"another", "another one", "another suggestion",
                                                       "something different", "more options", "next", "more"}):
            if self.data.get("surprise"):
                return decide(Action.ANOTHER)
            text = "surprise me"
        if re.fullmatch(r"(?:clear|delete|empty) (?:(?:my|the|this) )?(?:food |shopping )?(?:cart|basket)"
                        r"|remove (?:everything|all items) from (?:my |the )?cart", text) or text in {"start over", "remove all"}:
            return decide(Action.CLEAR)
        if re.fullmatch(r"(?:clear|delete|empty|remove) (?:the |my )?(?:card|cut|caught|karth)", text):
            return decide(Action.ASK_CLEAR)
        if (re.search(r"\b(?:delete|empty|clear|remove)\b.*\b(?:card|cut|cart|basket)\b", text)
                and re.search(r"\b(?:and|then|credit|debit|payment)\b", text)):
            return decide(Action.INCOMPLETE)
        city = nlu.city_request(text, awaiting=phase == Phase.CITY)
        if city:
            patch, uncertain = city
            if phase == Phase.CITY and time.time() < self.data.get("until", 0):
                pending = self.data.get("patch", {})
                if "diet" in pending:
                    patch.setdefault("diet", pending["diet"])
            return decide(Action.ASK_CITY if uncertain else Action.PROFILE, patch=patch)
        # Consent is checked against the entire original phrase. No fuzzy dish
        # matching, partial transcript, or normalized prefix may authorize it.
        affirmative = nlu.voice_affirmation(raw) if voice else original in nlu.YES
        if (phase == Phase.DISHES and self.data.get("surprise") and len(self.data["options"]) == 1
                and original in {"yes", "yes please"}):
            return answer("number", 0)
        if affirmative and phase in CHECKOUT:
            return answer("yes")
        if text in {"preview", "checkout", "preview order", "review order", "review cart",
                    "show cart", "view cart", "place order", "order now", "show my cart"}:
            return decide(Action.REVIEW)
        if affirmative or text in nlu.YES or text == "confirm total":
            if phase in CHECKOUT:
                return decide(Action.CLARIFY)
            if phase in {Phase.ALTERNATIVES, Phase.CONFIRM_QUANTITY} and original not in {"yes", "yes please", "yeah", "sure", "yep", "haan"}:
                return decide(Action.CLARIFY)
            return answer("yes")
        if text in {"set budget", "change budget", "change my budget", "update budget", "update my budget",
                    "make budget", "set my budget", "update my budget limit"}:
            return decide(Action.ASK_BUDGET)
        if phase == Phase.BUDGET and re.fullmatch(r"(?:₹|rs\.? ?)?\d{1,6}(?: rupees)?|one thousand", text):
            return answer("number")
        if text in {"replace cart", "replace my cart", "switch restaurant", "replace it"}:
            return answer("replace")
        if text == "keep both carts":
            return answer("both")
        if text == "switch carts":
            return decide(Action.SWITCH)
        if text in {"compare carts", "both carts", "show both carts", "my carts"}:
            return decide(Action.COMPARE)
        if text in {"where is it", "where's it", "track it", "what's its status"}:
            return answer("status")
        if text == "cancel it":
            return answer("cancel_it")
        if re.fullmatch(r"cancel (?:my |the |last )?(?:order|tg [0-9a-f]{12})", text):
            return decide(Action.CANCEL_ORDER)
        if re.search(r"\b(track|status|where is|where’s)\b", text):
            return decide(Action.TRACK)
        if text in {"more options", "next page", "show more", "show more options", "next", "more", "what else"}:
            if phase not in LISTS and text in {"more options", "show more options", "what else"}:
                return decide(Action.ALTERNATIVES)
            return answer("more")
        if phase == Phase.RESTAURANTS and text in {"other restaurants", "more restaurants", "different restaurants"}:
            return answer("more")
        if text in {"cheaper options", "cheapest first", "fastest first"}:
            return decide(Action.NEXT)
        if phase in {Phase.QUANTITY, Phase.CONFIRM_QUANTITY, Phase.PORTIONS} and matching.edit_quantity(text, True)[0] is not None:
            return answer("number")
        if phase in LISTS:
            if text in {"cheaper", "something cheaper", "cheaper ones", "lowest first", "faster", "fastest"}:
                text = "fastest first" if text.startswith("fast") else "cheapest first"
                return decide(Action.NEXT)
            if re.fullmatch(r"(?:(?:show|me|only|just|the|ones|something|make|it) )*"
                            r"(?:(?:under|below|within|up to) (?:₹|rs ?)?[0-9]+(?: rupees)?|"
                            r"(?:mild|less spicy|spicy|vegetarian|veg|jain|nonveg)(?: ones| dishes| options)?)", text):
                return decide(Action.REFINE)
        if phase in LISTS or phase == Phase.COMPARE:
            choice = re.sub(r"^(?:i(?:'|’)ll (?:take|have)|i want|let(?:'|’)s go with|go with) ", "", text)
            index = matching.ordinal(choice)
            if choice in {"that one", "this one", "it", "that"} and phase in LISTS:
                visible = self.data.get("places") or self.data.get("options", [])
                if len(visible) != 1:
                    return decide(Action.CLARIFY)
                index = 0
            if index is not None:
                if phase == Phase.COMPARE:
                    return answer({0: "first", 1: "second"}.get(index, "unknown"))
                return answer("number", index)
        if re.match(r"^(?:change (?:it|that) to|make (?:it|that)) (?:nonveg|vegetarian|veg) ", text):
            text = re.sub(r"^(?:change (?:it|that) to|make (?:it|that)) ", "show ", text)
        patch = nlu.profile_command(text)
        if text == "edit preferences" or patch is not None:
            return decide(Action.PROFILE, patch=patch or {})
        text = re.sub(r"\b(?:break fast|brake fast|break first|break upon|breakfasts)\b", "breakfast", text)
        # This common mishearing is meaningful only as a request to browse snacks.
        if re.fullmatch(r"(?:(?:show|give|suggest) (?:me )?)?(?:some )?snakes? (?:ideas|options|suggestions)", text):
            text = "show snack ideas"
        if re.search(r"\b(add|show|view|review)\b", text):
            text = re.sub(r"\b(my |the )?card$", "cart", text)
        return decide(Action.REQUEST)
