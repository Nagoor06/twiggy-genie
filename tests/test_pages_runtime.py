"""Exercise the same adapter the Pages worker loads, including its actual argument mapping."""
import json
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

from app import store
from app.catalog import CENTRES, DIETS, DISHES, RESTAURANTS, SNACKS


class PagesRuntimeTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(store, "DB", str(Path(directory) / "demo.db")))
        self.enterContext(patch.dict(os.environ, GENIE_API_KEY=""))
        self.fresh()

    def fresh(self):
        # Emulate a new tab, without importing a singleton guest into the test process.
        self.handle = runpy.run_path(str(Path(__file__).resolve().parents[1] / "pages/runtime.py"))["handle"]

    async def api(self, path, body=None, method=None):
        raw = json.dumps({"url": "/api/" + path, "body": body,
                          "method": method or ("GET" if body is None else "POST")})
        result = json.loads(await self.handle(raw))
        self.assertNotIn("error", result, (path, body, result))
        return result["data"]

    async def say(self, text, voice=False):
        events = await self.api("chat", {"message": text, "voice": voice})
        self.assertEqual(events[-1][0], "done")
        self.assertNotIn("confirmation_id", str(events))
        return events[-1][1]

    async def profile(self, city, diet="veg", budget=500):
        await self.api("profile", {"city": city, "diet": diet, "budget": budget}, "PUT")

    async def test_shortcuts_all_cities_and_diets(self):
        queries = ("Surprise me with a meal for this time of day", "A light, mild meal",
                   "Something spicy under ₹300", "Find me a dessert under ₹200", "1 biryani", "snack ideas")
        for city in CENTRES:
            for diet, allowed in DIETS.items():
                for query in queries:
                    with self.subTest(city=city, diet=diet, query=query):
                        self.fresh()
                        await self.profile(city, diet)
                        result = await self.say(query)
                        self.assertIn(result["kind"], {"preview", "options", "unavailable", "refuse"})
                        if query.startswith("Surprise") and diet == "veg":
                            self.assertEqual(result["kind"], "preview")
                        cart = await self.api("cart")
                        self.assertEqual(cart["city"], city)
                        self.assertFalse(await self.api("orders"))
                        for dish in cart["items"] + result.get("options", []):
                            restaurant = RESTAURANTS[dish["restaurant_id"]]
                            self.assertEqual(restaurant.city, city)
                            self.assertTrue(restaurant.is_open)
                            self.assertIn(dish["veg_type"], allowed)
                            if diet == "jain":
                                self.assertTrue(DISHES[dish["id"]].jain_friendly)
                            self.assertLessEqual(dish["price"], 500)
                            if "dessert" in query:
                                self.assertEqual(restaurant.cuisine, "Desserts")
                                self.assertLess(dish["price"], 200)
                            if "spicy" in query:
                                self.assertLess(dish["price"], 300)
                                self.assertGreaterEqual(dish["spice_level"], 4)
                            if "mild" in query:
                                self.assertLessEqual(dish["spice_level"], 2)
                            if "biryani" in query:
                                self.assertIn("biryani", dish["name"].lower())

    async def test_city_change_alternatives_snacks_and_biryani(self):
        self.assertEqual((await self.say("Surprise me with a meal for this time of day"))["kind"], "preview")
        await self.say("Find me a dessert under ₹200")
        await self.profile("Hyderabad")
        self.assertFalse((await self.api("cart"))["items"])
        self.assertEqual((await self.say("yes"))["kind"], "clarify")
        self.assertEqual((await self.say("Find me a dessert under ₹200"))["kind"], "unavailable")
        options = (await self.say("Show options"))["options"]
        self.assertTrue(all(d["price"] < 200 for d in options))
        chosen = await self.say("option 1")
        self.assertEqual(chosen["cart"]["items"][0]["id"], options[0]["id"])
        self.assertEqual((await self.say("yes"))["kind"], "placed")
        await self.say("hello")
        snacks = await self.say("snake ideas", True)
        for d in snacks["options"]:
            self.assertTrue(SNACKS.intersection(d["name"].lower().split()))
        self.assertEqual((await self.say("give me one day", True))["kind"], "clarify")
        self.assertFalse((await self.api("cart"))["items"])
        cart = (await self.say("1 biryani"))["cart"]
        self.assertEqual(cart["city"], "Hyderabad")
        self.assertIn("Biryani", cart["items"][0]["name"])
        self.assertEqual(cart["items"][0]["veg_type"], "veg")
        self.assertEqual(cart["items"][0]["quantity"], 1)
        self.assertEqual(len(await self.api("orders")), 1)

    async def test_direct_voice_order_and_tracking(self):
        await self.profile("Hyderabad")
        await self.say("Find me a dessert under ₹200")
        first = await self.say("1 biryani", True)
        self.assertEqual(first["kind"], "preview")
        self.assertLessEqual(first["cart"]["total"], 500)
        self.assertEqual((await self.say("yes", True))["kind"], "voice_check")
        self.assertFalse(await self.api("orders"))
        order = (await self.say("confirm total", True))["order"]
        self.assertEqual((await self.say("where is it"))["order"]["order_id"], order["order_id"])
        self.assertEqual((await self.say("cancel it"))["order"]["status"], "CANCELLED")
        self.assertEqual(len(await self.api("orders")), 1)

    async def test_broad_budget_and_diet_survive_followups(self):
        await self.profile("Hyderabad")
        await self.say("Show options under 200")
        await self.say("1 biryani")
        self.assertFalse((await self.api("cart"))["items"])
        await self.say("Find me a dessert under 200")
        await self.say("1 biryani for the same budget")
        self.assertFalse((await self.api("cart"))["items"])
        await self.profile("Hyderabad", budget=199)
        await self.say("Find me a dessert under 200")
        await self.say("1 biryani")
        self.assertFalse((await self.api("cart"))["items"])

    async def test_new_search_restores_budget_with_an_existing_cart(self):
        await self.profile("Hyderabad")
        original = (await self.say("order idli sambar"))["cart"]
        await self.say("Find me a dessert under ₹200")
        await self.say("A light, mild meal")
        await self.say("Find me a dessert under ₹200")
        offers = (await self.say("Show options"))["options"]
        self.assertTrue(all(d["price"] < 200 for d in offers))
        await self.say("snake ideas")
        await self.say("give me one day")
        result = await self.say("1 biryani")
        self.assertEqual(result["kind"], "switch")
        self.assertIn("Biryani", result["text"])
        self.assertEqual(result["basket"]["items"], original["items"])
        self.assertFalse(await self.api("orders"))

    async def test_new_search_preserves_earlier_general_budget(self):
        await self.profile("Hyderabad")
        await self.say("Show options under 200")
        await self.say("Find me a dessert under 150")
        await self.say("1 biryani")
        self.assertFalse((await self.api("cart"))["items"])

    async def test_sorting_keeps_menu_and_selects_the_displayed_item(self):
        await self.say("Find me a dessert under ₹200")
        for order, field in (("Fastest first", "eta_minutes"), ("Fastest first", "eta_minutes"),
                             ("Cheapest first", "price"), ("Fastest first", "eta_minutes")):
            items = (await self.say(order))["options"]
            values = [item[field] for item in items]
            self.assertEqual(values, sorted(values))
            self.assertTrue(all(i["price"] < 200 for i in items))
            self.assertFalse((await self.api("cart"))["items"])
        choice = (await self.say("the second one"))["cart"]["items"]
        self.assertEqual(choice[0]["id"], items[1]["id"])
