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
