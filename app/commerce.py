"""One policy and transaction boundary for REST and MCP."""
import hmac
import os
import secrets
import time
from typing import Literal

from pydantic import Field, model_validator

from . import store
from .catalog import (BREAKFAST, DISHES, MENUS, RESTAURANTS, SNACKS, Diet, Dish, Model, Restaurant,
                      RuleError, allergens, conflict, travel)

STATES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
STEP = max(0.1, float(os.getenv("TWIGGY_STEP_SECONDS", "15")))
TTL = max(1, int(os.getenv("TWIGGY_PREVIEW_SECONDS", "300")))
HIGH_VALUE = 2000


class Filters(Model):
    query: str = Field("", max_length=120)
    dish_query: str = Field("", max_length=120)
    cuisine: str | None = None
    city: str | None = None
    breakfast: bool = False
    snack: bool = False
    sort_by: Literal["rating", "price", "eta"] = "rating"
    veg_only: bool = False
    nonveg_only: bool = False
    diet: Diet | None = None
    exclude_allergens: list[str] = Field(default_factory=list)
    min_rating: float = Field(0, ge=0, le=5)
    min_price: int = Field(0, ge=0)
    max_price: int | None = Field(None, ge=0)
    max_eta_minutes: int | None = Field(None, ge=0)
    min_spice: int = Field(0, ge=0, le=5)
    max_spice: int = Field(5, ge=0, le=5)
    limit: int = Field(20, ge=1, le=50)


class Option(Dish):
    eta_minutes: int


class Match(Restaurant):
    travel_minutes: int
    eta_minutes: int
    min_price: int
    matches: list[Option]


class Results(Model):
    restaurants: list[Match]


class Menu(Model):
    restaurant: Restaurant
    dishes: list[Option]


class Line(Option):
    quantity: int
    subtotal: int


class Cart(Model):
    items: list[Line]
    restaurant: Restaurant | None
    total: int
    budget: int
    eta_minutes: int
    address: str
    city: str
    revision: int
    currency: Literal["INR"] = "INR"


class Baskets(Cart):
    """Only the active basket is included in a checkout or order."""
    saved: Cart | None = None


class Edit(Model):
    dish_id: str
    quantity: int = Field(1, ge=0, le=99, strict=True)
    mode: Literal["add", "set", "swap", "clear", "replace_cart", "compare", "activate_saved", "set_saved"] = "add"
    replace_dish_id: str | None = None
    expected_revision: int | None = None
    max_total: int | None = Field(None, ge=0)
    max_eta_minutes: int | None = Field(None, ge=0)
    exclude_allergens: list[str] = Field(default_factory=list)
    diet: Diet | None = None

    @model_validator(mode="after")
    def valid(self):
        if self.mode in {"replace_cart","compare","activate_saved","set_saved"} and self.expected_revision is None:
            raise RuleError("Review the latest cart before changing baskets.")
        if not self.quantity and self.mode not in ("set", "clear", "set_saved"):
            raise RuleError("Quantity must be positive. Use set with zero to remove.")
        if self.mode == "swap" and not self.replace_dish_id:
            raise RuleError("A swap needs replace_dish_id.")
        return self


class Preview(Cart):
    confirmation_id: str
    expires_at: float
    requires_second_confirmation: bool


class Checkout(Model):
    confirmation_id: str = Field(min_length=1, max_length=128)
    confirm_high_value: bool = Field(False, strict=True)


class Order(Cart):
    order_id: str
    status: Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]
    created_at: float


class Receipt(Model):
    status: Literal["PLACED", "RECONFIRM_REQUIRED"]
    order_id: str | None = None
    order: Order | None = None
    confirmation_id: str | None = None
    message: str
    total: int


def customer(uid):
    with store.transaction() as c:
        return store.profile(c, uid)


def get_restaurant(rid, p):
    r = RESTAURANTS.get(rid.upper())
    if not r or r.city != p.city:
        raise RuleError(f"Restaurant unavailable in {p.city}.")
    return r


def menu(uid, rid) -> Menu:
    p = customer(uid)
    r = get_restaurant(rid, p)
    minutes = travel(p, r)
    return Menu(restaurant=r, dishes=[
        Option(**d.model_dump(), eta_minutes=d.prep_minutes + minutes)
        for d in MENUS[r.id] if not conflict(d, p)
    ])


def search(uid, f: Filters) -> Results:
    p = customer(uid)
    if f.city and f.city.lower() != p.city.lower():
        raise RuleError("Search is limited to your delivery city.")
    exclude = allergens(f.exclude_allergens)
    terms = f.query.lower().split()
    results = []
    for r in RESTAURANTS.values():
        if r.city != p.city or not r.is_open or r.rating < f.min_rating:
            continue
        if f.cuisine and f.cuisine.lower() not in r.cuisine.lower():
            continue
        minutes = travel(p, r)
        matches = []
        for d in MENUS[r.id]:
            if not f.min_price <= d.price <= (f.max_price if f.max_price is not None else p.budget):
                continue
            if d.price > p.budget or not f.min_spice <= d.spice_level <= f.max_spice:
                continue
            if f.breakfast and BREAKFAST.isdisjoint(d.name.lower().split()):
                continue
            if f.snack and SNACKS.isdisjoint(d.name.lower().split()):
                continue
            if f.nonveg_only and d.veg_type != "nonveg":
                continue
            if f.veg_only and d.veg_type != "veg" or conflict(d, p, f.diet, exclude):
                continue
            eta = minutes + d.prep_minutes
            if f.max_eta_minutes is not None and eta > f.max_eta_minutes:
                continue
            if f.dish_query and not all(t in d.name.lower().split() for t in f.dish_query.lower().split()):
                continue
            if terms and not any(all(t in s.lower() for t in terms)
                                 for s in [r.name, d.name, r.cuisine, r.id, d.id]):
                continue
            matches.append(Option(**d.model_dump(), eta_minutes=eta))
        if matches:
            # Sort before the five-match tool limit, or a cheap/quick dish can be hidden.
            if f.sort_by == "price":
                matches.sort(key=lambda d: (d.price, d.eta_minutes, -d.rating, d.id))
            elif f.sort_by == "eta":
                matches.sort(key=lambda d: (d.eta_minutes, d.price, -d.rating, d.id))
            else:
                matches.sort(key=lambda d: (-d.rating, d.price, d.eta_minutes, d.id))
            results.append(Match(**r.model_dump(), travel_minutes=minutes,
                                 eta_minutes=min(d.eta_minutes for d in matches),
                                 min_price=min(d.price for d in matches), matches=matches[:5]))
    if f.sort_by == "price":
        results.sort(key=lambda r: (r.min_price, r.eta_minutes, -r.rating, r.id))
    elif f.sort_by == "eta":
        results.sort(key=lambda r: (r.eta_minutes, r.min_price, -r.rating, r.id))
    else:
        results.sort(key=lambda r: (-r.rating, r.eta_minutes, r.min_price, r.id))
    return Results(restaurants=results[:f.limit])


def snapshot(c, uid, guard: Edit | None = None, *, saved=False) -> Cart:
    p = store.profile(c, uid)
    revision = c.execute("SELECT revision FROM users WHERE id=?", (uid,)).fetchone()["revision"]
    lines, restaurant = [], None
    sql = ("SELECT * FROM saved_cart WHERE uid=? ORDER BY rowid" if saved else
           "SELECT * FROM cart WHERE uid=? ORDER BY rowid")
    for row in c.execute(sql, (uid,)):
        d = DISHES[row["dish"]]
        r = get_restaurant(d.restaurant_id, p)
        if not r.is_open:
            raise RuleError(f"{r.name} is closed.")
        if restaurant and restaurant.id != r.id:
            raise RuleError("One restaurant per cart. Clear it first or swap the existing dish.")
        restaurant = r
        blocked = conflict(d, p, guard.diet if guard else None,
                           allergens(guard.exclude_allergens) if guard else ())
        if blocked:
            raise RuleError(blocked)
        lines.append(Line(**d.model_dump(), quantity=row["quantity"], subtotal=row["quantity"] * d.price,
                          eta_minutes=travel(p, r) + d.prep_minutes))
    total = sum(i.subtotal for i in lines)
    cap = min(p.budget, guard.max_total) if guard and guard.max_total is not None else p.budget
    if total > cap:
        raise RuleError(f"₹{total} exceeds your ₹{cap} limit. Your cart is unchanged.")
    eta = max((i.eta_minutes for i in lines), default=0)
    if guard and guard.max_eta_minutes is not None and eta > guard.max_eta_minutes:
        raise RuleError("This would miss your delivery time. Your cart is unchanged.")
    return Cart(items=lines, restaurant=restaurant, total=total, budget=p.budget, revision=revision,
                eta_minutes=eta, address=p.address, city=p.city)


def baskets(c, uid, guard=None) -> Baskets:
    editing_saved = guard and guard.mode == "set_saved"
    current = snapshot(c, uid, None if editing_saved else guard)
    saved = snapshot(c, uid, guard if editing_saved else None, saved=True)
    if saved.restaurant and saved.restaurant == current.restaurant:
        raise RuleError("That restaurant already has a cart. Switch carts to edit it.")
    return Baskets(**current.model_dump(), saved=saved if saved.items else None)


def view(uid) -> Baskets:
    with store.transaction() as c:
        return baskets(c, uid)


def exchange(c, uid):
    # Both halves run under the caller's writer lock. Validate before committing.
    active = c.execute("SELECT uid,dish,quantity FROM cart WHERE uid=? ORDER BY rowid", (uid,)).fetchall()
    c.execute("DELETE FROM cart WHERE uid=?", (uid,))
    c.execute("INSERT INTO cart(uid,dish,quantity) SELECT uid,dish,quantity FROM saved_cart WHERE uid=? ORDER BY rowid", (uid,))
    c.execute("DELETE FROM saved_cart WHERE uid=?", (uid,))
    c.executemany("INSERT INTO saved_cart(uid,dish,quantity) VALUES(?,?,?)",
                  [(r["uid"], r["dish"], r["quantity"]) for r in active])


def edit(uid, op: Edit) -> Baskets:
    with store.transaction(True, uid) as c:
        if op.expected_revision is not None:
            rev = c.execute("SELECT revision FROM users WHERE id=?", (uid,)).fetchone()["revision"]
            if rev != op.expected_revision:
                raise RuleError("Your cart changed. Please review it first.")
        did = op.dish_id.upper()
        if op.mode == "activate_saved":
            if not snapshot(c, uid, saved=True).items:
                raise RuleError("There is no second cart to switch to.")
            exchange(c, uid)
        elif op.mode == "set_saved":
            result = (c.execute("UPDATE saved_cart SET quantity=? WHERE uid=? AND dish=?", (op.quantity, uid, did))
                      if op.quantity else c.execute("DELETE FROM saved_cart WHERE uid=? AND dish=?", (uid, did)))
            if not result.rowcount:
                raise RuleError("That item is no longer in the second cart.")
        elif op.mode == "clear":
            c.execute("DELETE FROM cart WHERE uid=?", (uid,))
        else:
            if did not in DISHES:
                raise RuleError("Unknown dish.")
            if op.mode == "compare":
                active, other = snapshot(c, uid), snapshot(c, uid, saved=True)
                rid = DISHES[did].restaurant_id
                if not active.items or active.restaurant.id == rid:
                    raise RuleError("Choose a different restaurant for the second cart.")
                if other.items and other.restaurant.id != rid:
                    raise RuleError("Two carts are open. Clear one before starting a third.")
                exchange(c, uid)
            if op.mode == "replace_cart":
                c.execute("DELETE FROM cart WHERE uid=?", (uid,))
            if op.mode == "swap":
                removed = c.execute("DELETE FROM cart WHERE uid=? AND dish=?",
                                    (uid, op.replace_dish_id.upper()))
                if not removed.rowcount:
                    raise RuleError("The original dish is no longer in the cart.")
            if not op.quantity:
                c.execute("DELETE FROM cart WHERE uid=? AND dish=?", (uid, did))
            else:
                old = c.execute("SELECT quantity FROM cart WHERE uid=? AND dish=?", (uid, did)).fetchone()
                qty = op.quantity + (old["quantity"] if old and op.mode != "set" else 0)
                if qty > 99:
                    raise RuleError("Maximum 99 portions per dish.")
                c.execute("""INSERT INTO cart(uid,dish,quantity) VALUES(?,?,?) ON CONFLICT(uid,dish)
                             DO UPDATE SET quantity=excluded.quantity""", (uid, did, qty))
        store.invalidate(c, uid)
        # Exceptions roll back every change, including the removal half of a swap.
        return baskets(c, uid, op)


def preview(uid, expected_revision=None) -> Preview:
    with store.transaction(True, uid) as c:
        cart = snapshot(c, uid)
        if not cart.items:
            raise RuleError("Your cart is empty.")
        if expected_revision is not None and expected_revision != cart.revision:
            raise RuleError("Cart changed. Request a fresh preview.")
        token, expires = secrets.token_urlsafe(32), time.time() + TTL
        c.execute("""INSERT INTO previews VALUES(?,?,?,?,?,?)
                     ON CONFLICT(uid) DO UPDATE SET digest=excluded.digest,revision=excluded.revision,
                     expires=excluded.expires,stage=excluded.stage,total=excluded.total""",
                  (uid, store.digest(token), cart.revision, expires, 1, cart.total))
        return Preview(**cart.model_dump(), confirmation_id=token, expires_at=expires,
                       requires_second_confirmation=cart.total > HIGH_VALUE)


def place(uid, req: Checkout) -> Receipt:
    with store.transaction(True, uid) as c:
        row = c.execute("SELECT * FROM previews WHERE uid=?", (uid,)).fetchone()
        cart = snapshot(c, uid)
        if (not row or not hmac.compare_digest(row["digest"], store.digest(req.confirmation_id))
                or row["revision"] != cart.revision or row["total"] != cart.total
                or row["expires"] <= time.time() or not cart.items):
            raise RuleError("Invalid, used or expired confirmation. Request a fresh preview.")
        if cart.total > HIGH_VALUE:
            if row["stage"] == 1:
                second = secrets.token_urlsafe(32)
                c.execute("UPDATE previews SET stage=2,digest=? WHERE uid=?", (store.digest(second), uid))
                return Receipt(status="RECONFIRM_REQUIRED", total=cart.total, confirmation_id=second,
                               message=f"₹{cart.total} is above ₹2,000. Ask again, then use the new ID and confirm_high_value=true.")
            if not req.confirm_high_value:
                raise RuleError("Explicit second confirmation required for orders above ₹2,000.")
        oid, now = "TG-" + secrets.token_hex(6).upper(), time.time()
        c.execute("INSERT INTO orders VALUES(?,?,?,?,NULL)", (oid, uid, cart.model_dump_json(), now))
        c.execute("DELETE FROM cart WHERE uid=?", (uid,))
        store.invalidate(c, uid)
        placed = Order(**cart.model_dump(), order_id=oid, status="PLACED", created_at=now)
        return Receipt(status="PLACED", order_id=oid, order=placed, total=cart.total,
                       message="Order placed.")


def as_order(row):
    if not row:
        raise RuleError("Order not found.")
    elapsed = max(0, time.time() - row["created"])
    status = "CANCELLED" if row["cancelled"] is not None else STATES[min(4, int(elapsed / STEP))]
    return Order(**Cart.model_validate_json(row["snapshot"]).model_dump(), order_id=row["id"],
                 status=status, created_at=row["created"])


def history(uid) -> list[Order]:
    with store.transaction() as c:
        return [as_order(r) for r in c.execute(
            "SELECT * FROM orders WHERE uid=? ORDER BY created DESC LIMIT 30", (uid,))]


def track(uid, order_id=None, cancel=False) -> Order:
    with store.transaction(cancel, uid) as c:
        if order_id:
            row = c.execute("SELECT * FROM orders WHERE uid=? AND id=?", (uid, order_id.upper())).fetchone()
        else:
            row = c.execute("SELECT * FROM orders WHERE uid=? ORDER BY created DESC LIMIT 1", (uid,)).fetchone()
        order = as_order(row)
        if cancel and order.status != "CANCELLED":
            if order.status not in ("PLACED", "ACCEPTED"):
                raise RuleError("Preparation has started. This order can no longer be cancelled.")
            c.execute("UPDATE orders SET cancelled=? WHERE uid=? AND id=?", (time.time(), uid, order.order_id))
            order.status = "CANCELLED"
        return order


def change_preference(uid, current, changes, *, clear_revision=None):
    """Keep valid carts. A confirmed move may clear only the reviewed revision."""
    with store.transaction(True, uid) as c:
        if store.profile(c, uid) != current:
            raise RuleError("Your settings changed. Check your preferences and try again.")
        moving = "city" in changes and changes["city"] != current.city
        if clear_revision is not None:
            revision = c.execute("SELECT revision FROM users WHERE id=?", (uid,)).fetchone()["revision"]
            if not moving or revision != clear_revision:
                raise RuleError("Your cart changed. Review it before switching cities.")
            c.execute("DELETE FROM cart WHERE uid=?", (uid,))
            c.execute("DELETE FROM saved_cart WHERE uid=?", (uid,))
        if moving:
            changes = dict(changes, address="City centre", lat=None, lng=None)
        new = type(current).model_validate({**current.model_dump(), **changes})
        if current != new:
            c.execute("UPDATE users SET profile=?,conversation='{}' WHERE id=?", (new.model_dump_json(), uid))
            store.invalidate(c, uid)
        return new, baskets(c, uid)
