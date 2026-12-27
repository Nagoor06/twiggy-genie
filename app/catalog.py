"""Read-only seed indexes. Descriptions are dropped at the trust boundary."""
import json
import math
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ROOT = Path(__file__).resolve().parents[1]
CENTRES = {
    "Bengaluru": (12.9716, 77.5946), "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090), "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707), "Pune": (18.5204, 73.8567),
}
# A meal is an explicit search filter, independent of the server's clock.
BREAKFAST = frozenset({"idli", "dosa", "upma", "paratha", "vada", "bhature", "poha"})

SNACKS = frozenset({"chaat", "puri", "pav", "dabeli", "vada", "roll", "chikki", "idli", "salad"})

DIETS = {
    "veg": {"veg"}, "jain": {"veg"}, "eggetarian": {"veg", "egg"},
    "nonveg": {"nonveg", "egg", "veg"},
}
Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
ALLERGENS = {"peanut", "tree_nut", "soy", "dairy", "gluten", "egg", "shellfish", "fish"}
ALIASES = {
    "peanuts": "peanut", "groundnut": "peanut", "groundnuts": "peanut",
    "tree_nuts": "tree_nut", "cashew": "tree_nut", "almond": "tree_nut",
    "milk": "dairy", "lactose": "dairy", "soya": "soy", "soybean": "soy",
    "eggs": "egg", "wheat": "gluten", "shrimp": "shellfish", "prawn": "shellfish",
    "prawns": "shellfish", "crab": "shellfish", "shell_fish": "shellfish",
}
ALIAS_GROUPS = {"nut": {"peanut", "tree_nut"}, "nuts": {"peanut", "tree_nut"},
                "seafood": {"fish", "shellfish"}}


class RuleError(ValueError):
    """Safe, user-facing error from a business rule."""


def allergens(values: list[str]) -> list[str]:
    found = set()
    for name in values:
        word = re.sub(r"[- ]+", "_", name.lower().strip())
        found.update(ALIAS_GROUPS.get(word, {ALIASES.get(word, word)}))
    if found - ALLERGENS:
        raise RuleError("Unsupported allergen. We can only check " + ", ".join(sorted(ALLERGENS)))
    return sorted(found)


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class Profile(Model):
    city: str = "Bengaluru"
    diet: Diet = "veg"
    allergens: list[str] = Field(default_factory=list, max_length=24)
    budget: int = Field(default=800, ge=1, le=100000, strict=True)
    address: str = Field(default="City centre", min_length=1, max_length=180)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("city")
    @classmethod
    def city_name(cls, v):
        city = {"bangalore": "Bengaluru", "new delhi": "Delhi"}.get(v.lower(), v.title())
        if city not in CENTRES:
            raise ValueError("Choose a supported city")
        return city

    @field_validator("diet", mode="before")
    @classmethod
    def diet_name(cls, v):
        if isinstance(v, str):
            return v.lower().replace("-", "").replace(" ", "").replace("vegetarian", "veg")
        return v

    @field_validator("allergens")
    @classmethod
    def known(cls, v):
        return allergens(v)

    @model_validator(mode="after")
    def pair(self):
        if (self.lat is None) != (self.lng is None):
            raise ValueError("Supply both latitude and longitude")
        return self


class Restaurant(Model):
    id: str
    name: str
    city: str
    cuisine: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int


class Dish(Model):
    id: str
    restaurant_id: str
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float


def seed(name):
    return json.loads((ROOT / "data" / f"{name}.json").read_text(encoding="utf8"))


RESTAURANTS = {r["id"]: Restaurant(**{k: r[k] for k in Restaurant.model_fields})
               for r in seed("restaurants")}
DISHES = {d["id"]: Dish(**d) for d in seed("dishes")}
MENUS = {rid: [] for rid in RESTAURANTS}
for item in DISHES.values():
    MENUS[item.restaurant_id].append(item)
CUISINES = sorted({r.cuisine for r in RESTAURANTS.values()})


def travel(profile: Profile, r: Restaurant) -> int:
    """Haversine great-circle distance and a nominal 24 km/h courier."""
    lat, lng = CENTRES[profile.city] if profile.lat is None else (profile.lat, profile.lng)
    a, b = math.radians(lat), math.radians(r.lat)
    h = (math.sin((a - b) / 2) ** 2 + math.cos(a) * math.cos(b)
         * math.sin(math.radians(lng - r.lng) / 2) ** 2)
    return math.ceil(2 * 6371 * math.asin(math.sqrt(min(h, 1))) * 60 / 24)


def conflict(d: Dish, profile: Profile, diet: Diet | None = None, exclude=()) -> str | None:
    for rule in (profile.diet, diet):
        if rule and (d.veg_type not in DIETS[rule] or rule == "jain" and not d.jain_friendly):
            return f"{d.name} conflicts with your {rule} diet."
    tags = set(d.allergens)
    if d.veg_type == "egg":
        tags.add("egg")
    if d.name.lower().startswith("fish "):
        tags.add("fish")
    blocked = tags.intersection(set(profile.allergens).union(exclude))
    if blocked:
        return f"{d.name} contains {', '.join(sorted(blocked))}, which you avoid."
    return None
