"""
Your MCP server. ← UNIT 4, MILESTONE 1

Right now your tools only exist inside your own program. Nothing else can reach
them. MCP is an agreed shape you wrap a tool in so that anything speaking the
same protocol can call it — your agent today, a different agent tomorrow,
someone else's app after that.

**You're moving one tool. Not three.** The point is to see the seam.
`search_listings` is the one to move: it doesn't call the model, so nothing is
slow and nothing changes between runs while you're learning the shape.

    python mcp_server.py        starts the server (it will just sit there — that's right)
    python mcp_client.py        asks the server what it offers

─────────────────────────────────────────────────────────────────────────────
TODO — register one tool.

Uncomment the block below and fill it in. Three things matter:

  1. **The name.** Exactly what your agent will ask for.

  2. **The description.** This is the part that isn't code and matters most.
     Write it before you look at the example. You are not writing it for your
     agent — you're writing it for an agent someone else builds, that will
     never see your implementation. That isn't hypothetical; it's what every
     MCP server on the registry is.

     Two things to get right: name units and types ("price" is ambiguous,
     "max_price, in whole dollars" isn't), and state the empty case. Last unit
     the empty case was on your spec sheet for your loop's benefit. Here it's
     part of a published contract.

  3. **The typed inputs.** These come straight from your Tool Inventory. If the
     types here don't match your README, one of the two is wrong — fix it.

Then point your agent at it. In `run_agent()`, swap the direct call:

    results = search_listings(description, size, max_price)

for the MCP one:

    from mcp_client import call_tool
    results = call_tool("search_listings", {
        "description": description,
        "size": size,
        "max_price": max_price,
    })

**What comes back should not change.** If it does, that difference is your
first clue about what your tool was really returning before.

🛑 Stop rule: if this isn't connecting after 40 minutes, stop. Keep your direct
call, and write down in your README exactly where it broke — the error text and
the last thing that worked. Then carry on to Milestone 2. Everything after this
works with a direct call, and **a documented failure earns the point in full.**
─────────────────────────────────────────────────────────────────────────────
"""

from mcp.server.fastmcp import FastMCP

import obs
from tools import search_listings as _search_listings_impl
from tools import create_fit_card as _create_fit_card_impl  # noqa: F401 — you'll use this below

# log_level="WARNING" keeps the server from printing an INFO line for every
# request. Without it your terminal fills with "Processing request of type
# CallToolRequest" and the output you actually care about scrolls away.
mcp = FastMCP("fitfindr", log_level="WARNING")


# Tool implementations 
@mcp.tool()
def search_listings(
    description: str,
    size: str | None = None,
    max_price: float | None = None,
) -> list[dict]:
    """
     Search the listings database for items matching a description (string), and optionally a
     size(string) and a price ceiling(float).It returns an empty list if it could not find any
     matching listings.
    """
    with obs.stage("tool.search_listings", "mcp_server", input={
        "description": description, "size": size, "max_price": max_price,
    }) as rec:
        results = _search_listings_impl(description, size, max_price)
        rec["output"] = results
        rec["confidence"] = obs.search_confidence(description, results)
        return results

import json, os
import generate

def _report_usage(before: dict) -> None:
    path = os.getenv("FITFINDR_USAGE_FILE")
    if not path:                       
        return
    after = generate.snapshot()
    delta = {k: after[k] - before[k] for k in after}
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(delta) + "\n")

@mcp.tool()
def create_fit_card(outfit: str, new_item: dict) -> str:
    """
    Generates caption (2-4 sentences) for clothing item & outfit vibes
    Note: if outfit is empty or just whitespace, returns descriptive msg
    rather raising an exception.
    """
    before = generate.snapshot()
    with obs.stage("tool.create_fit_card", "mcp_server", input={
        "outfit": outfit, "new_item": new_item,
    }) as rec:
        try:
            caption = _create_fit_card_impl(outfit, new_item)
            rec["output"] = caption
            rec["confidence"] = obs.caption_confidence(caption, new_item)
            return caption
        finally:                       # also report calls that failed partway
            _report_usage(before)
#
# ──────────────────────────────────────────────────────────────────────────────
#
# Two notes on the block above.
#
# The registered name is the *function* name — so the block above registers
# "search_listings", which is exactly what call_tool("search_listings", ...)
# asks for. That is also why the import at the top of this file brings the real
# implementation in under an alias: without it, the registered function and the
# one it calls would be the same name, and the tool would call itself.
#
# FastMCP builds the input schema from your type hints, which is why the hints
# are not optional here. `description: str` becomes a required string;
# `max_price: float | None = None` becomes an optional number. Getting these
# wrong is the most common reason a call is rejected.


if __name__ == "__main__":
    mcp.run()
