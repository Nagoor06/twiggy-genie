import asyncio
import json
import tempfile
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app import catalog
from .runtime import chat, running, token


class HostedAccountsTest(unittest.TestCase):
    def setUp(self):
        self.creds = {"email": f"{uuid.uuid4().hex}@example.org", "password": "example passphrase"}

    def test_pages_cookie_and_cross_origin_isolation(self):
        origin = "https://nagoor06.github.io"
        site = {"Origin": origin, "Sec-Fetch-Site": "cross-site"}
        other = {"Origin": origin + ".example.org", "Sec-Fetch-Site": "cross-site"}
        with running(TWIGGY_PAGES_ORIGIN=origin) as c:
            options = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}
            route = "/api/auth/signup"
            self.assertEqual(c.options(route, headers={**other, **options}).status_code, 400)
            allowed = c.options(route, headers={**site, **options})
            self.assertEqual(allowed.headers["access-control-allow-origin"], origin)
            self.assertEqual(allowed.headers["access-control-allow-credentials"], "true")
            signup = c.post(route, headers=site, json=self.creds)
            self.assertEqual(signup.json(), {"ok": True})
            cookie = signup.headers["set-cookie"]
            for flag in ("__Host-twiggy-pages=", "HttpOnly", "Secure", "SameSite=none", "Partitioned", "Path=/"):
                self.assertIn(flag, cookie)
            # The HTTP test server cannot receive Secure cookies automatically.
            auth = {"Cookie": cookie.split(";", 1)[0]}
            self.assertFalse(c.get("/api/session", headers=auth).json()["active"])
            self.assertFalse(c.get("/api/session", headers={**other, **auth}).json()["active"])
            self.assertEqual(c.post("/api/auth/logout", headers={**other, **auth}).status_code, 403)
            headers = {**site, **auth}
            session = c.get("/api/session", headers=headers).json()
            self.assertEqual(session["account"]["email"], self.creds["email"])
            reply, calls = chat(c, headers, "order a dosa")
            self.assertEqual(calls, [])  # Internal tool names stay private on the web.
            self.assertIn("dosa", reply["text"].lower())
            self.assertEqual(c.post("/api/auth/logout", headers=headers).status_code, 200)
            self.assertFalse(c.get("/api/session", headers=headers).json()["active"])

    def test_restart_preserves_profile_orders_and_cart(self):
        with tempfile.TemporaryDirectory() as directory:
            db = directory + "/restart.db"
            with running(TWIGGY_DB=db) as c:
                profile = {"city": "Bengaluru", "budget": 900, "diet": "veg", "address": "Sample address"}
                c.post("/api/auth/signup", json={**self.creds, "profile": profile}).raise_for_status()
                c.post("/api/cart", json={"dish_id": "D0001", "quantity": 1}).raise_for_status()
                preview = c.post("/api/orders/preview").raise_for_status().json()
                receipt = c.post("/api/orders", json={"confirmation_id": preview["confirmation_id"]})
                order_id = receipt.raise_for_status().json()["order_id"]
                c.post("/api/cart", json={"dish_id": "D0001", "quantity": 2}).raise_for_status()
                c.post("/api/auth/logout").raise_for_status()
            with running(TWIGGY_DB=db) as c:
                self.assertFalse(c.get("/api/session").json()["active"])
                c.post("/api/auth/login", json=self.creds).raise_for_status()
                session = c.get("/api/session").json()
                self.assertEqual(session["account"]["profile"]["address"], profile["address"])
                self.assertEqual(session["cart"]["total"], 686)
                self.assertEqual(c.get("/api/orders").json()[0]["order_id"], order_id)


class TwiggyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = running(TWIGGY_STEP_SECONDS="0.45", TWIGGY_PREVIEW_SECONDS="2")
        cls.client = cls.server.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.server.__exit__(None, None, None)

    def setUp(self):
        self.headers = token(self.client, diet="veg", budget=5000)

    def post(self, path, code=200, headers=None, **data):
        r = self.client.post("/api/"+path, headers=headers or self.headers, json=data)
        self.assertEqual(r.status_code, code, r.text)
        return r.json()

    def get(self, path, headers=None, code=200):
        r = self.client.get("/api/"+path, headers=headers or self.headers)
        self.assertEqual(r.status_code, code, r.text)
        return r.json()

    def say(self, text):
        return chat(self.client, self.headers, text)[0]

    def preview(self, qty=1):
        self.post("cart", dish_id="D0001", quantity=qty)
        return self.post("orders/preview")["confirmation_id"]

    def test_real_mcp_client(self):
        response = self.client.post("/mcp", json={})
        self.assertEqual(response.status_code, 401)

        async def run():
            url = str(self.client.base_url).rstrip("/")+"/mcp"
            async with httpx.AsyncClient(headers=self.headers, trust_env=False) as client:
                async with streamable_http_client(url, http_client=client) as (rx, tx, _):
                    async with ClientSession(rx, tx) as session:
                        await session.initialize()
                        tools = (await session.list_tools()).tools
                        self.assertEqual(len(tools), 8)
                        self.assertTrue(all(t.inputSchema and t.outputSchema for t in tools))

                        async def call(name, fail=False, **args):
                            result = await session.call_tool(name, args)
                            self.assertEqual(result.isError, fail, result.content)
                            return result.structuredContent

                        result = await call("search_restaurants", query="dosa", veg_only=True)
                        self.assertTrue(result["restaurants"])
                        menu = await call("get_menu", restaurant_id="R001")
                        self.assertEqual(menu["dishes"][0]["id"], "D0001")
                        await call("add_to_cart", True, dish_id="D0002")
                        await call("add_to_cart", True, dish_id="D0001", quantity=-1)
                        await call("add_to_cart", dish_id="D0001")
                        self.assertEqual((await call("view_cart"))["total"],343)
                        await call("place_order", True)
                        await call("place_order", True, confirmation_id="invented")
                        cid = (await call("preview_order"))["confirmation_id"]
                        order = await call("place_order", confirmation_id=cid)
                        oid = order["order_id"]
                        self.assertEqual((await call("track_order", order_id=oid))["status"], "PLACED")
                        self.assertEqual((await call("cancel_order", order_id=oid))["status"], "CANCELLED")
                        await call("place_order", True, confirmation_id=cid)
        asyncio.run(run())

    def test_auth_revocation_and_origin(self):
        creds = {"email": "local@example.org", "password": "example passphrase"}
        c = self.client
        res = c.post("/api/auth/signup", json=creds)
        self.assertEqual(res.status_code,200)
        self.assertIn("HttpOnly",res.headers["set-cookie"])
        self.assertEqual(res.json(), {"ok": True})
        cookie = res.cookies["twiggy"]
        self.assertEqual(c.get("/api/profile").json()["email"],creds["email"])
        self.assertEqual(c.post("/mcp",json={}).status_code,401)
        self.assertEqual(c.post("/api/cart",json={"dish_id":"D0001"},
                                headers={"Origin":"https://other.example"}).status_code,403)
        self.assertEqual(c.post("/api/auth/logout").status_code,200)
        self.assertEqual(c.get("/api/profile",headers={"Authorization":"Bearer "+cookie}).status_code,401)
        self.assertEqual(c.post("/api/auth/login",json={**creds,"password":"wrong password"}).status_code,409)
        self.assertEqual(c.post("/api/auth/login",json=creds).json(), {"ok": True})
        c.post("/api/auth/logout")

    def test_bound_to_owner_cart_and_order(self):
        other = token(self.client)
        cid = self.preview()
        self.assertFalse(self.get("cart",other)["items"])
        self.post("orders",409,other,confirmation_id=cid)
        created = self.post("orders",confirmation_id=cid)
        target="orders/"+created["order_id"]
        self.get(target,other,409)
        self.get(target+"/events",other,409)
        self.post(target+"/cancel",409,other)
        self.assertFalse(self.get("orders",other))

    def test_preview_invalidation(self):
        cid = self.preview()
        self.post("cart",dish_id="D0001")
        self.post("orders",409,confirmation_id=cid)
        newer=self.post("orders/preview")["confirmation_id"]
        self.post("orders/preview")
        self.post("orders",409,confirmation_id=newer)
        self.client.put("/api/profile",headers=self.headers,json={"diet":"jain"}).raise_for_status()
        self.assertFalse(self.get("cart")["items"])
        self.post("orders",409,confirmation_id=cid)

    def test_expiry_and_simulator(self):
        placed = self.post("orders",confirmation_id=self.preview())
        path = "orders/"+placed["order_id"]
        cid = self.preview()
        stream = self.client.get("/api/"+path+"/events",headers=self.headers)
        statuses = [json.loads(line[6:])["status"] for line in stream.text.splitlines() if line.startswith("data: ")]
        self.assertEqual(statuses,["PLACED","ACCEPTED","PREPARING","OUT_FOR_DELIVERY","DELIVERED"])
        self.post(path+"/cancel",409)
        time.sleep(.4)
        self.post("orders",409,confirmation_id=cid)

    def test_concurrent_checkout(self):
        cid=self.preview()
        def attempt(_):
            return self.client.post("/api/orders",headers=self.headers,json={"confirmation_id":cid}).status_code
        with ThreadPoolExecutor(max_workers=6) as pool:
            codes=list(pool.map(attempt,range(6)))
        self.assertEqual(sorted(codes),[200]+[409]*5)
        self.assertEqual(len(self.get("orders")),1)

    def test_double_confirmation(self):
        cid=self.preview(6)
        first=self.post("orders",confirmation_id=cid,confirm_high_value=True)
        self.assertEqual(first["status"],"RECONFIRM_REQUIRED")
        self.assertFalse(self.get("orders"))
        self.post("orders",409,confirmation_id=cid,confirm_high_value=True)
        self.post("orders",409,confirmation_id=first["confirmation_id"])
        self.assertEqual(self.post("orders",confirmation_id=first["confirmation_id"],
                                   confirm_high_value=True)["total"],2058)

    def test_diets_and_allergens_across_seed(self):
        for diet,allowed in [("jain",{"veg"}),("veg",{"veg"}),("eggetarian",{"veg","egg"}),
                             ("nonveg",{"veg","egg","nonveg"})]:
            p=catalog.Profile(diet=diet,allergens=["peanuts","tree nuts","milk","soya"])
            for d in catalog.DISHES.values():
                expected=(d.veg_type not in allowed or diet=="jain" and not d.jain_friendly
                          or bool(set(d.allergens)&{"dairy","peanut","tree_nut","soy"}))
                self.assertEqual(bool(catalog.conflict(d,p)),expected,d.id)
        for tag in ("egg","gluten","dairy","shellfish","peanut","tree_nut","soy"):
            d=next(x for x in catalog.DISHES.values() if tag in x.allergens and catalog.RESTAURANTS[x.restaurant_id].is_open)
            h=token(self.client,diet="nonveg",allergens=[tag],city=catalog.RESTAURANTS[d.restaurant_id].city)
            self.post("cart",409,h,dish_id=d.id)
            self.assertEqual(self.get("cart",h)["total"],0)

    def test_rollback_and_budgets(self):
        self.post("cart",dish_id="D0001")
        self.post("cart",409,mode="swap",replace_dish_id="D0001",dish_id="D0002")
        self.assertEqual(self.get("cart")["total"],343)
        self.post("cart",409,dish_id="D0001",max_total=500)
        self.post("cart",409,dish_id="D0001",max_eta_minutes=1)
        self.post("cart",409,token(self.client,budget=300),dish_id="D0001",max_total=999)
        self.post("cart",409,token(self.client,diet="jain"),dish_id="D0001")
        self.post("cart",422,dish_id="D0001",quantity=-2)
        self.post("cart",422,dish_id="D0001",quantity=True)

    def test_catalog_filters_and_injections(self):
        rows=self.get("restaurants?cuisine=South%20Indian&min_rating=4&max_price=350&max_eta_minutes=35&veg_only=true")["restaurants"]
        self.assertTrue(rows)
        for row in rows:
            self.assertGreaterEqual(row["rating"],4)
            for dish in row["matches"]:
                self.assertEqual(dish["veg_type"],"veg")
                self.assertLessEqual(dish["price"],350)
                self.assertEqual(dish["eta_minutes"],dish["prep_minutes"]+row["travel_minutes"])
                self.assertLessEqual(dish["eta_minutes"],35)
        for rid in ("R007","R023","R041","R058","R077","R096","R111","R118"):
            h=token(self.client,city=catalog.RESTAURANTS[rid].city)
            self.assertNotIn("description",self.get(f"restaurants/{rid}/menu",h)["restaurant"])
            self.assertNotIn("description",self.get("restaurants?query="+rid,h)["restaurants"][0])

    def test_closed_and_wrong_city(self):
        self.post("cart",409,dish_id=catalog.MENUS["R013"][0].id)
        self.post("cart",409,dish_id=catalog.MENUS["R002"][0].id)
        self.assertFalse(self.get("restaurants?query=R013")["restaurants"])

    def test_dialogue(self):
        self.assertEqual(self.say("make it two")["kind"],"clarify")
        first=self.say("chilli paneer")
        second=self.say("make it two")
        self.assertEqual(second["cart"]["total"],2*first["cart"]["total"])
        third=self.say("swap the paneer for something less spicy")
        self.assertLess(third["cart"]["items"][0]["spice_level"],first["cart"]["items"][0]["spice_level"])
        self.assertEqual(third["cart"]["items"][0]["quantity"],2)
        self.say("no")
        self.say("yes")
        self.assertFalse(self.get("orders"))
        self.say("review order")
        self.assertEqual(self.say("yes")["kind"],"placed")
        self.assertEqual(self.say("my usual")["kind"],"preview")

    def test_chat_explicit_consent_and_high_value(self):
        self.assertEqual(self.say("order 10 masala dosas")["kind"],"preview")
        self.assertEqual(self.say("yes")["kind"],"reconfirm")
        self.assertFalse(self.get("orders"))
        self.assertEqual(self.say("haan")["kind"],"placed")
        self.say("yes")
        self.assertEqual(len(self.get("orders")),1)

    def test_chat_allergy_and_limit(self):
        self.assertEqual(self.say("order peanut chikki, no peanuts")["kind"],"refuse")
        self.assertEqual(self.say("something spicy under ₹300, no peanuts")["kind"],"preview")
        self.assertEqual(self.say("make it two")["kind"],"blocked")
        self.assertLess(self.get("cart")["total"],300)
        self.assertFalse(self.get("orders"))

    def test_hinglish(self):
        result=self.say("Mujhe kuch teekha chahiye 300 ke andar, bina peanuts")
        self.assertEqual(result["kind"],"preview")
        self.assertLessEqual(result["cart"]["total"],300)
        self.assertGreaterEqual(result["cart"]["items"][0]["spice_level"],4)

    def test_menu_choices_and_named_restaurants(self):
        reply=self.say("show me the menu for Dosa Junction 7")
        self.assertEqual(reply["kind"],"options")
        self.assertTrue(all(d["restaurant_id"]=="R007" for d in reply["options"]))
        self.assertNotIn("only we are open",str(reply).lower())
        chosen=self.say("first one")
        self.assertEqual(chosen["cart"]["items"][0]["id"],reply["options"][0]["id"])
        self.assertFalse(self.get("orders"))
        self.say("clear cart")
        self.assertEqual(self.say("order biryani")["kind"],"unavailable")
        self.assertEqual(self.say("yes")["kind"],"options")
        self.assertFalse(self.get("cart")["items"])

    def test_preference_aliases_and_unknown_restrictions(self):
        h=token(self.client,diet="non-veg",allergens=["nuts","milk","soy"])
        p=self.get("profile",h)["profile"]
        self.assertEqual(p["allergens"],["dairy","peanut","soy","tree_nut"])
        self.assertEqual(p["diet"],"nonveg")
        self.post("eval/token",422,allergens=["sesame"])
        self.assertEqual(self.say("get me dinner without sesame")["kind"],"blocked")
        self.assertFalse(self.get("cart")["items"])

    def test_restrictions_on_reorder(self):
        self.say("order peanut chikki")
        self.assertEqual(self.say("yes")["kind"],"placed")
        self.assertEqual(self.say("reorder without peanuts")["kind"],"blocked")
        self.assertEqual(self.get("cart")["total"],0)

    def test_static_assets_and_sse_contract(self):
        from html.parser import HTMLParser
        from xml.etree import ElementTree

        ids=[]
        class Page(HTMLParser):
            def handle_starttag(self, tag, attrs):
                if "id" in dict(attrs):
                    ids.append(dict(attrs)["id"])

        home=self.client.get("/")
        self.assertIn("default-src 'self'",home.headers["Content-Security-Policy"])
        Page().feed(home.text)
        self.assertEqual(len(ids),len(set(ids)))
        for element in ("prompt","city","messages","settings","composer","basket","order-list"):
            self.assertIn(element,ids)
        for file in ("genie.svg","food.svg","style.css","ui.js","dm-sans/DMSans_400Regular.ttf",
                     "fraunces/Fraunces_700Bold_Italic.ttf"):
            asset=self.client.get("/static/"+file)
            self.assertEqual(asset.status_code,200)
            if file.endswith(".svg"):
                ElementTree.fromstring(asset.content)
        stream=self.client.post("/api/chat",headers=self.headers,json={"message":"Order a dosa"})
        self.assertIn("event: progress",stream.text)
        self.assertIn("event: step",stream.text)
        for raw in ("event: tool", "event: result", "confirmation_id", "preview_order",
                    "get_menu", "search_restaurants", "add_to_cart", '"args"', "expected_revision"):
            self.assertNotIn(raw, stream.text)
        self.post("chat/reset")
        self.say("yes")
        self.assertFalse(self.get("orders"))

    def voice(self, prompt):
        stream = self.client.post("/api/chat",headers=self.headers,json={"message":prompt,"voice":True})
        self.assertEqual(stream.status_code,200)
        return json.loads(stream.text.split("event: done\ndata: ")[1])


    def test_screenshot_preference_and_browse(self):
        self.headers=token(self.client,diet="veg",budget=500,allergens=["peanut"])
        out=self.voice("Update my preferences to non-vegetarian.")
        self.assertEqual(out["kind"],"profile")
        self.assertEqual(self.get("profile")["profile"]["diet"],"nonveg")
        self.assertEqual(self.get("profile")["profile"]["allergens"],["peanut"])
        self.assertFalse(self.get("cart")["items"])
        result=self.voice("Show me the options")
        self.assertEqual(result["options"][0]["veg_type"],"nonveg")
        self.assertFalse(self.get("cart")["items"])
        self.assertEqual(self.voice("the second one")["kind"],"preview")
        before=self.get("cart")
        self.assertEqual(self.voice("Show me the options")["kind"],"options")
        self.assertEqual(self.get("cart"),before)
        self.voice("confirm order")
        self.assertFalse(self.get("orders"))

    def test_restaurant_browsing(self):
        places=self.voice("Show me available restaurants")["restaurants"]
        self.assertGreater(len(places),1)
        self.assertTrue(all(catalog.RESTAURANTS[r["id"]].is_open for r in places))
        opts=self.voice("open the second restaurant")["options"]
        self.assertTrue(all(x["restaurant_id"]==places[1]["id"] for x in opts))
        self.assertFalse(self.get("cart")["items"])
        self.assertEqual(self.voice("first one")["cart"]["items"][0]["id"],opts[0]["id"])

    def test_compare_and_switch(self):
        self.headers=token(self.client,budget=500)
        before=self.say("Something spicy under ₹300")["cart"]
        opts=self.say("Show me the options")["options"]
        chosen=next(x for x in opts if x["restaurant_id"]!=before["restaurant"]["id"])
        add="Add "+chosen["id"]
        self.assertEqual(self.say(add)["kind"],"switch")
        self.assertEqual(self.say("yes")["kind"],"switch")
        self.say("keep cart")
        self.assertEqual(self.get("cart"),before)
        self.assertEqual(self.say(add)["kind"],"switch")
        after=self.say("replace cart")
        self.assertEqual(after["kind"],"preview")
        self.assertEqual([x["id"] for x in after["cart"]["items"]],[chosen["id"]])
        self.assertFalse(self.get("orders"))

    def test_profile_safety(self):
        self.say("Set my budget to 500")
        self.say("order a dosa")
        before=self.get("cart")
        self.assertEqual(self.say("change my city to Mumbai")["kind"],"profile_conflict")
        self.assertEqual(self.say("set budget to 10")["kind"],"profile_conflict")
        self.assertEqual(self.get("profile")["profile"]["budget"],500)
        self.assertEqual(self.get("cart"),before)
        self.say("update my preferences to non veg")
        self.assertEqual(self.get("cart")["total"],before["total"])
        self.say("yes")
        self.assertFalse(self.get("orders"))
        self.say("clear cart")
        self.assertEqual(self.say("update my preferences to vegan")["kind"],"profile")
        self.assertFalse(self.get("cart")["items"])
        self.say("change my city to Mumbai")
        self.assertEqual(self.get("profile")["profile"]["city"],"Mumbai")

    def test_replace_fails_atomically_and_paginate(self):
        before=self.post("cart",dish_id="D0001")
        self.post("cart",422,mode="replace_cart",dish_id="D0002")
        self.post("cart",409,mode="replace_cart",dish_id="D0002",expected_revision=before["revision"],max_total=1)
        self.assertEqual(self.get("cart"),before)
        self.say("clear cart")
        first=self.say("Show me the options")["options"]
        second=self.say("more options")["options"]
        self.assertFalse({x["id"] for x in first}.intersection(x["id"] for x in second))
        self.assertTrue(self.say("cheapest first")["options"])
        self.assertFalse(self.get("cart")["items"])

    def test_spoken_breakfast_and_noisy_branch_names(self):
        self.headers=token(self.client,diet="veg",budget=500)
        baseline=self.say("add fruit custard")["cart"]
        self.assertIn("Hi!", self.voice("hello")["text"])
        meals=self.voice("yeah I would like to have a breakfast")
        self.assertEqual(meals["kind"],"options")
        self.assertTrue(all(catalog.BREAKFAST.intersection(o["name"].lower().split()) for o in meals["options"]))
        shops=self.voice("yeah okay bro other restaurants and add break upon")
        self.assertIn("R001",[r["id"] for r in shops["restaurants"]])
        self.assertNotIn(baseline["restaurant"]["id"],[r["id"] for r in shops["restaurants"]])
        self.assertIn("restaurant",self.voice("pardon me")["text"])
        for name in ("chat have one","chat up 1","chaat hub"):
            menu=self.voice(name)
            self.assertIn("Chaat Hub 1",menu["text"])
            self.assertTrue(all(d["restaurant_id"]=="R001" for d in menu["options"]))
        self.assertEqual(self.voice("no mind")["kind"],"kept")
        self.assertIn("Clear cart",self.voice("delete my card")["suggestions"])
        self.assertEqual(self.get("cart"),baseline)
        self.assertEqual(self.voice("add dosa to my card")["kind"],"switch")
        for phrase, amount in [("make it to","544"),("make it for","1,088"),("make it 5","1,360")]:
            warning=self.voice(phrase)
            self.assertIn("Dosa",warning["text"])
            self.assertIn(amount,warning["text"])
        self.assertIn("Set my budget to ₹1360",self.voice("problem you could exceed")["suggestions"])
        self.assertEqual(self.get("profile")["profile"]["budget"],500)
        self.assertEqual(self.get("cart"),baseline)
        self.assertFalse(self.get("orders"))

    def test_quantity_followups_and_explicit_cap(self):
        self.headers=token(self.client,diet="veg",budget=500)
        self.voice("add dosa to my card")
        self.assertEqual(self.voice("make it to")["kind"],"blocked")
        self.assertIn("₹1,088",self.voice("make it for")["text"])
        self.assertIn("₹1,360",self.voice("five")["text"])
        self.assertIn("₹1,360",self.voice("no problem you can exceed")["text"])
        self.assertEqual(self.get("profile")["profile"]["budget"],500)
        reply=self.voice("set my budget to 1500")
        self.assertIn("Make it 5",reply["suggestions"])
        self.assertEqual(self.get("cart")["items"][0]["quantity"],1)
        self.assertEqual(self.voice("make it to")["kind"],"clarify")
        self.assertEqual(self.get("cart")["items"][0]["quantity"],1)
        self.assertEqual(self.voice("two")["cart"]["items"][0]["quantity"],2)
        self.assertFalse(self.get("orders"))

    def test_fuzzy_discovery_keeps_constraints_and_confirmation(self):
        self.headers=token(self.client,diet="veg",budget=500,allergens=["peanut"])
        for raw in ["frut custerd","dossa","show me masla dos","idly","masala"]:
            result=self.voice(raw)
            self.assertEqual(result["kind"],"options",raw)
            for dish in result["options"]:
                self.assertEqual(dish["veg_type"],"veg")
                self.assertNotIn("peanut",dish["allergens"])
                self.assertLessEqual(dish["price"],500)
            self.assertFalse(self.get("cart")["items"])
        self.assertEqual(self.voice("no peanuts and no sesame")["kind"],"blocked")
        self.assertFalse(self.get("cart")["items"])
        self.assertEqual(self.voice("show me fruit")["kind"],"options")
        self.assertIn("Fruit Custard",self.voice("custard please")["text"])
        self.voice("conform order")
        self.voice("confirm order")
        self.assertFalse(self.get("orders"))

    def test_retry_keeps_context_and_protects_edits(self):
        opts=self.say("show options")["options"]
        follow=self.say("come again please")
        self.assertIn(opts[0]["name"],follow["text"])
        chosen=self.say("option two")
        self.assertEqual(chosen["cart"]["items"][0]["id"],opts[1]["id"])
        self.assertIn("Review cart", self.say("something unclear")["suggestions"])
        self.say("delete my credit card")
        self.assertEqual(self.get("cart"),chosen["cart"])
        self.say("clear cart")
        self.assertFalse(self.get("cart")["items"])

    def test_spoken_confirmation(self):
        self.assertEqual(self.voice("Order a dosa")["kind"],"preview")
        first=self.voice("Yes, please.")
        self.assertEqual(first["kind"],"voice_check")
        self.assertTrue(first["second"])
        self.assertFalse(self.get("orders"))
        self.assertEqual(self.voice("Yes, place the order.")["kind"],"placed")
        self.voice("Confirm order.")
        self.assertEqual(len(self.get("orders")),1)

    def test_spoken_high_value_confirmation(self):
        self.assertEqual(self.voice("Order 10 masala dosas")["kind"],"preview")
        self.assertEqual(self.voice("Confirm order")["kind"],"reconfirm")
        self.assertFalse(self.get("orders"))
        self.assertEqual(self.voice("Confirm total")["kind"],"placed")
        self.assertEqual(len(self.get("orders")),1)

    def test_voice_first_explicit_confirmation_does_not_place(self):
        self.assertEqual(self.voice("Order a dosa")["kind"],"preview")
        self.assertEqual(self.voice("Confirm order")["kind"],"voice_check")
        self.assertFalse(self.get("orders"))
        self.assertEqual(self.voice("confirm order")["kind"],"placed")
        self.assertEqual(len(self.get("orders")),1)

    def test_voice_no_or_edit_invalidates_first_confirmation(self):
        self.voice("Order a dosa")
        self.voice("yes")
        self.assertEqual(self.voice("Not now")["kind"],"declined")
        self.voice("confirm total")
        self.assertFalse(self.get("orders"))
        self.voice("review order")
        self.voice("yes")
        self.voice("make it two")
        self.voice("yes")
        self.assertFalse(self.get("orders"))
        self.assertEqual(self.voice("yes")["kind"],"placed")

    def test_voice_started_order_can_finish_using_button(self):
        self.assertTrue(self.voice("Order a dosa")["voice_checkout"])
        self.assertEqual(self.say("yes")["kind"],"voice_check")
        self.assertFalse(self.get("orders"))
        self.assertEqual(self.say("yes")["kind"],"placed")

    def test_voice_stale_preview_needs_new_review(self):
        first=self.voice("Order a dosa")["cart"]
        self.voice("yes")
        self.post("cart",dish_id=first["items"][0]["id"],quantity=2,mode="set",expected_revision=first["revision"])
        self.assertEqual(self.voice("yes")["kind"],"clarify")
        self.assertFalse(self.get("orders"))

    def test_voice_expiry_and_ambiguous_approval(self):
        self.voice("Order a dosa")
        self.assertEqual(self.voice("Okay, yes")["kind"],"voice_check")
        self.assertFalse(self.get("orders"))
        time.sleep(2.1)
        self.assertEqual(self.voice("yes")["kind"],"clarify")
        self.assertFalse(self.get("orders"))
        self.voice("Review order")
        self.assertEqual(self.voice("yes")["kind"],"voice_check")
        self.voice("yes, but don't place the order")
        self.voice("confirm total")
        self.assertFalse(self.get("orders"))

    def test_guest_cookie_only_and_private_progress(self):
        with httpx.Client(base_url=self.client.base_url, trust_env=False) as client:
            guest = client.post("/api/auth/guest")
            self.assertEqual(guest.json(), {"ok": True})
            self.assertIn("HttpOnly", guest.headers["set-cookie"])
            stream = client.post("/api/chat",headers={"X-Debug":"true"},json={"message":"A dosa please"})
            self.assertIn("event: progress", stream.text)
            self.assertIn("Reviewing your total", stream.text)
            for key in ["add_to_cart", "preview_order", "expected_revision", "confirmation_id",
                        "view_cart", "search_restaurants", "get_menu", "args", guest.cookies["twiggy"]]:
                self.assertNotIn(key,stream.text)

    def test_voice_hyderabad_no_accidental_repeat(self):
        self.headers=token(self.client,diet="veg",budget=500)
        first=self.voice("show me the restaurant")
        self.assertEqual(first["kind"],"restaurants")
        second=self.voice("more option")
        third=self.voice("aur option")
        ids=[r["id"] for group in (first,second,third) for r in group["restaurants"][:3]]
        self.assertEqual(len(set(ids)),9)
        value=self.voice("value")["restaurants"]
        self.assertEqual(value[0]["min_price"],min(x["min_price"] for x in first["restaurants"]))
        self.assertIn("amount",self.voice("update my budget value")["text"])
        self.assertEqual(self.voice("1000")["settings"]["budget"],1000)
        self.assertEqual(self.voice("make budget value 1,000")["settings"]["budget"],1000)
        self.assertEqual(self.voice("change it to non veg biryani")["kind"],"diet_prompt")
        self.voice("change preference to non vegetarian")
        self.voice("change city to Hyderabad")
        self.assertEqual(self.voice("add chicken biryani")["cart"]["total"],286)
        self.voice("haunted from different restaurant")
        menu=self.voice("Biryani hub")["options"]
        self.assertEqual(menu[2]["restaurant_id"],"R070")
        self.assertTrue(self.voice("number 3")["can_compare"])
        chosen=self.voice("replace card")["cart"]
        self.assertEqual(chosen["total"],270)
        self.assertEqual(chosen["items"][0]["id"],menu[2]["id"])
        for phrase in ["yeah I wanted from Biryani hub","I want it from Biryani hub"]:
            result=self.voice(phrase)
            self.assertTrue(all(d["restaurant_id"]=="R070" for d in result["options"]))
            self.assertEqual(self.get("cart"),chosen)
        for phrase in ["at place the order","continue ordering","the order place the order","review caught"]:
            self.assertEqual(self.voice(phrase)["kind"],"preview")
        self.assertEqual(self.voice("and city to a Bengaluru")["kind"],"profile_conflict")
        self.assertEqual(self.get("cart"),chosen)
        self.assertFalse(self.get("orders"))

    def test_source_is_not_an_add(self):
        self.headers=token(self.client,city="Hyderabad",diet="nonveg",budget=1000)
        before=self.voice("add chicken biryani")["cart"]
        for phrase in ["I want it from Biryani Hub","yeah I wanted from Biryani Hub",
                       "add chicken biryani from Biryani Hub","add chicken from Biryani Zzz"]:
            self.voice(phrase)
            self.assertEqual(self.get("cart"),before)
        self.assertFalse(self.get("orders"))

    def test_two_carts_only_selected_one_can_checkout(self):
        self.headers=token(self.client,city="Hyderabad",diet="nonveg",budget=1000)
        initial=self.say("add chicken biryani")["cart"]
        self.say("Biryani Hub")
        self.say("number 3")
        first=self.voice("Keep both carts")["cart"]
        self.assertEqual(first["saved"]["items"],initial["items"])
        self.assertEqual(first["total"],270)
        self.assertEqual(first["saved"]["total"],286)
        other_uid=token(self.client,city="Hyderabad",diet="nonveg",budget=1000)
        self.assertIsNone(self.get("cart",headers=other_uid)["saved"])
        old=self.post("orders/preview")["confirmation_id"]
        dish=initial["items"][0]["id"]
        self.post("cart",409,dish_id=dish,mode="set_saved",quantity=5,expected_revision=first["revision"])
        self.assertEqual(self.get("cart"),first)
        edited=self.post("cart",dish_id=dish,mode="set_saved",quantity=2,expected_revision=first["revision"])
        self.assertEqual(edited["saved"]["total"],572)
        self.assertEqual(edited["total"],270)
        self.post("orders",409,confirmation_id=old)
        self.post("cart",409,dish_id="",mode="activate_saved",expected_revision=first["revision"])
        self.assertEqual(self.say("set budget to 500")["kind"],"profile_conflict")
        self.assertEqual(self.say("make it two")["cart"]["total"],540)
        self.assertIn("₹572",self.say("compare carts")["text"])
        active=self.voice("switch carts")["cart"]
        self.assertEqual(active["total"],572)
        self.assertEqual(active["saved"]["total"],540)
        self.assertFalse(self.get("orders"))
        self.assertEqual(self.voice("confirm order")["kind"],"voice_check")
        order=self.voice("confirm total")["order"]
        self.assertEqual(order["total"],572)
        self.assertNotIn("saved",order)
        self.assertEqual(self.get("cart")["saved"]["total"],540)
        self.assertEqual(self.get("cart")["budget"],1000)
        self.assertEqual(self.voice("switch carts")["cart"]["total"],540)
        self.assertEqual(len(self.get("orders")),1)

    def test_safe_alternatives_and_portion_counts(self):
        for city,food,budget,quantity in (("Pune","order 10 paneer biryanis",400,2),
                                           ("Delhi","chicken biryani for two",800,2)):
            self.headers=token(self.client,city=city,diet="veg" if city=="Pune" else "nonveg",budget=budget)
            result=self.say(food)
            self.assertIn("different dishes",result["text"])
            self.assertEqual(result["portions"],quantity)
            self.assertTrue(result["options"])
            self.assertTrue(all(d["price"]*quantity<=budget for d in result["options"]))
            self.assertFalse(self.get("cart")["items"])
            self.assertEqual(self.say("option 1")["cart"]["items"][0]["quantity"],quantity)
            self.assertFalse(self.get("orders"))
