"""
The FitFindr planning loop.

This is the file that makes FitFindr an agent rather than a script. It decides
which tool to run next based on what the last one returned.

If your loop calls all three tools no matter what comes back, you have a list
of function calls. A loop looks at the last result before it picks the next
step. **That branch is the graded part of this unit.**

Build and test your three tools in `tools.py` first. Then come here.

    python agent.py          runs both example paths below
"""

import traceback

import config
import obs
import trace
from tools import search_listings, suggest_outfit, create_fit_card
from generate import ModelUnavailable
from mcp_client import call_tool


# ── session state ─────────────────────────────────────────────────────────────

def new_session(query: str, wardrobe: dict) -> dict:
    """
    A fresh session for one user interaction.

    The session is the single source of truth for a run. Every tool result goes
    in here, and the next tool reads it back out.

    You could pass values straight from one call to the next. It would work,
    and you would not be able to test it — you can't print a variable you have
    already overwritten. Going through the session is what makes the state
    visible, and unit 4 has you write a criterion about exactly that.

    Add fields if you need them.
    """
    return {
        "query": query,              # what the user typed
        "parsed": {},                # description / size / max_price you pulled out of it
        "search_results": [],        # everything search_listings returned
        "selected_item": None,       # the one you chose — goes into suggest_outfit
        "wardrobe": wardrobe,        # the user's wardrobe
        "outfit_suggestion": None,   # what suggest_outfit returned
        "fit_card": None,            # what create_fit_card returned
        "error": None,               # set when the run ended early
        "run_id": None,              # added by the logging layer (obs.py)
        "timing_ms": None,           # per-step durations, added by obs.py
        "confidence": None,          # overall confidence, added by obs.py
    }


# ── planning loop ─────────────────────────────────────────────────────────────

def run_agent(query: str, wardrobe: dict) -> dict:
    """
    Run the loop once and return the finished session.

    Args:
        query:    what the user asked for, in plain language
                  (e.g. "vintage graphic tee under $30, size M").
        wardrobe: a wardrobe dict — get_example_wardrobe() or
                  get_empty_wardrobe() from utils/data_loader.py.

    Returns:
        The session dict. **Check session["error"] first** — if it isn't None,
        the run ended early and the later fields will still be None.

        Logging adds three fields: run_id, timing_ms (per step, plus total),
        and confidence (a score from 0 to 1, with the reasons for it).

    Every run is logged to logs/fitfindr.jsonl by obs.py. If a step raises,
    the error is logged with its type and traceback, then re-raised.
    """
    wardrobe_items = len((wardrobe or {}).get("items") or [])
    run = obs.start_run(query, wardrobe_items)
    try:
        session = _run_loop(query, wardrobe, run)
    except Exception as exc:  # noqa: BLE001 — logged, then re-raised unchanged
        run.fail(exc)
        raise
    return run.finish(session)


def _run_loop(query: str, wardrobe: dict, run: obs.Run) -> dict:
    """
    The loop itself. run_agent() wraps it with logging.

    ─────────────────────────────────────────────────────────────────────────
    IN UNIT 4 you come back and add two things:

      • Trace calls. One per step. `trace.step("search_listings", inputs=...,
        returned=...)` — see trace.py. Your README needs the output.

      • A handler for ModelUnavailable, so a bad key produces a message rather
        than a stack trace. The import is already at the top of this file.
    """
    #  1. Start a session with new_session().
    session = new_session(query, wardrobe)
    # 2. Count the times round the loop, and call trace.check_iterations(count)
    #    on each one before you go again. It raises when the count passes
    #    MAX_ITERATIONS in config.py — see trace.py.
    count = 0
    count += 1
    trace.check_iterations(count)

    # 3. Parse the query into a description, a size, and a max_price.
    # Parse with lightweight rules: size X & under $N,
    # and treat remaining words as item description
    import re
    QUERY_PATTERN = re.compile(
        r"\bsize\s+(?P<size>\S+)"
        r"|\bunder\s+\$?(?P<under>\d+(?:\.\d+)?)[,.;]*"
        r"|(?<!\S)\$(?P<dollar>\d+(?:\.\d+)?)[,.;]*",
        re.IGNORECASE,
    )

    size = None
    max_price = None

    for match in QUERY_PATTERN.finditer(query):
        if match.group("size") is not None:
            size = match.group("size").strip(",.;")
        elif match.group("under") is not None:
            max_price = float(match.group("under"))
        elif match.group("dollar") is not None:
            max_price = float(match.group("dollar"))

    # Remove everything the pattern matched; what's left is the description
    description = " ".join(QUERY_PATTERN.sub(" ", query).split())

    parsed = {"description": description, "size": size, "max_price": max_price}
    session['parsed'] = parsed

    # 4. Call search_listings() with what you parsed.
    #    Put the results in session["search_results"].
    count += 1
    trace.check_iterations(count)

    search_started, search_stamp = obs.clock(), obs._now()
    results = call_tool("search_listings", parsed)
    # results = search_listings(description, size, max_price)
    session['search_results'] = results
    search_params = parsed | {'results': session['search_results']}
    run.step(
        "search_listings", input=parsed, output=results,
        started=search_started, timestamp=search_stamp,
        confidence=obs.search_confidence(description, results),
        note="branch: empty, stopping" if not results else "",
    )

    # Branch on tool result: no match => give user useful ways to broaden search
    # stop before the outfit / card fit tools
    if not results:
        size_hint = f" in size {size}" if size else ""
        price_hint = f" under ${max_price}" if max_price is not None else ""
        session['error'] = (
            f"No items matched '{description}'{size_hint}{price_hint}. "
            "Try a broader description, a different size, or a higher price cap."
        )
        trace.step('search_listings (via MCP)', search_params, None, "branch: empty, stopping")
        return session

    # 5. Choose an item — the first result is fine. Put it in
    #    session["selected_item"].
    session["selected_item"] = results[0]
    trace.step('search_listings (via MCP)', search_params, session["selected_item"])

    # 6. Call suggest_outfit() with the selected item and the wardrobe.
    #    Put the result in session["outfit_suggestion"].
    suggest_outfit_params = {'selected_item': session["selected_item"], 'wardrobe': wardrobe}
    outfit_started, outfit_stamp = obs.clock(), obs._now()
    try:
        session['outfit_suggestion'] = suggest_outfit(session["selected_item"], wardrobe)
        note = ""
        if not (wardrobe or {}).get("items"):
            note = "Branch: No wardrobe, give general styling advice"
        trace.step('suggest_outfit', suggest_outfit_params, session["outfit_suggestion"], note)
        run.step(
            "suggest_outfit", input=suggest_outfit_params,
            output=session["outfit_suggestion"], started=outfit_started,
            timestamp=outfit_stamp, note=note,
            confidence=obs.outfit_confidence(session["outfit_suggestion"], wardrobe),
        )

        # 7. Call create_fit_card() with the outfit and the item.
        #    Put the result in session["fit_card"].
        fit_params = {"outfit": session["outfit_suggestion"],
                      "new_item": session["selected_item"],
                     }
        card_started, card_stamp = obs.clock(), obs._now()
        session['fit_card'] = call_tool("create_fit_card", fit_params)
        # session['fit_card'] = create_fit_card(session['outfit_suggestion'], session['selected_item'])
        trace.step('create_fit_card (via MCP)', fit_params, session["fit_card"])
        run.step(
            "create_fit_card", input=fit_params, output=session["fit_card"],
            started=card_started, timestamp=card_stamp,
            confidence=obs.caption_confidence(session["fit_card"], session["selected_item"]),
        )

    except ModelUnavailable as exc:
        # The generate layer already logged the failed model call with its
        # traceback. Here we log the step, and give the user a readable message.
        run.step(
            "suggest_outfit", input=suggest_outfit_params, output=None,
            started=outfit_started, timestamp=outfit_stamp, status="error",
            error=obs.error_record(exc),
        )
        obs.warn(
            "agent.model_unavailable", "agent", output=str(exc),
            human="I'm sorry, but the model is not available. See the log for details.",
        )
        session['error'] = traceback.format_exc() + \
            "Check GEMINI_API_KEY in your .env file, or create a fresh key at aistudio.google.com."
    # 8. Return the session.
    return session


# ── running it directly ───────────────────────────────────────────────────────

def _show(session: dict) -> None:
    if session["error"]:
        print(f"  stopped: {session['error']}")
        print(f"  fit_card is {session['fit_card']!r} — it should still be None here")
        return

    item = session["selected_item"] or {}
    print(f"  found:    {item.get('title')} — ${item.get('price')} on {item.get('platform')}")
    print(f"  outfit:   {session['outfit_suggestion']}")
    print(f"  fit card: {session['fit_card']}")


if __name__ == "__main__":
    from utils.data_loader import get_example_wardrobe

    print("=== A query the data can match ===")
    _show(run_agent(
        query="looking for a vintage graphic tee under $30",
        wardrobe=get_example_wardrobe(),
    ))

    print("\n=== A query it can't ===")
    _show(run_agent(
        query="designer ballgown size XXS under $5",
        wardrobe=get_example_wardrobe(),
    ))

    print(
        "\nThe second one should stop before the fit card. If both paths look "
        "the same,\nthe branch isn't doing anything yet."
    )
