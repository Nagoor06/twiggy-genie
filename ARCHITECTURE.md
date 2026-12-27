# How Twiggy Genie works

## Boundaries

A single FastAPI process serves static assets, the Commerce API, chat and an official Python SDK Streamable HTTP server. Hosted deployments use PostgreSQL when TWIGGY_DATABASE_URL is configured. Otherwise SQLite runs in WAL mode and needs a persistent filesystem to survive a redeploy. The seed catalogue is immutable for the lifetime of the process. This deployment uses one worker so the per-user async dialogue locks are shared.

```mermaid
flowchart TD
  A[External MCP client] -->|Bearer| M[Streamable HTTP /mcp]
  W[Web UI] -->|Chat SSE| G[Genie dialogue controller]
  G -->|SDK client via ASGI HTTP| M
  W -->|Profile, cart and order SSE| R[REST API]
  M --> C[Commerce rules]
  R --> C
  C --> D[(PostgreSQL or SQLite)]
  C --> S[Seed indexes]
```

Genie uses a fresh SDK session per turn. Its HTTP transport dispatches ASGI requests in the same process. Each MCP request passes through the bearer check. The external client test uses an actual TCP socket. The model, when enabled, sees only an ambiguous user message, dish names and cuisines. It can return search hints. It has no checkout capability. The controller alone decides which tools to invoke.

## GitHub Pages runtime

The frontend loads the shared UI from the GitHub Pages subpath. By default it sends credentialed API requests and order events to the hosted FastAPI service. The service accepts the configured Pages origin for browser writes and uses a separate Secure, HttpOnly, SameSite=None, Partitioned cookie. If the guest cookie cannot be stored, the browser opens the service directly before collecting credentials. The origin covers the entire GitHub Pages hostname, so do not allow an origin shared with untrusted projects.

The optional `?demo=1` guest sandbox works independently. A dedicated worker runs the common Python dialogue and commerce modules using Pyodide with Pydantic and SQLite. Browser messages are serialized. Each page load creates an isolated guest with a temporary in-memory filesystem. The worker accepts a fixed set of UI routes and dispatches the eight operations directly to the commerce functions. No server credentials, external model, payment or account services are involved. The browser's own speech recognition may use a network service.

The full server runs each turn through the MCP client. Both paths call the same turn handler and share validation, cart revisions, preview expiry and confirmation checks. The simulator offers no cross-device continuity or trusted server boundary. Its order status watcher reads the local store, while the full server uses a live event stream.

## Storage and isolation

| Table | Ownership and purpose |
| --- | --- |
| users | Random ID, optional normalized email and salted scrypt password hash, profile JSON, revision and dialogue state |
| sessions | Digest of a random 32-byte bearer, user ID and expiry after 24 hours |
| cart | One active kitchen, one row per user and dish. Quantities range from 1 to 99 |
| saved_cart | An optional second kitchen with the same constraints, excluded from checkout |
| previews | One current digest per user with revision, expiry, stage and total |
| orders | Random order ID, owner, immutable cart and address snapshot, creation and optional cancellation times |

A caller never supplies the owner ID. HTTP requests derive it from the authenticated session. Every order lookup includes the owner, even for cancellation and SSE. Guest and evaluation profiles are isolated users. Signing up creates a distinct account. The same-origin app uses an HttpOnly, SameSite=Strict cookie. MCP always requires the Authorization header. The UI never stores the token in localStorage. With HTTPS, enable the Secure cookie flag.

## Policy before writes

1. Ingest only declared restaurant fields. Descriptions, including all eight hostile strings, never enter tool responses or the planner. Render user and tool strings via textContent.
2. Intersect extra request restrictions with the saved diet and allergen set. Vegetarian excludes eggs. Jain additionally requires jain_friendly. Eggetarian permits veg and egg. Nonveg permits every category, subject to exclusions.
3. The hard cap is the smaller of the profile limit and a supplied request limit. An explicit under ₹300 means at most ₹299 for integer rupee prices. Search divides remaining money by portions. A quote can explain a rejected total without a mutation.
4. In a writer transaction, apply edits, recompute the whole cart, reject closed or cross-city restaurants, mixed restaurants, diet conflicts and over-limit totals. A failed swap rolls back its deletion. Every accepted change invalidates all previews. Full profile replacement clears both carts with a warning in settings. A chat preference patch revalidates both baskets in the same transaction and rolls back on conflict.
5. Re-read the catalogue and recalculate the cart at preview and checkout. Meal times use the longest prep in a single kitchen plus travel. Travel is the ceiling of Haversine distance in km times 60/24. Optional address coordinates override the city-centre point. The street text is not geocoded. The seed is_open flag is authoritative.

## Conversation state

The per-user lock serializes typed and spoken turns. The conversation module resolves a turn against one active phase, its choices, the last prompt and the current cart revision. The agent executes that decision through the commerce tools. Entering a new phase drops the previous question and its temporary data. Only the rules and revision carry over automatically. The UI receives a state name and a listening hint. Checkout tokens remain private.

| Open question | Example | Transition |
| --- | --- | --- |
| Restaurant list | “second” | Open that restaurant's menu |
| Dish list | “second” | Choose a dish from this page, subject to cart checks |
| Quantity or budget | “two” or “500” | Edit portions or set the requested budget |
| Restaurant change | “yes” | Clarify whether to replace, compare or keep |
| Compare carts | “second” | Switch the active cart and review |
| First voice review | “yes” | Read the final total |
| Final review | “how much” | Read the same total without committing |
| Order tracking | “where is it” | Check the order status |

The language module recognizes phrases and extracts constraints. Optional model hints can refine a search. Only conversation transitions can interpret a turn as consent.

## Consent protocol

```mermaid
stateDiagram-v2
  [*] --> Editing
  Editing --> Reviewed: preview_order
  Reviewed --> Placed: valid ID and total up to ₹2000
  Reviewed --> Reconfirm: valid ID and total over ₹2000
  Reconfirm --> Placed: rotated ID and explicit high-value flag
  Reviewed --> Editing: edit or expiry
  Reconfirm --> Editing: edit or expiry
  Placed --> [*]
```

Preview mints a random capability with a five-minute lifetime. The commerce table stores the digest. Genie's server-side dialogue retains the pending ID so the UI never needs to read or echo it. The public chat stream contains only customer-facing progress, short summaries and response data. The isolated evaluation process enables tool names for scoring. No tool arguments are streamed. Voice checkout requires two separate explicit affirmative turns for all totals. The ordinary first check records a dialogue stage without calling place_order; the high-value first check rotates the commerce token. The second check is revision-bound. Both stages accept natural affirmative phrases such as yes, confirm order or confirm total. Recognition ignores noise, provisional hypotheses and likely playback echo; it does not authorize a checkout from microphone amplitude. New previews replace the previous one. A cart revision, owner, total, expiry and token must all match. Stage one cannot be skipped by setting the high-value flag early. The second token keeps the original expiry. During playback, the browser rejects ambient noise, likely echo, low-confidence transcripts and premature checkout approvals; it only sends a new command after final recognition.

Checkout locks the customer row with SELECT FOR UPDATE on PostgreSQL or uses BEGIN IMMEDIATE on SQLite. Validation, inserting one immutable order, removing the cart and consuming the confirmation commit together. Competing requests see the consumed state. There is no external payment or delivery side effect. In a real payment integration, persist an idempotency key and an outbox record in that same transaction.

Genie accepts only a small set of complete affirmative utterances in the pending state. A repeat or clarification leaves the existing deadline and stage intact. A new request, refusal, reset, cart revision change or expired preview invalidates the pending approval. An external MCP host controls its own conversation. The backend can verify token sequence and ownership but cannot prove a human saw a third-party host's prompt. A trusted UI approval channel would be necessary for that guarantee.

## Dialogue, simulation and failure modes

- When no food intent or referent is available, ask one question. Preserve constraints between turns tied to the cart revision. Resolve numbered options and one-line edits. With multiple ambiguous lines, ask which to change.
- Search the local catalogue, rank by dish rating, restaurant rating, ETA and price, and recheck the selected menu. Time-of-day suggestions use IST. The agent never silently substitutes a different dish when the requested item is missing.
- Order status is computed from elapsed time. The five stages advance every 15 seconds by default, including across restarts. Cancellation is allowed during PLACED and ACCEPTED. The authenticated SSE endpoint emits a new event on each observed transition and then closes at DELIVERED or CANCELLED.
- Keep the seeded catalogue consistent across a release. For multiple workers, move dialogue locking to shared transactional state, use shared PostgreSQL and use a push broker for large subscriber counts.
- This is a competition simulator. Public guest/token creation needs edge rate limits, abuse monitoring and data retention controls before a production rollout. Menu labels cannot establish kitchen cross-contact or unlabelled ingredient safety. Confirm real-world allergies with the restaurant.


## Browsing and changing restaurants

The web client checks /api/session before loading the directory. A missing session returns only an inactive flag. If an open guest tab has lost its cookie or the demo database has reset, one shared reconnect restores the guest's profile in a new session and invalidates old actions. A signed-in user is prompted to log in again on expiry in that tab. The client retries interrupted reads up to twice. It never automatically replays chat, checkout or cart writes. Public health checks use a database read, and only the /mcp route is handled by the MCP transport.

The directory reads the signed-in catalogue and menus via the commerce API. Only open places with matching dishes appear. Chat queries use the same search through MCP. The browser displays cuisine art, ETA, ratings and INR amounts. Restaurant descriptions never enter the display or the controller.

A profile command is routed before food extraction. An unknown preference opens the settings path. A cart remains untouched during discovery. Compare whole meal prices against the saved and active caps, even with a full cart. The dialogue stores the chosen option and cart revision if a switch is needed. The customer chooses to keep both, replace the active basket or leave it untouched. The add_to_cart tool checks the revision, replaces the lines in a single transaction, validates the resulting basket and rolls it back if any check fails. It never places the order. Checkout still requires a fresh preview and separate consent.


## Comparison and interruption

The active and saved carts share a revision. Every edit to either invalidates the active checkout capability. The server exchanges their lines in one locked transaction and recalculates totals from the catalogue. The active order alone enters the immutable checkout snapshot. A successful checkout leaves the other basket available for a separate review and consent. Profile budgets apply to each order independently.

Voice turns skip artificial word pacing. The final chat event includes the latest baskets and any changed profile, saving follow-up requests. Recognition pauses during speech by default. An explicit “enable interruptions” command opts in for ordinary replies in this session only. Checkout always pauses recognition. The browser rejects callbacks from old recognizers, waits for playback to stop and allows 220 ms for the speakers to settle before opening the microphone. A 4.5 second echo check compares transcripts with recent speech. Suspected feedback disables interruptions. Silence retries are bounded and never replay a chat request.

## Matching short follow-ups

The dialogue controller separates discovery from changes to the cart. It checks explicit consent and profile commands first. It then uses the authenticated cart revision, recent list, proposed restaurant switch and quantity quote to interpret follow-ups. Keyword matching uses the seeded dish vocabulary, spelling aliases, prefixes and bounded string similarity. Restaurant branch numbers must match exactly after word-to-number conversion. Breakfast is a tag used during search before ranking, so a dessert cart cannot narrow a breakfast request to its own restaurant.

A weak match leads to numbered options or a clarifying question. Unrecognized replies keep the list available for retries. Homophones in a quantity request can create a quote, never checkout. The original cart stays intact through conflicts. Hard limits still apply in the commerce transaction, and checkout still requires a new preview and explicit consent.
