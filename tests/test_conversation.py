"""Exercise the same state transitions through typed input and spoken turns."""
import json
import unittest

from app.conversation import Action, Conversation, Phase
from .runtime import running, token


class RoutingTest(unittest.TestCase):
    def test_only_checkout_can_authorize_a_purchase(self):
        for phase in Phase:
            for voice in (True, False):
                with self.subTest(phase=phase, voice=voice):
                    c = Conversation({"phase": phase})
                    self.assertEqual(c.resolve("yes", voice).action == Action.APPROVE,
                                     phase in {Phase.REVIEW, Phase.FINAL})
                    for phrase in ("yes but wait", "conform order", "I said yes yesterday", "no", "repeat that"):
                        self.assertNotEqual(c.resolve(phrase, voice).action, Action.APPROVE)
                    for phrase in ("haan", "ha", "please yes", "okay confirm"):
                        self.assertNotEqual(c.resolve(phrase, True).action, Action.APPROVE)
        self.assertNotEqual(Conversation({"pending": "legacy"}).resolve("yes", True).action, Action.APPROVE)

    def test_confirmation_is_tied_to_question_revision_and_expiry(self):
        c = Conversation({})
        c.bind(11)
        for phase, phrase in ((Phase.CLEAR_CONFIRM, "yes"), (Phase.MOVE, "clear and switch"),
                              (Phase.CITY, "yes")):
            c.enter(phase, until=0, patch={"city": "Hyderabad"})
            self.assertEqual(c.resolve(phrase, True).action, Action.EXPIRED)
        c.enter(Phase.CLEAR_CONFIRM, until=float("inf"))
        self.assertEqual(c.resolve("clear card", False).action, Action.ASK_CLEAR)
        self.assertEqual(c.resolve("clear card", True).action, Action.CLEAR)
        self.assertEqual(c.resolve("no", True).action, Action.KEEP)
        c.bind(12)
        self.assertNotEqual(c.resolve("yes", True).action, Action.CLEAR)
        self.assertNotEqual(c.resolve("clear card", True).action, Action.CLEAR)
        c.enter(Phase.MOVE, until=float("inf"), patch={"city": "Hyderabad"})
        c.bind(13)
        self.assertNotEqual(c.resolve("clear and switch", True).action, Action.MOVE)

    def test_number_resolves_against_only_the_active_question(self):
        c = Conversation({})
        for phase, expected in [(Phase.RESTAURANTS, Action.PICK_SHOP), (Phase.DISHES, Action.PICK_DISH),
                                (Phase.QUANTITY, Action.RESIZE), (Phase.BUDGET, Action.SET_BUDGET),
                                (Phase.COMPARE, Action.SWITCH)]:
            c.enter(phase)
            self.assertEqual(c.resolve("2", True).action, expected)
        c.enter(Phase.REVIEW, pending="never return this", expires=10)
        self.assertEqual(set(c.public()), {"state", "hint"})
        c.enter(Phase.READY)
        self.assertNotIn("pending", c.data)
        self.assertNotIn("expires", c.data)


class ConversationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = running()
        cls.client = cls.server.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)

    def setUp(self):
        self.auth = token(self.client, diet="veg", budget=1000)

    def turn(self, text, state, voice=True):
        response = self.client.post("/api/chat", headers=self.auth, json={"message": text, "voice": voice})
        self.assertIn("event: done", response.text, text)
        body = json.loads(response.text.split("event: done\ndata: ")[1])
        self.assertEqual(body["conversation"]["state"], state, (text, body["text"]))
        self.assertNotIn("confirmation_id", response.text)
        self.assertNotIn('"pending"', response.text)
        return body

    def orders(self):
        return self.client.get("/api/orders", headers=self.auth).json()

    def test_repeated_restaurant_pages_keep_the_last_actual_choices(self):
        page = self.turn("show me restaurants", "restaurants")
        seen = set()
        for _ in range(12):
            ids = {s["id"] for s in page["restaurants"][:3]}
            self.assertFalse(seen.intersection(ids))
            seen.update(ids)
            if not page["more"]:
                break
            page = self.turn("more restaurants", "restaurants")
        self.assertIn("last page", self.turn("next page", "restaurants")["text"])
        menu = self.turn("I'll take the first one", "dishes")
        self.assertTrue(all(d["restaurant_id"] == page["restaurants"][0]["id"] for d in menu["options"]))
        while menu["more"]:
            menu = self.turn("more options", "dishes")
        self.assertIn("last page", self.turn("more", "dishes")["text"])
        picked = self.turn("first", "review")
        self.assertEqual(picked["cart"]["items"][0]["id"], menu["options"][0]["id"])
        self.assertFalse(self.orders())

    def test_scope_of_followups_and_no_silent_add(self):
        self.turn("show restaurants", "restaurants")
        menu = self.turn("second", "dishes")
        rid = menu["options"][0]["restaurant_id"]
        self.turn("that one", "dishes")
        refined = self.turn("only under 450", "dishes")
        self.assertTrue(all(d["restaurant_id"] == rid and d["price"] < 450 for d in refined["options"]))
        sorted_page = self.turn("something cheaper", "dishes")
        self.assertFalse(sorted_page["basket"]["items"])
        self.assertTrue(all(d["restaurant_id"] == rid for d in sorted_page["options"]))
        self.turn("second one", "review")
        self.turn("cancel it", "ready")
        self.assertFalse(self.orders())

    def test_city_switch_sort_and_snack_requests_over_mcp(self):
        self.turn("Find me a dessert under ₹200", "dishes")
        for text, field in [("Fastest first", "eta_minutes"), ("Cheapest first", "price")]:
            options = self.turn(text, "dishes")["options"]
            values = [dish[field] for dish in options]
            self.assertEqual(values, sorted(values))
            self.assertTrue(all(d["price"] < 200 for d in options))
        self.turn("Change city to Hyderabad", "ready")
        self.turn("2", "ready")
        self.turn("Find me a dessert under ₹200", "alternatives")
        self.assertTrue(all(d["price"] < 200 for d in self.turn("Show options", "dishes")["options"]))
        snacks = self.turn("snake ideas", "dishes")
        self.assertIn("Snack ideas in Hyderabad", snacks["text"])
        self.assertFalse(self.turn("give me one day", "dishes")["basket"]["items"])
        cart = self.turn("1 biryani", "review")["cart"]
        self.assertIn("Biryani", cart["items"][0]["name"])
        self.assertEqual(cart["city"], "Hyderabad")
        self.assertFalse(self.orders())

    def test_recommendation_does_not_add_twice(self):
        preview = self.turn("Surprise me with a meal for this time of day", "review")
        repeated = self.turn("Surprise me with a meal for this time of day", "dishes")
        self.assertEqual(preview["cart"]["items"], repeated["basket"]["items"])
        self.assertFalse(self.orders())

    def test_quantity_before_a_dish_and_correction_over_mcp(self):
        self.turn("quantity", "portions")
        self.turn("make it three", "portions")
        cart = self.turn("masala dosa", "review")["cart"]
        self.assertEqual(cart["items"][0]["quantity"], 3)
        self.turn("clear the cut", "clear_confirm")
        self.turn("no", "ready")
        self.assertEqual(self.turn("review cart", "review")["cart"], cart)
        self.turn("delete the card", "clear_confirm")
        self.assertFalse(self.turn("yes", "ready")["cart"]["items"])
        self.turn("yes", "ready")
        self.assertFalse(self.orders())

    def test_repeating_either_review_is_read_only_and_preserves_the_stage(self):
        for qty, budget in [(1, 1000), (10, 5000)]:
            self.auth = token(self.client, diet="veg", budget=budget)
            first = self.turn(f"order {qty} masala dosas", "review")
            self.assertEqual(self.turn("repeat that", "review")["cart"], first["cart"])
            self.turn("yes, continue", "final")
            self.turn("yes, continue", "final")  # Never treat "continue" as final consent.
            self.turn("repeat that", "final", voice=False)
            self.turn("how much", "final")
            self.assertFalse(self.orders())
            self.turn("yes, confirm the total", "tracking")
            self.turn("where is it", "tracking")
            self.assertEqual(len(self.orders()), 1)
            self.turn("cancel it", "tracking")
            self.assertEqual(self.orders()[0]["status"], "CANCELLED")

    def test_continue_cannot_place_a_typed_order(self):
        self.turn("order a dosa", "review", voice=False)
        self.turn("yes, continue", "review", voice=False)
        self.turn("more options", "dishes")
        self.turn("yes", "dishes")
        self.assertFalse(self.orders())

    def test_budget_amount_quantity_and_approval_are_separate(self):
        self.turn("change my budget", "budget")
        self.turn("500", "ready")
        self.turn("order a dosa", "review")
        self.turn("make it two", "quantity")
        self.turn("change budget", "budget")
        self.turn("1000", "confirm_quantity")
        edited = self.turn("yes", "review")
        self.assertEqual(edited["cart"]["items"][0]["quantity"], 2)
        self.turn("yes", "final")
        self.turn("change quantity", "quantity")
        self.turn("one", "review")
        self.turn("yes", "final")
        self.assertFalse(self.orders())
        self.turn("no", "ready")
        self.turn("yes", "ready")
        self.assertFalse(self.orders())

    def test_two_carts_ambiguity_and_switch_are_not_checkout(self):
        self.auth = token(self.client, city="Hyderabad", diet="nonveg", budget=1000)
        self.turn("add chicken biryani", "review")
        self.turn("I want it from Biryani Hub", "dishes")
        self.turn("number three", "switch")
        self.assertTrue(self.turn("yes", "switch")["can_compare"])
        self.turn("keep both", "review")
        self.turn("compare carts", "compare")
        chosen = self.turn("second", "review")
        self.assertEqual(chosen["cart"]["total"], 286)
        self.assertFalse(self.orders())

    def test_session_isolation_and_reset_drop_pending_approval(self):
        self.turn("order a dosa", "review")
        self.turn("yes", "final")
        owner = self.auth
        self.auth = token(self.client)
        self.turn("yes", "ready")
        self.auth = owner
        self.client.post("/api/chat/reset", headers=self.auth).raise_for_status()
        self.turn("confirm total", "ready")
        self.assertFalse(self.orders())
