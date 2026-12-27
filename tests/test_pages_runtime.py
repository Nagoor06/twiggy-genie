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
        self.enterContext(patch.object(store, "DATABASE_URL", ""))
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

    async def test_surprises_rotate_without_changing_the_first_cart(self):
        prompt = "Surprise me with a meal for this time of day"
        initial = (await self.say(prompt))["cart"]
        seen = {initial["items"][0]["name"].split(" (")[0]}
        for text in (prompt, prompt, "another one", "another suggestion", "another pick"):
            result = await self.say(text)
            self.assertTrue(result["surprise"])
            self.assertEqual(len(result["options"]), 1)
            dish = result["options"][0]
            name = dish["name"].split(" (")[0]
            self.assertNotIn(name, seen)
            self.assertEqual(dish["veg_type"], "veg")
            self.assertLessEqual(dish["price"], 500)
            self.assertEqual(result["basket"], initial)
            seen.add(name)
        await self.say("clear the cart")
        fresh = await self.say(prompt)
        self.assertNotIn(fresh["cart"]["items"][0]["name"].split(" (")[0], seen)
        await self.say("another one")
        self.assertIn((await self.say("yes", True))["kind"], {"switch", "preview"})
        self.assertFalse(await self.api("orders"))

    async def test_another_pick_keeps_filters_and_cycles_only_after_exhaustion(self):
        first = (await self.say("Surprise me with a dessert under ₹200"))["cart"]
        names = [first["items"][0]["name"].split(" (")[0]]
        for _ in range(4):
            suggestion = await self.say("another pick")
            dish = suggestion["options"][0]
            self.assertEqual(RESTAURANTS[dish["restaurant_id"]].cuisine, "Desserts")
            self.assertLess(dish["price"], 200)
            self.assertEqual(suggestion["basket"], first)
            names.append(dish["name"].split(" (")[0])
        # Four distinct desserts in the Bengaluru fixture, with one in the cart.
        self.assertEqual(len(set(names[:4])), 4)
        self.assertEqual(names[4], names[1])
        self.assertFalse(await self.api("orders"))

    async def test_city_move_protects_both_carts_and_rejects_stale_consent(self):
        await self.profile("Hyderabad", "nonveg", 1000)
        for phrase in ("add chicken biryani", "Biryani Hub", "number 3", "keep both carts"):
            await self.say(phrase)
        before = await self.api("cart")
        self.assertTrue(before["saved"]["items"])
        request = "change city to Bengaluru and make vegetarian"
        self.assertIn("both carts", (await self.say(request))["text"])
        self.assertEqual((await self.say("yes"))["basket"], before)
        changed = await self.api("cart", {"mode": "set_saved", "dish_id": before["saved"]["items"][0]["id"],
                                          "quantity": 2, "expected_revision": before["revision"]})
        await self.say("clear and switch")
        self.assertEqual(await self.api("cart"), changed)
        await self.say(request)
        await self.say("clear and switch")
        after = await self.api("cart")
        self.assertEqual(after["city"], "Bengaluru")
        self.assertFalse(after["items"])
        self.assertIsNone(after["saved"])
        self.assertFalse(await self.api("orders"))

    async def test_voice_cart_and_city_corrections(self):
        cart = (await self.say("surprise me", True))["cart"]
        pending = await self.say("clear the cut", True)
        self.assertEqual(pending["conversation"]["state"], "clear_confirm")
        self.assertEqual(pending["basket"], cart)
        self.assertFalse((await self.say("clear the cart", True))["cart"]["items"])
        await self.say("quantity", True)
        self.assertIn("3 portions", (await self.say("make it three", True))["text"])
        noisy = await self.say("Change City to bank Hyderabad", True)
        self.assertEqual(noisy["conversation"]["state"], "city")
        self.assertEqual(noisy["basket"]["city"], "Bengaluru")
        result = await self.say("Hyderabad and make non-vegetarian", True)
        self.assertEqual(result["preferences"]["city"], "Hyderabad")
        self.assertEqual(result["preferences"]["diet"], "nonveg")
        await self.say("Set my diet to non-vegetarian", True)
        cart = (await self.say("1 biryani", True))["cart"]
        self.assertEqual(cart["items"][0]["quantity"], 1)
        for phrase in ("You are delete the card and make it", "delete my credit card", "clear my payment card"):
            reply = await self.say(phrase, True)
            self.assertEqual(reply["conversation"]["state"], "ready")
            self.assertEqual(reply["basket"], cart)
        self.assertEqual((await self.say("Delete the card", True))["basket"], cart)
        self.assertFalse((await self.say("Clear card", True))["cart"]["items"])
        self.assertIn("already empty", (await self.say("Clear card", True))["text"])
        await self.say("yes", True)
        self.assertFalse(await self.api("orders"))

    async def test_switching_city_requires_explicit_confirmation_with_food(self):
        initial = (await self.say("order a dosa"))["cart"]
        move = "set my diet to non-vegetarian and change city to Hyderabad"
        self.assertEqual((await self.say(move))["kind"], "profile_conflict")
        self.assertEqual((await self.say("yes"))["basket"], initial)
        self.assertEqual((await self.say("keep cart"))["basket"], initial)
        self.assertEqual((await self.api("profile"))["profile"]["diet"], "veg")
        await self.say(move)
        result = await self.say("clear and switch")
        self.assertEqual(result["preferences"]["city"], "Hyderabad")
        self.assertEqual(result["preferences"]["diet"], "nonveg")
        self.assertFalse(result["basket"]["items"])
        self.assertFalse(await self.api("orders"))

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
