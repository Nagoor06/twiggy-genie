"""Twiggy HTTP app. Start with uvicorn app.main:app."""
import asyncio
import json
import logging
import os
import re
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit
from weakref import WeakValueDictionary

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field, field_validator
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import commerce as shop
from . import store
from .agent import respond
from .catalog import ALLERGENS, CENTRES, Model, Profile, RuleError
from .protocol import HOSTS, mcp_app, server

STATIC = Path(__file__).parent / "static"
# Enable exactly the project's browser origin on the official backend. Forks
# need to explicitly configure their own frontend. No wildcard credentials.
PAGES_ORIGIN = os.getenv("TWIGGY_PAGES_ORIGIN", "").rstrip("/")
if os.getenv("RENDER_EXTERNAL_HOSTNAME") == "twiggy-genie-nagoor06.onrender.com":
    PAGES_ORIGIN = "https://nagoor06.github.io"
PAGES_COOKIE = "__Host-twiggy-pages"


def from_pages(request):
    return bool(PAGES_ORIGIN and request.url.path.startswith("/api/") and
                request.headers.get("origin") == PAGES_ORIGIN)



locks = WeakValueDictionary()
logger = logging.getLogger("twiggy")
for name in ("httpx", "mcp.server.lowlevel.server", "mcp.server.streamable_http", "mcp.client.streamable_http"):
    logging.getLogger(name).setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app):
    store.init()
    try:
        async with server.session_manager.run():
            yield
    finally:
        store.close()


app = FastAPI(title="Twiggy Commerce", version="1.0.0", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=list({h.split(":")[0] for h in HOSTS}))


@app.middleware("http")
async def protect(request, call_next):
    origin = request.headers.get("origin")
    if request.url.path != "/mcp" and request.method not in ("GET", "HEAD", "OPTIONS") and not from_pages(request):
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "Invalid origin"}, 403)
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "Cross-site request rejected"}, 403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path == "/":
        response.headers["Cache-Control"] = "no-cache"
        response.headers["Content-Security-Policy"] = ("default-src 'self'; object-src 'none'; "
                                                      "base-uri 'none'; frame-ancestors 'none'")
    if request.url.path.startswith(("/api/", "/mcp")):
        response.headers["Cache-Control"] = "no-store"
    return response


if PAGES_ORIGIN:
    app.add_middleware(CORSMiddleware, allow_origins=[PAGES_ORIGIN], allow_credentials=True,
                       allow_methods=["GET", "POST", "PUT"], allow_headers=["Content-Type"], max_age=600)


@app.exception_handler(RuleError)
async def business_error(request, exc):
    return JSONResponse({"detail": str(exc)}, 409)


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Never echo password fields or raw credentials in validation errors.
    err = exc.errors()[0]
    return JSONResponse({"detail": f"{err['loc'][-1]}: {err['msg']}"}, 422)


def credential(request):
    header = request.headers.get("authorization")
    if header:
        scheme, _, token = header.partition(" ")
        return token if scheme.lower() == "bearer" else ""
    return request.cookies.get(PAGES_COOKIE if from_pages(request) else "twiggy", "")


def identity(request: Request) -> str:
    uid = store.identify(credential(request))
    if not uid:
        raise HTTPException(401, "Please sign in again.")
    return uid


Identity = Annotated[str, Depends(identity)]


class Credentials(Model):
    email: str = Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=10, max_length=128)

    @field_validator("email")
    @classmethod
    def normalized(cls, value):
        return value.casefold()


class Signup(Credentials):
    profile: Profile = Field(default_factory=Profile)


def session(request, response, token):
    pages = from_pages(request)
    response.set_cookie(PAGES_COOKIE if pages else "twiggy", token, httponly=True,
                        secure=pages or os.getenv("TWIGGY_SECURE") == "1",
                        samesite="none" if pages else "strict", max_age=86400 if token else 0, path="/")
    if pages:
        # Python 3.12's cookie serializer predates the Partitioned attribute.
        response.headers["set-cookie"] += "; Partitioned"
    return {"ok": True}


@app.post("/api/eval/token")
def evaluation_token(profile: Profile):
    return {"token": store.register(profile)}


class Guest(Model):
    # An open tab can restore its preferences after a demo restart, never its cart or identity.
    profile: Profile | None = None


@app.post("/api/auth/guest")
def guest(request: Request, response: Response, settings: Guest | None = None):
    p = settings.profile if settings else None
    return session(request, response, store.register(p or Profile(budget=500)))


@app.post("/api/auth/signup")
def signup(data: Signup, request: Request, response: Response):
    return session(request, response, store.register(data.profile, data.email, data.password))


@app.post("/api/auth/login")
def login(data: Credentials, request: Request, response: Response):
    return session(request, response, store.login(data.email, data.password))


@app.post("/api/auth/logout")
def logout(request: Request, response: Response, uid: Identity):
    store.revoke(credential(request))
    return session(request, response, "")


@app.get("/api/profile")
def get_profile(uid: Identity):
    with store.transaction() as c:
        email = c.execute("SELECT email FROM users WHERE id=?", (uid,)).fetchone()["email"]
        return {"profile": store.profile(c, uid), "email": email,
                "cities": list(CENTRES), "known_allergens": sorted(ALLERGENS)}


@app.get("/api/session", include_in_schema=False)
def web_session(request: Request):
    """An anonymous visitor gets no profile, order or cart data."""
    uid = store.identify(credential(request))
    if not uid:
        return {"active": False}
    return {"active": True, "account": get_profile(uid), "cart": shop.view(uid),
            "temporary": bool(os.getenv("RENDER") and not store.DATABASE_URL)}


@app.put("/api/profile")
def update_profile(data: Profile, uid: Identity):
    store.update(uid, data)
    return get_profile(uid)


@app.get("/api/restaurants")
def restaurants(uid: Identity, filters: Annotated[shop.Filters, Query()]) -> shop.Results:
    return shop.search(uid, filters)


@app.get("/api/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: str, uid: Identity) -> shop.Menu:
    return shop.menu(uid, restaurant_id)


@app.get("/api/cart")
def view(uid: Identity) -> shop.Baskets:
    return shop.view(uid)


@app.post("/api/cart")
def edit(data: shop.Edit, uid: Identity) -> shop.Baskets:
    return shop.edit(uid, data)


@app.post("/api/orders/preview")
def preview(uid: Identity) -> shop.Preview:
    return shop.preview(uid)


@app.post("/api/orders")
def place(data: shop.Checkout, uid: Identity) -> shop.Receipt:
    return shop.place(uid, data)


@app.get("/api/orders")
def history(uid: Identity) -> list[shop.Order]:
    return shop.history(uid)


@app.get("/api/orders/{order_id}")
def track(order_id: str, uid: Identity) -> shop.Order:
    return shop.track(uid, order_id)


@app.post("/api/orders/{order_id}/cancel")
def cancel(order_id: str, uid: Identity) -> shop.Order:
    return shop.track(uid, order_id, cancel=True)


def sse(kind, data):
    return f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def stream(events):
    return StreamingResponse(events, media_type="text/event-stream",
                             headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"})


@app.get("/api/orders/{order_id}/events")
def events(order_id: str, uid: Identity):
    shop.track(uid, order_id)

    async def generate():
        last = None
        while True:
            order = shop.track(uid, order_id)
            if order.status != last:
                yield sse("status", order.model_dump())
                last = order.status
            if last in ("DELIVERED", "CANCELLED"):
                return
            await asyncio.sleep(min(1, shop.STEP / 2))

    return stream(generate())


@app.post("/api/chat/reset")
async def reset(uid: Identity):
    async with locks.setdefault(uid, asyncio.Lock()):
        store.chat_state(uid, {})
    return {"ok": True}


class Chat(Model):
    message: str = Field(min_length=1, max_length=1000)
    voice: bool = Field(default=False, strict=True)


# UI events deliberately contain no tool identifiers, arguments or raw results.
# Only the isolated evaluation subprocess requests names for scoring.
STEPS = {
    "view_cart": "Checking your cart",
    "search_restaurants": "Finding nearby matches",
    "get_menu": "Checking the menu",
    "add_to_cart": "Updating your cart",
    "preview_order": "Reviewing your total",
    "place_order": "Confirming your order",
    "track_order": "Checking delivery status",
    "cancel_order": "Checking cancellation",
}


@app.post("/api/chat")
async def chat(body: Chat, request: Request, uid: Identity):
    token = credential(request)
    queue = asyncio.Queue()
    lock = locks.setdefault(uid, asyncio.Lock())

    async def emit(name, obj):
        if name in {"tool", "result"}:
            if name == "tool" and os.getenv("TWIGGY_LOCAL_EVAL") == "1" and not os.getenv("RENDER"):
                await queue.put(sse("tool", {"name": obj["name"]}))
            stage = STEPS.get(obj["name"], "Checking your request")
            if name == "tool":
                await queue.put(sse("progress", {"label": stage}))
            else:
                await queue.put(sse("step", {"label": stage, "summary": obj["summary"]}))
            return
        await queue.put(sse(name, obj))

    async def producer():
        try:
            async with lock:
                result = await respond(uid, token, body.message, emit, voice=body.voice)
                chunks = [result["text"]] if body.voice else re.findall(r"\S+\s*", result["text"])
                for chunk in chunks:
                    await emit("delta", {"text": chunk})
                    if not body.voice and os.getenv("TWIGGY_FAST_STREAM") != "1":
                        await asyncio.sleep(0.009)
                # Send the current state with the final event, avoiding extra mobile round trips.
                if "cart" not in result:
                    result["basket"] = shop.view(uid).model_dump()
                if result["kind"] == "profile":
                    result["preferences"] = shop.customer(uid).model_dump()
                await emit("done", result)
        except Exception:
            logger.exception("Genie turn failed")
            await emit("error", {"detail": "Connection interrupted. Check your cart and orders before retrying."})
        finally:
            await queue.put(None)

    async def generate():
        task = asyncio.create_task(producer())
        try:
            while (block := await queue.get()) is not None:
                yield block
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    return stream(generate())


@app.head("/health", include_in_schema=False)
@app.get("/health")
def health():
    try:
        with store.transaction() as c:
            c.execute("SELECT 1 FROM users LIMIT 1").fetchone()
    except store.DB_ERRORS:
        return JSONResponse({"status": "unavailable"}, 503)
    return {"status": "ok"}


@app.api_route("/favicon.ico", methods=["HEAD", "GET"], include_in_schema=False)
def favicon():
    return FileResponse(STATIC / "genie.svg", media_type="image/svg+xml")


@app.head("/", include_in_schema=False)
def root_probe():
    return Response(media_type="text/html")


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.mount("/", mcp_app)
