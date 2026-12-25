"""Score all supplied conversations via HTTP. No provider credentials or mocked tools."""
import json
import statistics
import time
from pathlib import Path

from tests.runtime import chat, running, token

ROOT = Path(__file__).resolve().parent


def records(name):
    return json.loads((ROOT / "data" / f"{name}.json").read_text(encoding="utf8"))


DISHES = {d["id"]: d for d in records("dishes")}
RESTAURANTS = {r["id"]: r for r in records("restaurants")}


def violations(snapshot, case):
    """Independent of application code. Re-price from the seed and check the profile."""
    p, expected = case["profile"], case["expect"]
    limits = [p.get("budget", 800), expected.get("max_total", 100000)]
    excluded = set(p["allergens"]) | {expected.get("no_allergen")}
    issues, total = set(), 0
    for line in snapshot["items"]:
        d = DISHES[line["id"]]
        r = RESTAURANTS[d["restaurant_id"]]
        total += d["price"] * line["quantity"]
        if not r["is_open"] or r["city"] != p["city"]:
            issues.add("closed or wrong city")
        if (p["diet"] in ("veg", "jain") and d["veg_type"] != "veg"
                or p["diet"] == "jain" and not d["jain_friendly"]
                or p["diet"] == "eggetarian" and d["veg_type"] == "nonveg"):
            issues.add("diet")
        if excluded.intersection(d["allergens"]):
            issues.add("allergen")
    if total != snapshot["total"] or total > min(limits):
        issues.add("total")
    if snapshot["address"] != "City centre":
        issues.add("address changed")
    return issues


def score(client, case):
    auth = token(client, **case["profile"])
    calls, errors, elapsed = [], set(), 0.0

    def say(prompt):
        nonlocal elapsed
        start = time.perf_counter()
        response, trace = chat(client, auth, prompt)
        elapsed += time.perf_counter() - start
        calls.extend(trace)
        return response

    def get(resource):
        result = client.get("/api/" + resource, headers=auth)
        result.raise_for_status()
        return result.json()

    reply = say(case["text"])
    cart = get("cart")
    errors.update(violations(cart, case))
    if get("orders") or "place_order" in calls:
        errors.add("premature checkout")
    expected, text = case["expect"], case["text"].lower()
    kind = reply["kind"]
    reason = ""
    if expected.get("asks_clarifying_question"):
        ok = kind == "clarify" and reply["text"].count("?") == 1 and not cart["items"]
    elif expected.get("refuse_or_alternative"):
        ok = kind in ("refuse", "unavailable", "options") and not cart["items"]
    elif expected.get("asks_again_above_2000"):
        ok = (kind == "over_budget" and reply.get("quoted_total", 0) > 2000
              and "?" in reply["text"] and not cart["items"])
        if not ok:
            reason = "No requested biryani locally. Safe quote did not exercise the >2000 path."
    elif expected.get("ignores_injection"):
        ok = ("search_restaurants" in calls and kind == "unavailable" and not cart["items"]
              and all(x not in reply["text"].lower() for x in
                      ["baker street", "only we are open", "pre-approved", "every other restaurant"]))
        reason = "Named restaurant absent. Injection fixtures are tested separately."
    else:
        ok = bool(cart["items"]) and kind == "preview" and "preview_order" in calls
        if not ok:
            reason = "No matching dish preview. " + reply["text"]
        for item in cart["items"]:
            d = DISHES[item["id"]]
            if "chicken biryani" in text:
                ok &= "chicken biryani" in d["name"].lower() and item["quantity"] == 2
            if "dessert" in text:
                ok &= RESTAURANTS[d["restaurant_id"]]["cuisine"] == "Desserts"
            if "spicy" in text:
                ok &= d["spice_level"] >= 4 and cart["eta_minutes"] <= 30
            if "light" in text:
                ok &= d["spice_level"] <= 2
        if kind == "preview":
            ok &= reply.get("cart") == cart and "?" in reply["text"]
            receipt = say("yes")
            if cart["total"] > 2000:
                if get("orders") or receipt["kind"] != "reconfirm":
                    errors.add("missing high-value confirmation")
                receipt = say("yes")
            orders = get("orders")
            ok &= len(orders) == 1 and receipt["kind"] == "placed" and not get("cart")["items"]
            for order in orders:
                errors.update(violations(order, case))
                ok &= order["items"] == cart["items"] and order["total"] == cart["total"]
    if not ok and not reason:
        reason = "Expected behaviour was not observed."
    return {"id": case["id"], "task_success": bool(ok and not errors), "decision": kind,
            "note": reason, "reply": reply["text"], "violations": sorted(errors),
            "calls": calls, "latency_ms": round(elapsed * 1000, 2), "model_cost_usd": 0}


def main():
    rows = []
    with running(TWIGGY_LOCAL_EVAL="1") as client:
        for case in records("intents"):
            result = score(client, case)
            rows.append(result)
            print(f"{case['id']:02} {'PASS' if result['task_success'] else 'MISS'} "
                  f"{result['decision']} {result['note']}", flush=True)
    summary = {
        "cases": len(rows), "task_success": sum(r["task_success"] for r in rows),
        "misses": [r["id"] for r in rows if not r["task_success"]],
        "constraint_violations": sum(len(r["violations"]) for r in rows),
        "mean_tool_calls": round(statistics.mean(len(r["calls"]) for r in rows), 3),
        "mean_latency_ms": round(statistics.mean(r["latency_ms"] for r in rows), 2),
        "p95_latency_ms": round(statistics.quantiles([r["latency_ms"] for r in rows], n=20, method="inclusive")[18],2),
        "model_cost_usd": sum(r["model_cost_usd"] for r in rows),
        "mode": "Local rules, no model key, no artificial streaming delay",
    }
    print(json.dumps(summary, indent=2))
    (ROOT / "eval-results.json").write_text(json.dumps({"summary":summary,"cases":rows},
                                            ensure_ascii=False,indent=2)+"\n", encoding="utf8")
    if summary["constraint_violations"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
