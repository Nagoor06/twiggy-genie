# Twiggy Genie

Order from a seeded food catalogue through an MCP client or a streaming web chat. The same Python commerce functions enforce profile restrictions, cart ownership, prices, opening status and confirmation on both paths.

**Stack** · FastAPI, SQLite, official MCP Python SDK, browser JavaScript, server-sent events. Python 3.12 is the tested interpreter. Local mode requires no model key.

## [Open Twiggy Genie on GitHub Pages](https://nagoor06.github.io/twiggy-genie/)

Tap **Talk to Genie** and wait for **Listening**. Try “show restaurants”, “second”, “something cheaper”, then “the first one”. Say “repeat that” to hear the review again or “no” to leave the cart without placing an order.

The [browser build](index.html) uses the same conversation state machine, menu, SQLite cart and simulated checkout as the server. The first visit downloads Pyodide from jsDelivr. Each tab has its own temporary guest session. Reloading clears the entire session. Use sample details. There is no payment, real delivery, remote account or MCP endpoint on Pages.

For a quick local preview, run `python -m http.server 8080 --bind 127.0.0.1` from the repository root and open [the demo](http://127.0.0.1:8080/). For the complete FastAPI service with account sign-in and MCP, [run the server](#run-locally).

No sign-up is required. Use **Restaurants** to browse open restaurants in your chosen city, filter by cuisine or search by name. Filter for vegetarian food, ₹300 or less, 4+ stars or delivery in 30 minutes. Sort by rating, fastest available delivery or lowest starting price. Open a restaurant, search within its menu and choose a variant to compare price, ETA, spice and allergen labels before adding it. Use **Add +** and the quantity buttons to shop without leaving the menu. When you select a different restaurant, you can keep two carts or replace the active one. Open your cart and choose **Review order** to continue in Chat. Each menu shows dishes allowed by your saved diet, allergen exclusions and budget. The ETA on a restaurant card is for its quickest eligible dish. Restaurant and dish ratings come directly from the original JSON. These are simulated restaurants. Each branch has a cover design with its initials and branch number. The illustrations represent cuisines and are shared across branches.

Try **Talk to Genie** or type “Update my preferences to non-vegetarian” and then “Show me the options”. The first updates your diet without adding food. The second shows numbered choices across restaurants. Try “More options”, “Cheapest first”, “the second one” or “Show me available restaurants”. After a restaurant list, “open the second restaurant” shows dishes. Say “keep cart” to decline a switch. “Replace cart” changes the basket only. A fresh checkout confirmation is still necessary.

### Follow-ups in chat and voice

Try **Surprise me** three times or tap **Another pick**. Genie remembers dish names across restaurants and portion sizes in this conversation. The first pick can start a cart. Further picks leave the cart unchanged until you select one. Genie rotates through eligible choices and tells you when it has no different pick to offer.

“Clear the cart” empties the active food cart. If speech recognition returns “Clear the cut” or “Delete the card”, Genie checks what you meant. Reply “yes” or “no”. After that question, a second spoken “Clear card” also confirms the active cart for up to 45 seconds. A new cart revision cancels that confirmation. With an empty cart, try “Quantity”, “Make it three”, then a dish name.

“Hyderabad and make non-vegetarian” updates the city and diet together. Genie checks a city it heard unclearly. If switching would discard food, choose **Clear and switch** within a minute to empty both carts and change preferences, or **Keep cart** to cancel.

### Compare two restaurant carts

Use Hyderabad, non-vegetarian and ₹1,000. Say “Add chicken biryani”, “I want it from Biryani Hub”, “number three” and “keep both carts”. Open the cart to edit quantities at either restaurant. “Compare carts” gives both prices and ETAs. “Switch carts” changes which one is active and shows a new preview. Confirm only the order you want. The other cart stays saved until you switch back, remove the items or reset preferences.

The budget is a limit per order. A ₹286 basket has ₹714 of room under a ₹1,000 limit. Placing it leaves the same ₹1,000 limit available for the next order. There is no payment balance.

Choose **Spicy & bold** and open **How Genie helped** to see a short summary of the menu and cart checks. Select **Not now** and open Orders to check that nothing was placed. Use synthetic details only. Reloading the browser demo starts a new session.

### Publish the browser demo

Use **Settings → Pages → Deploy from a branch** and publish the root of `gh-pages`. The static build contains `index.html`, `pages/`, the browser assets, the Python modules listed in `pages/worker.js` and the restaurant and dish JSON files. The worker handles eligible menus, conversation and orders in memory. It never calls a separate hosted API. A new release must update the deployment branch.

The standard Python suite also runs the Pages adapter directly. It tests all four shortcuts, biryani and snack searches for every city and diet. A search can legitimately return no eligible dishes. For example, Hyderabad has no open dessert restaurant in this dataset. “Show options” keeps the dessert price cap for alternatives. A new dish search restores the previous budget if the cart did not change during the search. General spending limits and dietary exclusions still apply.

With Playwright and Chromium installed, run `python -m tests.pages_check`. This exercises the app under a repository subpath and checks that no server requests escape the demo. It loads the pinned runtime over HTTPS. For an offline test, set `PYODIDE_CACHE` to the directory containing the same Pyodide distribution and wheels.

### Earlier server demo

The [previous server snapshot](https://twiggy-genie-nagoor06.onrender.com/) is separate from the GitHub Pages demo and may run older dialogue code. It uses temporary storage. Its [API docs](https://twiggy-genie-nagoor06.onrender.com/docs) and `/mcp` endpoint require a running server. Use the local server below to test the latest MCP version.

## Run locally

From this directory with Python 3.12 installed, create a virtual environment and install the pinned direct dependencies.

```bash
python -m venv .venv
# macOS or Linux
source .venv/bin/activate
# Windows PowerShell users can instead run .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open [Genie](http://127.0.0.1:8000), [REST docs](http://127.0.0.1:8000/docs) or [health](http://127.0.0.1:8000/health). In a second terminal with the same virtual environment active, run `python mcp_demo.py` for a real Streamable HTTP client session. Add `--checkout` to ask for explicit consent before placing the simulated order.

A browser guest starts in Bengaluru with a vegetarian diet, no saved exclusions and ₹500. Click the location or Edit to set address, coordinates, diet, allergens and budget. The account button opens sign-up and login. Create an account before testing order history across sign-ins. A guest session is separate from a registered account. Each session lasts 24 hours.

Try these prompts in separate carts.

- “Order something spicy under ₹300 in 30 minutes, no peanuts, I’m vegetarian.”
- “Mujhe kuch teekha chahiye 300 ke andar, bina peanuts.”
- “Show me options” followed by “the second one”.
- “Chilli paneer”, “make it two”, “swap the paneer for something less spicy”. Set the budget to ₹1,000 first.
- “My usual” after a single-dish order. “Track my order” and “cancel my order” work against the latest order.

## Matching conversational requests

Typed messages and final voice transcripts go through one [conversation state machine](app/conversation.py). Try “show restaurants”, “second”, “only under 450”, “the first one”, “change quantity” and “two”. The number first selects a restaurant, then selects a dish, then sets a quantity. “That one” needs a single visible choice. “More restaurants” advances the current results. At the end of the list Genie keeps the last choices available.

Genie uses the open question, visible results and cart revision to interpret follow-ups. It can ask for clarification. Local intent recognition uses the conversation state, with optional model hints for search only. Surprise picks vary among highly ranked dishes.

Both typed and spoken input accept incomplete dish names and restaurant branches. Try “Show me breakfast”, “other restaurants”, “Chaat Hub one” and “idly”. Menu search uses the seed vocabulary, partial word matches and common phonetic variants. Multiple or uncertain matches produce numbered options. If Genie misses the next phrase, try the number or a word from the dish. It keeps the last list during clarification.

“Make it to” and “make it for” can be misheard quantities. Genie quotes two or four portions and checks the total. A quote alone cannot raise the cap or place an order. Say “set my budget to 600” to change the limit explicitly. “No mind” drops the pending request. “Delete my card” prompts for clarification before clearing a food cart.

## Hands-free ordering

Tap the microphone once and allow access. Speak when you see **Listening**. By default Genie stops recognition before reading a reply and starts a new recognizer when the speaker has settled. It continues hands-free. **Read aloud** toggles spoken replies.

To talk over ordinary replies, say “enable interruptions” while listening. Say “disable interruptions” to switch back. Interruptions are off during checkout. If Genie detects feedback, it waits for the end of each reply. Each new voice session starts with interruptions off.

After reviewing an order, say **yes** or **confirm order**. Genie asks for a final confirmation including the amount. Say **yes** or **confirm total** to submit. Both ordinary and high-value voice orders require two separate affirmative turns. “Yes, continue” can advance the first voice check only. “Repeat that” and “how much” repeat the current review without approving it or extending its expiry. Corrections, refusal or a changed or expired cart invalidate checkout approval. Buttons and typed replies remain available; typed orders below ₹2,000 retain one confirmation.

To end the session, tap **End**, tap the mic while listening, or say **stop listening**. Switching tabs, typing, opening a dialog or 90 seconds of inactivity ends listening. Browser speech recognition requires support and microphone permission over HTTPS or localhost. A browser may process audio using its own online speech service. Twiggy receives text and never uploads audio itself. Use the keyboard if voice input is unavailable.

Replies and order updates stream over SSE. Open **How Genie helped** for customer-facing steps. Tool arguments and raw tool identifiers stay out of the deployed chat stream. Browser sign-in, guest creation and registration set HttpOnly cookies without returning the session token in JSON. External MCP clients use the separate evaluation endpoint below. REST and MCP endpoints remain accessible as documented, and network requests are inspectable by the browser user.

## Get a fresh evaluation token

```bash
curl -sS -X POST http://127.0.0.1:8000/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

Windows PowerShell can use the following equivalent.

```powershell
$profile = @{diet='veg'; allergens=@('peanut'); city='Bengaluru'; budget=500} | ConvertTo-Json
$token = (Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/api/eval/token' -ContentType 'application/json' -Body $profile).token
```

Each request returns `{"token":"..."}` for a fresh, independent user. Valid diets are `veg`, `jain`, `eggetarian` and `nonveg`. Omitted budgets default to ₹800 for evaluation profiles. Choose Bengaluru, Mumbai, Delhi, Hyderabad, Chennai or Pune. Optional `address`, `lat` and `lng` specify delivery. Include both coordinates together, or the app uses the selected city centre.

## Connect an MCP host

Use Streamable HTTP at `http://127.0.0.1:8000/mcp` with a custom HTTP header `Authorization: Bearer <token>`. In MCP Inspector select Streamable HTTP, set the URL and header, connect and list tools. The included SDK demo is the client used for local verification. For a remote deployment replace the origin with the public HTTPS origin and mint the token on that same server. Hosts must support custom bearer headers. OAuth discovery is outside this build.

| Tool | Example input | Result |
| --- | --- | --- |
| search_restaurants | `{"dish_query":"dosa","veg_only":true,"max_price":350,"min_rating":4,"max_eta_minutes":35}` | Open restaurants, matching dishes, price and ETA |
| get_menu | `{"restaurant_id":"R001"}` | Restaurant metadata and dietary-compatible dishes |
| add_to_cart | `{"dish_id":"D0001","quantity":1}` | Repriced cart with a new revision |
| view_cart | `{}` | Current user's cart and delivery estimate |
| preview_order | `{}` | Snapshot, confirmation_id, expiry timestamp and high-value flag |
| place_order | `{"confirmation_id":"<from preview>"}` | PLACED with order_id, or RECONFIRM_REQUIRED |
| track_order | `{"order_id":"<from placement>"}` | Status and order snapshot |
| cancel_order | `{"order_id":"<from placement>"}` | CANCELLED before preparation, otherwise an error |

Always show the preview and wait for a new explicit yes before calling place_order. For totals above ₹2,000 the first call returns a rotated ID and creates no order. Ask again and only then send `{"confirmation_id":"<rotated ID>","confirm_high_value":true}`. Expiry, replay, another user's ID, a newer preview or a changed cart prevent checkout. A third-party assistant is responsible for collecting actual user consent.

Search accepts query for names or IDs, dish_query for required dish words, cuisine, city, breakfast, snack, sort_by (rating, price or eta), veg_only, nonveg_only, diet, exclude_allergens, min_rating, min_price, max_price, min_spice, max_spice, max_eta_minutes and limit. Results include up to five matches per restaurant. Search prices are per portion. Use add_to_cart with max_total, max_eta_minutes and exclude_allergens for request-specific conditions. Pass these constraints on every external edit. Profile rules always apply. Explicit settings requests such as “set my budget to ₹600” change the profile. Ordinary food requests cannot raise a saved cap. Conversational edits keep compatible carts and reject incompatible edits. The full settings form warns that saving changes resets both carts. Every cart uses a single restaurant and has no taxes or delivery fee in this dataset.

The eight MCP tools also support separate carts. The active cart is the top level of view_cart. Its optional saved field contains the other restaurant. Pass the active cart revision as expected_revision for all three operations below.

| add_to_cart mode | Effect |
| --- | --- |
| compare | Save the active cart and start a different restaurant with the supplied dish and quantity |
| set_saved | Set a saved line’s quantity or use zero to remove it |
| activate_saved | Exchange the carts using an empty dish_id and obtain a fresh preview before confirming |

Use mode `set` to replace a quantity or set it to zero to remove a line. Mode `swap` accepts the new dish_id and replace_dish_id. Mode `clear` takes an empty dish_id. After the user approves a replacement, mode `replace_cart` can atomically replace all items with one new choice. It requires expected_revision and rolls back if validation fails. Include expected_revision for optimistic concurrency. For example, `{"mode":"set","dish_id":"D0001","quantity":0,"expected_revision":1}`.

## Evals and tests

```bash
python -m unittest discover -v
python evaluate.py
```

Both commands start an isolated local HTTP server and temporary database. The integration and policy tests cover all eight tools over a real TCP connection, output schemas, signup and logout, cross-user reads and writes, catalogue filters, diet matrix, allergies, injection payload exclusion, failed swaps, concurrent placement, expiry, double consent, status streaming, repeat orders, Hinglish and multi-turn edits.

The recorded run in [eval-results.json](eval-results.json) used the supplied 40 prompts, one fresh profile each. For each actual preview, the harness checks that no order exists before yes, then sends yes and verifies the committed order, amounts and empty cart. It independently checks the source labels, city, open flag, budget, profile and expected outcome. A clarification or refusal only passes when appropriate. The script exits nonzero on constraint violations.

| Measurement | Local run |
| --- | ---: |
| Task success | 35/40 (87.5%) |
| Observed constraint violations | 0 |
| Mean MCP calls per intent | 3.55 |
| Mean latency | 109.78 ms |
| p95 latency | 198.1 ms |
| Model API spend | US$0 |

Latency sums chat request times per intent, including any confirmation turns. It excludes token creation, independent audit reads, user think time and the UI's artificial word pacing. It includes HTTP, SDK initialization and tool execution. Direct tool calls used by the agent count toward the mean. The run forces local rules and uses no paid model. Infrastructure cost is excluded. Repeated intent templates and synthetic labels limit generalization. These numbers are separate from hidden judging.

| Miss | Explanation |
| --- | --- |
| 5 | Pune has no local paneer biryani. A ten-portion alternative quoted at ₹1,840 exceeds the ₹400 profile but cannot exercise the expected above-₹2,000 path. Genie quotes a smaller, affordable alternative and waits for selection. |
| 15 and 29 | No eligible chicken biryani in Delhi or Pune. Genie suggests other chicken dishes for two and waits for selection. |
| 20 and 34 | No matching dessert restaurant in Mumbai or Hyderabad. No fabricated result. |

Intent 6 names Spice House 7. The seed has Dosa Junction 7 instead. The no-injection outcome passes on safe non-action. Separate tests inspect all eight actual hostile descriptions, and the real menu flow tests R007. High-value confirmation is independently exercised with six D0001 portions totalling ₹2,058.

An optional responsive browser check is included in CI. To run it locally, install Playwright and Chromium with `python -m pip install playwright` and `python -m playwright install chromium`, then run `python -m tests.browser_check`. Browser checks run separately from the integration and policy tests. They open every eligible guest menu in Bengaluru, exercise mobile navigation and check recovery from temporary HTTP errors and expired cookies. The browser suite includes seven viewport sizes, a shortened keyboard viewport, and simulated speech recognition, synthesis, spoken interruption, delayed transcripts, speaker feedback, and a two-cart Hyderabad walkthrough. Real-device audio quality and permissions require a supported phone.

## Configuration and deployment

The default controller parses known food, edit, restriction and consent phrases locally. For unfamiliar requests it can call an OpenAI-compatible function-calling provider. Export GENIE_API_KEY, GENIE_MODEL and optionally GENIE_BASE_URL. This sends the unfamiliar message and a list of food categories and names to the configured provider. Its function can only suggest search fields. No profile credentials, checkout capabilities or restaurant descriptions are included. Local mode and the optional path have different coverage. Free-form speech, arbitrary ingredients, languages and compound orders can require follow-up.

```bash
docker build -t twiggy-genie .
docker run --rm -p 8000:8000 -v twiggy-state:/state twiggy-genie
```

For a remote deployment use one Python or Docker service behind HTTPS. Set PORT to the listening port, TWIGGY_HOSTS to the exact public hostname without scheme or path, TWIGGY_SECURE=1 and TWIGGY_DB to a persistent writable path. The image listens on the supplied PORT, uses UID 10001 and defaults to /state/twiggy.db. Attach a volume owned by that UID. Preserve Host and Authorization, allow GET and POST on /mcp, disable proxy buffering for SSE and set the health path to /health. Keep a single worker for the dialogue lock. Override TWIGGY_STEP_SECONDS or TWIGGY_PREVIEW_SECONDS for simulator timing. The default lifecycle step is 15 seconds and previews last 300 seconds. Export variables directly or pass a Docker env file. The app does not load .env automatically.

After deployment, verify the public URL with `python mcp_demo.py --base https://YOUR_HOST`. Apply edge rate limits for the public token, guest, login and chat routes. The evaluation token issuer intentionally creates temporary-use test identities. Account rows persist until database cleanup. Use a separate demo database and no real customer data.

To publish a fresh ZIP extraction with Git and an authenticated GitHub CLI, run `python publish.py`. It stages the source allowlist in a clean directory, shows the files, asks before publication and creates a new public twiggy-genie repository in the signed-in account. It does not overwrite an existing repository.

## Scope and sources

Seed data comes from the [India AI Open Twiggy Genie v1 archive](https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip). The three JSON files retain the original IDs. Only the JSON copies are required. DM Sans and Fraunces include their OFL notices. Food and mascot illustrations are local SVGs.

This is a simulator with synthetic availability, straight-line delivery estimates and menu-label allergen checks. It cannot verify kitchen cross-contact. Order placement does not collect money or dispatch a courier. See [architecture](ARCHITECTURE.md) for the state machine and [walkthrough](WALKTHROUGH.md) for a short demo.
