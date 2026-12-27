"""Guest-only adapter for GitHub Pages. All simulated state lives in worker memory."""
import json
from urllib.parse import parse_qsl, urlsplit

from pydantic import ValidationError

from app import commerce as shop, store
from app.agent import Genie, run_turn
from app.catalog import ALLERGENS, CENTRES, Profile, RuleError

store.init()
uid = store.identify(store.register(Profile(budget=500)))


async def invoke(name, args):
    # The hosted server uses MCP. This single-user demo calls the identical
    # validated commerce functions directly, without a server or credentials.
    tools = {
        "search_restaurants": lambda: shop.search(uid, shop.Filters(**args)),
        "get_menu": lambda: shop.menu(uid, args["restaurant_id"]),
        "add_to_cart": lambda: shop.edit(uid, shop.Edit(**args)),
        "view_cart": lambda: shop.view(uid),
        "preview_order": lambda: shop.preview(uid, **args),
        "place_order": lambda: shop.place(uid, shop.Checkout(**args)),
        "track_order": lambda: shop.track(uid, **args),
        "cancel_order": lambda: shop.track(uid, cancel=True, **args),
    }
    return tools[name]().model_dump()


def account():
    return {"profile": shop.customer(uid), "email": None, "cities": list(CENTRES),
            "known_allergens": sorted(ALLERGENS)}


async def dispatch(url, method, body):
    route = urlsplit(url)
    path = route.path.removeprefix("/api/")
    if path == "session":
        return {"active": True, "account": account(), "cart": shop.view(uid)}
    if path == "profile":
        if method == "PUT":
            store.update(uid, Profile(**body))
        return account()
    if path == "cart":
        return shop.edit(uid, shop.Edit(**body)) if method == "POST" else shop.view(uid)
    if path == "restaurants":
        return shop.search(uid, shop.Filters(**dict(parse_qsl(route.query))))
    if path.startswith("restaurants/") and path.endswith("/menu"):
        return shop.menu(uid, path.split("/")[1])
    if path == "orders":
        return shop.history(uid)
    if path.startswith("orders/"):
        return shop.track(uid, path.split("/")[1])
    if path == "chat/reset":
        store.chat_state(uid, {})
        return {"ok": True}
    if path != "chat":
        raise RuleError("This feature needs the full server.")

    events = []

    async def emit(kind, data):
        if kind == "result":
            events.append(["step", {"label": "Demo check", "summary": data["summary"]}])

    result = await run_turn(Genie(uid, invoke, emit), body["message"], voice=body.get("voice", False))
    if "cart" not in result:
        result["basket"] = shop.view(uid)
    if result["kind"] == "profile":
        result["preferences"] = shop.customer(uid)
    events.append(["done", result])
    return events


async def handle(raw):
    try:
        result = await dispatch(**json.loads(raw))
        return json.dumps({"data": result}, default=lambda model: model.model_dump(mode="json"))
    except RuleError as exc:
        return json.dumps({"error": str(exc)})
    except ValidationError:
        return json.dumps({"error": "Please check your choices and try again."})
