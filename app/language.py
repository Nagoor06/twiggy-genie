"""Natural-language slots. An optional model can suggest search fields only."""
import os
import re
from datetime import datetime, timedelta, timezone

from pydantic import Field

from .catalog import (ALIAS_GROUPS, ALIASES, ALLERGENS, CUISINES, DISHES, RESTAURANTS,
                      Model, RuleError, allergens)

NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
           "seven": 7, "eight": 8, "nine": 9, "ten": 10, "ek": 1, "do": 2, "teen": 3}
NAMES = sorted({d.name.split(" (")[0].lower() for d in DISHES.values()}, key=len, reverse=True)
SPECIALS = ["chicken biryani", "paneer", "chicken", "noodles", "dosa", "idli", "vada",
            "paratha", "prawn", "roll", "salad", "rice", "chaat", "brownie", "egg", "fish",
            "pizza", "burger", "sushi", "pasta", "kebab", "sandwich", "coffee", "ice cream"]
WORDS = "|".join(re.escape(x.replace("_", " ")) for x in
                 sorted(ALLERGENS | ALIASES.keys() | ALIAS_GROUPS.keys(), key=len, reverse=True))
RESTRICTION = r"(?:allergic to|allergy to|without|no|avoid|exclude|free of|bina)\s+"
YES = {"yes", "yes please", "yes place it", "place it", "confirm", "confirm order",
       "yes confirm", "yes place order", "yes go ahead", "haan", "ha", "haan ji", "kar do"}
NO = {"no", "nope", "stop", "never mind", "nahi", "not now", "cancel", "no thanks"}


def normalize(message):
    text = message.lower().strip()
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)
    text = re.sub(r"[-_]", " ", text)
    for key, word in {"biryanis": "biryani", "dosas": "dosa", "idlis": "idli",
                      "teekha": "spicy", "tikha": "spicy", "teekhi": "spicy",
                      "meetha": "dessert", "jaldi": "quick", "kam spicy": "less spicy",
                      "shakahari": "vegetarian", "anda": "egg", "non veg": "nonveg", "non vegetarian": "nonveg", "nonvegetarian": "nonveg"}.items():
        text = re.sub(rf"\b{key}\b", word, text)
    return " ".join(text.strip(" .,!?").split())



def voice_affirmation(raw):
    """Recognize complete affirmative instructions only; never fuzzy-match approval."""
    text = normalize(raw)
    text = re.sub(r"[,.;:!?]+", " ", text)
    text = " ".join(text.split())
    return bool(re.fullmatch(
        r"(?:(?:(?:okay |ok )?yes|yeah|yep)(?: please| confirm(?: (?:the |my )?(?:order|total))?| go ahead| (?:please )?place (?:it|(?:my |the |this )?order))?|"
        r"(?:please )?(?:confirm(?: (?:my |the |this )?(?:order|total))?|"
        r"place (?:it|(?:my |the |this )?order)|go ahead(?: and place (?:it|(?:my |the |this )?order))?|"
        r"proceed(?: with (?:the |my |this )?order)?)(?: please)?)", text))

def restrictions(text):
    found = []
    def take(m):
        found.extend(re.findall(rf"\b({WORDS})\b", m[0]))
        return " "
    remaining = re.sub(rf"\b{RESTRICTION}(?:{WORDS})\b(?:(?:\s*(?:,|and|or|&)\s*)(?:{WORDS})\b)*", take, text)
    remaining = re.sub(rf"\b(?:{WORDS})\s+(?:free|allergy|nahi)\b", take, remaining)
    if re.search(r"\b(allerg(?:ic|y|ies)|intoleran\w*|vegan|halal|kosher|celiac)\b", remaining):
        raise RuleError("I can’t verify that restriction from the menu labels. I haven’t changed your cart.")
    if re.search(r"\b(?:without|avoid|exclude|bina|no)\s+(?!spice|chilli|heat|more)|\b\w+ free\b", remaining):
        raise RuleError("I can’t verify that exclusion from the menu labels. I haven’t changed your cart.")
    if re.search(r"\b(?:no|without|avoid|allergic to)\s+(?:" + WORDS + r")\s+(?:and|or)\s+(?!(?:" + WORDS + r"|under|within|no|without|avoid|i|make|a|for)\b)", text):
        raise RuleError("I can’t verify every exclusion from the menu labels. I haven’t changed your cart.")
    return remaining, allergens(found)


def quantity(text):
    found = re.search(r"\b(?:make (?:it|that)|change (?:it )?to|for|quantity|order|get me|add|bring|send|mujhe|give me)\s+(\d+|"
                      + "|".join(NUMBERS) + r")\b(?!\s*(?:min|rupees|rs|people per))", text)
    if not found:
        found = re.search(r"^(\d+|"+ "|".join(NUMBERS) +r")\b(?!\s*(?:min|rupees|rs))", text)
    if not found:
        found = re.search(r"\b(\d+|"+ "|".join(NUMBERS) +r")\s+(?:portions?|plates?|servings?|people|persons?)\b", text)
    if not found:
        return 2 if re.search(r"\b(double|twice|couple)\b", text) else None
    q = found[1]
    value = int(q) if q.isdigit() else NUMBERS[q]
    if not 1 <= value <= 99:
        raise RuleError("Choose between 1 and 99 portions.")
    return value


def limits(text, previous):
    rest, excludes = restrictions(text)
    rules = dict(previous)
    rules["exclude_allergens"] = sorted(set(excludes + rules.get("exclude_allergens", [])))
    if "jain" in rest:
        rules["diet"] = "jain"
    elif re.search(r"\bveg(?:etarian)?\b", rest) and rules.get("diet") != "jain":
        rules["diet"] = "veg"
    price = re.search(r"(under|below|less than|within|upto|up to|budget(?: of)?|max(?:imum)?|at most|₹|rs\.?)\s*(?:₹|rs\.?)?\s*(\d+)\b(?!\s*(?:min|hour))", rest)
    if price:
        rules["max_total"] = max(0, int(price[2]) - int(price[1] in ("under", "below", "less than")))
    elif m := re.search(r"(\d+)\s*(?:rupees|rs|ke andar|se kam)", rest):
        rules["max_total"] = int(m[1]) - int("se kam" in m[0])
    if m := re.search(r"(\d+)\s*(min|hour|hr)", rest):
        rules["max_eta_minutes"] = int(m[1]) * (1 if m[2] == "min" else 60)
    elif re.search(r"\b(quick|fast|asap|soon)\b", rest):
        rules["max_eta_minutes"] = 30
    return rest, rules


def preferences(text):
    result = {}
    if re.search(r"\bsnacks?\b", text):
        result["snack"] = True
    if re.search(r"\bnonveg\b", text):
        result["nonveg_only"] = True
    if re.search(r"\b(mild|less spicy|light|not spicy|no spice|no heat|no chilli|low spice)\b", text):
        result["max_spice"] = 2
    elif re.search(r"\b(spicy|hot|fiery)\b", text):
        result["min_spice"] = 4
    if "no spice" in text:
        result["max_spice"] = 0
    if m := re.search(r"(?:rated|rating|stars?)\s*(?:above|over|of|at least)?\s*([0-5](?:\.\d)?)", text):
        result["min_rating"] = float(m[1])
    restaurant = next((r for r in RESTAURANTS.values()
                       if re.search(rf"\b(?:{re.escape(r.name.lower())}|{r.id.lower()})\b", text)), None)
    if restaurant:
        result["query"] = restaurant.id
        text = text.replace(restaurant.name.lower(), "").replace(restaurant.id.lower(), "")
    if match := re.search(r"\bfrom (?:the )?([a-z][a-z &'’]+? \d+)\b", text):
        result["query"] = match[1]
        text = text.replace(match[1], "")
    if m := re.search(r"\bd\d{4}\b", text):
        return {**result, "query": m[0].upper()}
    if re.search(r"\b(desserts?|sweet|sweets|mithai|sweet tooth)\b", text):
        result["cuisine"] = "Desserts"
    for cuisine in CUISINES:
        if cuisine.lower() in text and cuisine not in ("Biryani", "Healthy"):
            result["cuisine"] = cuisine
    for key in NAMES + SPECIALS + ["biryani"]:
        if re.search(rf"\b{key}\b", text):
            result["dish_query"] = key
            break
    if "healthy" in text and not result.get("query"):
        result["max_spice"] = 2
    return result


def category_now():
    hour = datetime.now(timezone(timedelta(hours=5, minutes=30))).hour
    if 5 <= hour < 11:
        return "breakfast", ["idli", "upma", "dosa", "paratha", "khichdi"]
    if 16 <= hour < 19:
        return "snack", ["chaat", "puri", "vada", "roll", "pav", "dabeli"]
    return ("lunch" if 11 <= hour < 16 else "dinner"), ["rice", "biryani", "paneer", "thali", "dal", "dosa", "chicken"]


class SearchHints(Model):
    query: str = Field("", max_length=60)
    cuisine: str | None = None
    min_spice: int = Field(0, ge=0, le=5)
    max_spice: int = Field(5, ge=0, le=5)
    clarification: bool = False


async def interpret(message):
    """Opt-in OpenAI-compatible function calling. No tools with side effects are exposed."""
    key, model = os.getenv("GENIE_API_KEY"), os.getenv("GENIE_MODEL")
    if not key or not model:
        return {}
    import httpx

    fn = {"name": "suggest_search", "description": "Extract catalogue search hints only",
          "parameters": SearchHints.model_json_schema()}
    prompt = ("Map the request to a dish query or cuisine. If unclear or a restriction cannot be "
              "represented, set clarification. No action or permission to order. Cuisines: " +
              ", ".join(CUISINES) + ". Dishes: " + ", ".join(NAMES))
    payload = {"model": model, "messages": [{"role": "system", "content": prompt},
                                             {"role": "user", "content": message}],
               "tools": [{"type": "function", "function": fn}],
               "tool_choice": {"type": "function", "function": {"name": fn["name"]}}}
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            url = os.getenv("GENIE_BASE_URL", "https://api.openai.com/v1").rstrip("/")
            reply = await client.post(url + "/chat/completions", json=payload,
                                      headers={"Authorization": "Bearer " + key})
            reply.raise_for_status()
            call = reply.json()["choices"][0]["message"]["tool_calls"][0]["function"]
            hint = SearchHints.model_validate_json(call["arguments"])
            if hint.clarification or not (hint.query or hint.cuisine) or call["name"] != fn["name"]:
                return {}
            return hint.model_dump(exclude_defaults=True)
    except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError):
        return {}


def city_request(text, awaiting=False):
    """Return (patch, needs_clarification) for a complete location request.

    A noisy city can only be proposed. The next turn must resolve it before
    any part of a combined city/diet change is applied.
    """
    from .catalog import CENTRES

    text = text.removeprefix("no, ").removeprefix("actually ").strip()
    parts = re.split(r"\s+and\s+", text)
    if len(parts) > 2:
        return None
    diet = {}
    if len(parts) == 2:
        for i, part in enumerate(parts):
            parsed = profile_command(part)
            if parsed and "diet" in parsed:
                diet = parsed
                text = parts[1-i]
                break
        if not diet:
            return None
    match = re.fullmatch(r"(?:(?:can|could) you )?(?:change|set|update|switch|make|save) "
                         r"(?:(?:my|the) )?(?:(?:delivery )?(?:city|location)(?: to)?|to)(?: (.+))?", text)
    name = (match[1] or "") if match else text
    names = {city.lower(): city for city in CENTRES}
    names.update({"bangalore": "Bengaluru", "new delhi": "Delhi"})
    if name in names and (match or awaiting or diet):
        return ({"city": names[name], **diet}, False)
    # Keep unrelated "switch to ..." and "change to ..." requests out of this flow.
    if not match or not re.search(r"\b(city|location)\b", text):
        return None
    found = {city for key, city in names.items() if re.search(rf"\b{key}\b", name)}
    if len(found) == 1:
        return ({"city": found.pop(), **diet}, True)
    return (diet, True)


def profile_command(text):
    """Only explicit, complete profile instructions may edit saved preferences."""
    text = re.sub(r"^(?:please |can you |could you )+", "", text).removesuffix(" please").strip()
    text = re.sub(r"\bnon\s*vegetarian\b", "nonveg", text)
    start = r"(?:update|set|change|switch|make|save)(?: my| the)? "
    diet = r"(?:diet(?:ary)?(?: preferences?)?|food preferences?|preferences?|profile)"
    m = re.fullmatch(start + r"(?:" + diet + r" )?(?:to |as |me |it )?(nonveg|veg|vegetarian|jain|eggetarian)", text)
    if m:
        return {"diet": {"vegetarian": "veg"}.get(m[1], m[1])}
    text = re.sub(r"\b(?:one |a )thousand\b", "1000", text)
    m = re.fullmatch(start + r"budget (?:to |at |as )?(?:₹|rs\.? ?|rupees )?(\d+)(?: rupees| rs)?", text)
    if m and 1 <= int(m[1]) <= 100000:
        return {"budget": int(m[1])}
    m = re.fullmatch(start + r"(?:delivery )?(?:location|city) (?:to )?(?:a )?([a-z ]+)", text)
    if m:
        from .catalog import CENTRES
        city = {"bangalore": "Bengaluru", "new delhi": "Delhi"}.get(m[1], m[1].title())
        if city in CENTRES:
            return {"city": city}
    if re.match(start + r"(?:" + diet + r"|budget|city|location|address|allergies|allergens)\b", text):
        return {}
    if re.fullmatch(r"(?:(?:show|view|check|what are|what is) )?(?:my )?(?:" + diet + r"|budget|city|allergies|allergens)", text):
        return {}
    return None


def conversation_text(raw, switching=False):
    """Scope recognizer corrections to complete requests. Never infer consent."""
    text = normalize(raw)
    text = re.sub(r"^(?:hey genie|genie|please|okay|yeah|ok)[ ,]+", "", text).removesuffix(" please")
    text = re.sub(r"^(?:i (?:want|wanted|would like)(?: it| that)?|haunted) from ", "from ", text)
    text = re.sub(r"^(?:and|send) (?:my )?city to (?:a )?", "change city to ", text)
    text = re.sub(r"\bbudget (?:value|amount|limit)\b", "budget", text)
    text = re.sub(r"^(?:show(?: me)? |list |find |open )?(?:the |a |some )?(?:available |nearby )?restaurant$", "show restaurants", text)
    if re.fullmatch(r"(?:show (?:me )?)?(?:aur|more|next|other|more other)(?: (?:options?|choices?|dikhao|restaurants?))?(?: dikhao)?",text):
        return "more options" if "restaurant" not in text else "other restaurants"
    if text in {"value", "best value", "lowest price", "budget options", "cheap options"}:
        return "cheapest first"
    if re.fullmatch(r"(?:review|show|view|check)(?: my| the)? (?:caught|court|cart|card|karth|order)",text):
        return "review order"
    if re.fullmatch(r"(?:(?:at|the order|please|can you|now|go ahead and) )*place (?:my |the |this )?order",text) or text in {
            "continue ordering", "proceed to checkout", "continue checkout", "checkout now"}:
        return "preview order"
    if switching and re.fullmatch(r"(?:replace|keep)(?: my| the)? (?:cart|card|caught|court)",text):
        return text.split()[0] + " cart"
    if text in {"keep both", "save both", "keep both cards", "compare both", "keep both carts", "start second cart", "save both carts"}:
        return "keep both carts"
    if text in {"switch cards", "switch carts", "use saved cart", "use other cart", "use the other cart", "switch to other cart"}:
        return "switch carts"
    return text
