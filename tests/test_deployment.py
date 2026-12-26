"""Exercise the public-host path over HTTP without contacting any external host."""
import unittest

from .runtime import running


class DeploymentTest(unittest.TestCase):
    def test_host_cookie_and_remote_mcp(self):
        host = "twiggy-example.onrender.com"
        headers = {"host": host, "origin": "https://" + host}
        with running(RENDER_EXTERNAL_HOSTNAME=host, TWIGGY_SECURE="1", TWIGGY_HOSTS="") as client:
            self.assertEqual(client.get("/health", headers=headers).json(), {"status": "ok"})
            self.assertEqual(client.get("/health", headers={"host": "unrelated.onrender.com"}).status_code, 400)
            self.assertEqual(client.get("/", headers=headers).status_code, 200)
            profile = client.post("/api/auth/guest", headers=headers, json={})
            self.assertEqual(profile.status_code, 200)
            self.assertIn("secure", profile.headers["set-cookie"].lower())
            self.assertEqual(profile.json(), {"ok": True})
            issued = client.post("/api/eval/token", headers=headers, json={})
            auth = {**headers, "authorization": "Bearer " + issued.json()["token"]}
            init = client.post("/mcp", headers={**auth, "accept": "application/json, text/event-stream"},
                               json={"jsonrpc": "2.0", "method": "initialize", "id": 1,
                                     "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                "clientInfo": {"name": "hosting-test", "version": "1"}}})
            self.assertEqual(init.status_code, 200)
            self.assertIn("tools", init.json()["result"]["capabilities"])
            response = client.post("/api/chat", headers=auth, json={"message": "Something spicy under ₹300"})
            self.assertIn("event: done", response.text)
            self.assertIn("Reviewing your total", response.text)
            self.assertNotIn("preview_order", response.text)
            self.assertEqual(client.get("/api/orders", headers=auth).json(), [])

    def test_health_shell_and_expired_session(self):
        with running() as client:
            for path in ["/", "/health", "/favicon.ico"]:
                self.assertEqual(client.head(path).status_code,200)
            self.assertEqual(client.get("/favicon.ico").status_code,200)
            self.assertEqual(client.get("/api/no-such-path").status_code,404)
            self.assertEqual(client.get("/api/session").json(),{"active":False})
            self.assertEqual(client.get("/api/restaurants").status_code,401)
            self.assertEqual(client.get("/api/restaurants/R001/menu").status_code,401)
            self.assertEqual(client.post("/mcp",json={}).status_code,401)
            settings={"profile":{"city":"Hyderabad","budget":430,"diet":"veg","allergens":["peanut"]}}
            self.assertEqual(client.post("/api/auth/guest",json=settings).json(),{"ok":True})
            info=client.get("/api/session")
            self.assertIn("no-store",info.headers["cache-control"])
            self.assertTrue(info.json()["active"])
            self.assertNotIn("token",info.text)
            self.assertEqual(info.json()["account"]["profile"]["allergens"],["peanut"])
            self.assertEqual(info.json()["cart"]["budget"],430)
            self.assertEqual(client.post("/api/auth/logout").status_code,200)
            self.assertEqual(client.get("/api/session").json(),{"active":False})
            self.assertEqual(client.get("/api/cart").status_code,401)

    def test_listed_menus_in_all_cities(self):
        from app.catalog import CENTRES, DISHES, RESTAURANTS
        from .runtime import token
        with running() as client:
            opened=set()
            for city in CENTRES:
                auth=token(client,city=city,diet="nonveg",budget=2000)
                rows=client.get("/api/restaurants?limit=50",headers=auth).json()["restaurants"]
                self.assertEqual({r["id"] for r in rows},{r.id for r in RESTAURANTS.values()
                                                          if r.city==city and r.is_open})
                for r in rows:
                    path="/api/restaurants/"+r["id"]+"/menu"
                    result=client.get(path,headers=auth)
                    self.assertEqual(result.status_code,200,path)
                    menu=result.json()
                    self.assertEqual(menu["restaurant"]["id"],r["id"])
                    self.assertTrue(menu["restaurant"]["is_open"])
                    self.assertNotIn("description",menu["restaurant"])
                    self.assertEqual(len(menu["dishes"]),25)
                    self.assertEqual(r["min_price"],min(d["price"] for d in menu["dishes"]))
                    self.assertEqual(r["eta_minutes"],min(d["eta_minutes"] for d in menu["dishes"]))
                    for dish in menu["dishes"]:
                        self.assertEqual(DISHES[dish["id"]].restaurant_id,r["id"])
                        self.assertEqual(dish["eta_minutes"],dish["prep_minutes"]+r["travel_minutes"])
                    opened.add(r["id"])
            self.assertEqual(len(opened),sum(1 for r in RESTAURANTS.values() if r.is_open))
