"""Small, revision-bound follow-ups. None of these helpers writes to the cart."""
import re

from .catalog import RESTAURANTS
from .conversation import Phase


def prompt(text, *actions, kind="clarify"):
    return {"kind": kind, "text": text, "suggestions": list(actions)}


def budget_reply(flow, cart, dish, qty, replacing=False, uncertain=False):
    state = flow.data
    cap = min(cart["budget"], state["rules"].get("max_total", cart["budget"]))
    other = 0 if replacing else cart["total"] - dish["subtotal"]
    amount = other + qty * dish["price"]
    if amount <= cap:
        return None
    maximum = max(0, (cap - other) // dish["price"])
    flow.enter(Phase.QUANTITY, quantity=dish["id"], proposal=state.get("proposal") if replacing else None,
               quote={"total": amount, "qty": qty, "cap": cap, "replacing": replacing})
    heard = f"I heard {qty} portions. " if uncertain else ""
    fit = f"You can fit {maximum} at this price." if maximum else "This choice is over the limit."
    return prompt(f"{heard}{qty} × {dish['name']} would bring the total to ₹{amount:,}, "
                  f"₹{amount-cap:,} over your ₹{cap:,} limit. {fit} Your cart is unchanged.",
                  "Keep cart", "Cheaper options", "Change budget", kind="blocked")


def budget_followup(state, cart):
    quote = state.get("quote")
    if not quote:
        return prompt(f"Your budget is ₹{cart['budget']:,}. What amount should I use? "
                      "Say “set my budget to” followed by an amount.", "Edit preferences","Review cart")
    cap, amount = quote["cap"], quote["total"]
    action = f"Set my budget to ₹{amount}" if amount <= 100000 else "Edit preferences"
    return prompt(f"The last request needs ₹{amount:,}. I kept your ₹{cap:,} limit. "
                  f"To change it, say “{action.lower()}” or choose a smaller quantity.",
                  action, "Keep cart", "Cheaper options")


def retry(state, cart):
    options = state.get("options", [])
    places = state.get("places", [])
    if options:
        names = [f"{i+1}. {d['name']}" for i,d in enumerate(options)]
        return prompt("Which one did you mean? " + " · ".join(names) + ". Say its number or part of its name.",
                      *(f"Option {i+1}" for i in range(len(names))))
    if places:
        names = [f"{i+1}. {RESTAURANTS[rid].name}" for i,rid in enumerate(places[:3])]
        return prompt("Which restaurant should I open? " + " · ".join(names) + ". You can also say a number.",
                      *(f"Open {i+1}" for i in range(len(names))))
    if state.get("quote"):
        return budget_followup(state,cart)
    if state.get("quantity"):
        return prompt("How many portions should I use? Say a number, or keep your current cart.",
                      "Make it 2", "Make it 3", "Keep cart")
    if cart["items"]:
        dish = cart["items"][0]["name"] if len(cart["items"])==1 else "your items"
        return prompt(f"I still have {dish} in your cart for ₹{cart['total']:,}. "
                      "Would you like to review it, change the quantity or browse other dishes?",
                      "Review cart", "Change quantity", "Show options")
    return prompt(f"I can look for part of a dish name or a restaurant in {cart['city']}. "
                  "Would you like breakfast ideas, nearby restaurants or meals within your budget?",
                  "Breakfast ideas", "Show restaurants", "Show options")


def early_reply(text, state, cart):
    if re.fullmatch(r"(?:hey|hi|hello|hello there|good morning|good evening)(?: genie| twiggy| bro)?",text):
        extra = f" Your ₹{cart['total']:,} cart is still here." if cart["items"] else ""
        return prompt("Hi!"+extra+" I can find breakfast, open a menu or help with your cart.",
                      "Breakfast ideas", "Show restaurants", "Review cart" if extra else "Show options")
    if re.fullmatch(r"(?:delete|clear|empty|remove) (?:my |the )?card(?: please)?", text):
        if not cart["items"]:
            return prompt("Your food cart is already empty. No payment cards are stored here.", "Show options")
        return prompt(f"Did you mean clear your ₹{cart['total']:,} food cart? Say “clear cart” or “keep cart”.",
                      "Clear cart","Keep cart")
    if re.search(r"\b(?:exceed|go over|over the budget|raise (?:my |the )?budget|increase (?:my |the )?budget|change budget|change my budget)\b", text) and not re.search(r"\d",text):
        return budget_followup(state,cart)
    if re.search(r"\b(?:don['’]?t|do not|not that|not this|didn['’]?t|never add|never order)\b",text):
        return prompt("I haven’t changed the cart. Would you like to see alternatives or review the current cart?",
                      "Show options","Review cart")
    return None
