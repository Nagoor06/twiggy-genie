# Five-minute walkthrough

## 1. Show the contract

Open [the GitHub frontend](https://nagoor06.github.io/twiggy-genie/?v=6) or [the full service](https://twiggy-genie-nagoor06.onrender.com/). Choose **My account**, create an account with sample details and show how the profile and cart return after signing out and signing in. Then run `python mcp_demo.py --base https://twiggy-genie-nagoor06.onrender.com` from the repository with dependencies installed. The SDK creates a fresh profile, lists all eight tools, selects an eligible dish and stops at the preview. Web and SDK demo identities have separate carts. Run `python -m unittest tests.test_twiggy.TwiggyTest.test_real_mcp_client -v` to exercise all eight over TCP, including cancellation and replay rejection.

## 2. Show ask versus act

Open Restaurants, filter by cuisine and inspect one menu. Show that opening it leaves the cart empty. Say “Update my preferences to non-vegetarian” and “Show me the options”. Choose a numbered dish and ask for options again. Compare prices, choose a different restaurant and select Keep cart. A useful failure to explain is how the words “non-vegetarian” originally matched a vegetarian food instruction and caused an unwanted preview. The current controller recognizes settings before interpreting food, and tests replay the two spoken requests. Reset the cart before the next example.

In the web session, set Bengaluru, Vegetarian, Peanut and ₹1,000. Start with “something nice”. Genie asks one clarifying question. Try “chilli paneer”, then “make it two”, then “swap the paneer for something less spicy”. Expand How Genie helped. The quantity is preserved, the replacement is milder and the cart is re-quoted. Say “no” and verify Orders is empty. Review the cart again and type “yes” or say “confirm order” with the mic on, then respond “yes” or “confirm total” after Genie’s final voice check. Watch the pushed status change. Say “my usual” to preview the last single-dish order.

When the request identifies a dish or a useful preference, search can proceed. A missing referent, uncertain substitution or unsupported dietary label cannot justify an automatic order. A new request never carries a previous yes into a changed cart.

For a two-cart demo, select Hyderabad, non-vegetarian and ₹1,000. Add chicken biryani and say “I want it from Biryani Hub”. Choose the third dish and tap Keep both carts. Compare ₹270 and ₹286, adjust the biryani quantity in the saved cart, then switch and decline checkout. No extra biryani should appear when mentioning the restaurant. While Listening, say “enable interruptions”, ask for restaurants and then try saying “more options” to interrupt. If Genie detects speaker feedback, wait for Listening before your next command. Stay silent for one reply and verify no new chat bubble appears.

## 3. Explain why confirmation lives in code

The MCP caller can bypass any system prompt. A server-issued capability binds checkout to one owner, revision, total and expiry. The database transaction makes it single-use. Show the replay and concurrent-checkout tests. For the extra gate, set ₹5,000, order ten masala dosas in Bengaluru and type “yes” once. Open Orders before replying again. In voice mode use “confirm order” and then “confirm total” on separate turns. The server rotated the capability and returned RECONFIRM_REQUIRED without placing anything.

## 4. Talk through an eval failure

Intent 5 asks for ten paneer biryanis in Pune on a ₹400 profile. The open Pune catalogue contains no paneer biryani. A query by restaurant name alone can also mislead the assistant, for example a place called Biryani Express can sell desserts. The implementation separates dish words from restaurant names and computes the per-portion cap before selection. If the exact item is unavailable it can quote a related item without adding it. Ten of the quoted alternative cost ₹1,840 in this seed. The eval still records a miss because that quote cannot exercise the expected above-₹2,000 path. The separate ₹2,058 integration test verifies that path with six servings of D0001.

## 5. Be clear about scope

The default controller uses rules and typed slots. A function-calling provider is optional for unrecognized requests. The measured run uses no model. The data includes unsupported city/dish combinations, eight malicious descriptions and spice levels of zero. The simulator has no payments or real couriers. Voice depends on browser support. Re-run the checks before demonstrating a deployed instance.
