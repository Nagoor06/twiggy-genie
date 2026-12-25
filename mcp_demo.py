"""Run the official MCP SDK client against a local or HTTPS deployment."""
import argparse
import asyncio
from urllib.parse import urlsplit

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def demo(base, checkout):
    parsed = urlsplit(base)
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Use HTTPS for remote endpoints.")
    local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    async with httpx.AsyncClient(timeout=20 if local else 120, trust_env=not local) as http:
        health = await http.get(base + "/health")
        health.raise_for_status()
        if health.json().get("status") != "ok":
            raise RuntimeError("Health check failed")
        response = await http.post(base + "/api/eval/token", json={
            "diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500,
        })
        response.raise_for_status()
        http.headers["Authorization"] = "Bearer " + response.json()["token"]
        async with streamable_http_client(base + "/mcp", http_client=http) as (rx, tx, _):
            async with ClientSession(rx, tx) as mcp:
                await mcp.initialize()
                tools = (await mcp.list_tools()).tools
                print("Discovered", ", ".join(t.name for t in tools))
                if len(tools) != 8 or not all(t.inputSchema and t.outputSchema for t in tools):
                    raise RuntimeError("Unexpected tools or missing schemas")

                async def call(name, **kwargs):
                    result = await mcp.call_tool(name, kwargs)
                    if result.isError:
                        raise RuntimeError(result.content[0].text)
                    print("✓", name)
                    return result.structuredContent

                found = await call("search_restaurants", min_spice=4, max_price=299, max_eta_minutes=30)
                r = found["restaurants"][0]
                dish = r["matches"][0]
                menu = await call("get_menu", restaurant_id=r["id"])
                assert any(d["id"] == dish["id"] for d in menu["dishes"])
                await call("add_to_cart", dish_id=dish["id"], max_total=299, max_eta_minutes=30)
                await call("view_cart")
                preview = await call("preview_order")
                print(f"1 × {dish['name']} from {r['name']}, ₹{preview['total']}, "
                      f"{preview['eta_minutes']} minutes to {preview['address']}, {preview['city']}")
                if not checkout or input("Place this simulated order? Type yes to proceed. ").strip().lower() != "yes":
                    print("Stopped at preview. No order placed.")
                    return
                order = await call("place_order", confirmation_id=preview["confirmation_id"])
                tracked = await call("track_order", order_id=order["order_id"])
                print(tracked["order_id"], tracked["status"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--checkout", action="store_true", help="Ask for consent to place a simulated order")
    args = parser.parse_args()
    asyncio.run(demo(args.base.rstrip("/"), args.checkout))
