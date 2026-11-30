"""
Structured logging, timing, errors and confidence for FitFindr.

Every event is one JSON object per line in logs/fitfindr.jsonl. Every record
carries the four minimum fields, always, even when the value is null:

    timestamp    when it started, UTC, ISO 8601 with milliseconds
    input        what came in (summarised, bounded in length)
    output       what came out (summarised, bounded in length)
    duration_ms  how long it took (null for point-in-time events)

plus: event, component, level, run_id, request_id, status, confidence, error.

Standard library only (`logging`, `json`, `contextvars`). No new dependency.

Three processes write to the same file: the CLI or Flask server, and the MCP
server it spawns per tool call. The MCP child inherits the run id through the
FITFINDR_RUN_ID environment variable, so its records join the parent's run.

Nothing here uses print(). Human-readable warnings go to stderr through the
same logger, with the structured record still written to the file.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import sys
import time
import traceback
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

import config

LOGGER_NAME = "fitfindr"
_MAX_TEXT = 300          # bound on any single input/output summary
_MAX_TRACEBACK = 1500    # keep the tail of a traceback, the part that names the cause

_run_id: contextvars.ContextVar = contextvars.ContextVar(
    "run_id", default=os.getenv("FITFINDR_RUN_ID") or None
)
_request_id: contextvars.ContextVar = contextvars.ContextVar("request_id", default=None)


# ─── Setup ───────────────────────────────────────────────────────────────────


class _HumanStderr(logging.Handler):
    """Warnings and errors, readable in a terminal. The file keeps the JSON."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = getattr(record, "human", None) or record.getMessage()
            sys.stderr.write(text + "\n")
            sys.stderr.flush()
        except Exception:  # noqa: BLE001 — logging must never break a run
            pass


def get_logger() -> logging.Logger:
    """The FitFindr logger. Handlers are attached once per process."""
    logger = logging.getLogger(LOGGER_NAME)
    if logger.handlers:
        return logger

    level = getattr(logging, str(config.LOG_LEVEL).upper(), logging.INFO)
    logger.setLevel(level)
    logger.propagate = False

    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    file_handler = logging.FileHandler(config.LOG_FILE, mode="a", encoding="utf-8")
    file_handler.setLevel(level)
    file_handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(file_handler)

    console = _HumanStderr()
    console.setLevel(logging.WARNING)
    logger.addHandler(console)
    return logger


# ─── Helpers ─────────────────────────────────────────────────────────────────


def clock() -> float:
    """Start a timer. Pass the result to ms_since()."""
    return time.perf_counter()


def ms_since(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def current_run_id() -> str | None:
    return _run_id.get()


def bind_request(request_id: str) -> None:
    _request_id.set(request_id)


def new_id(prefix: str = "") -> str:
    return prefix + uuid.uuid4().hex[:12]


def _summarize(value, limit: int = _MAX_TEXT):
    """
    Make any value safe and small to write into a log line.

    Listing lists become a count and the first three titles. A single listing
    becomes "title (price, platform)". Everything else is JSON, cut at `limit`
    characters with the original length noted.
    """
    if value is None:
        return None

    if isinstance(value, list) and value and isinstance(value[0], dict) and "title" in value[0]:
        return {
            "count": len(value),
            "top": [str(v.get("title")) for v in value[:3]],
        }

    if isinstance(value, dict) and "title" in value and "price" in value:
        return f"{value.get('title')} (${value.get('price')}, {value.get('platform')})"

    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, default=str, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            text = repr(value)

    if len(text) > limit:
        return text[:limit] + f"…(+{len(text) - limit} chars)"
    return value if isinstance(value, (dict, list)) else text


def error_record(exc: BaseException) -> dict:
    """Type, message and the tail of the traceback. Never the whole stack."""
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    if len(tb) > _MAX_TRACEBACK:
        tb = "…" + tb[-_MAX_TRACEBACK:]
    return {"type": type(exc).__name__, "message": str(exc)[:500], "traceback": tb}


# ─── Emit ────────────────────────────────────────────────────────────────────


def emit(
    event: str,
    component: str,
    *,
    level: int = logging.INFO,
    timestamp: str | None = None,
    input=None,
    output=None,
    duration_ms: float | None = None,
    status: str = "ok",
    confidence: dict | None = None,
    error: dict | None = None,
    human: str | None = None,
    **extra,
) -> dict:
    """
    Write one structured record. Returns the record, so callers can inspect it.

    The four minimum fields are always present. Anything else goes in `extra`
    and is written alongside them.
    """
    record = {
        "timestamp": timestamp or _now(),
        "level": logging.getLevelName(level),
        "event": event,
        "component": component,
        "run_id": _run_id.get(),
        "request_id": _request_id.get(),
        "input": _summarize(input),
        "output": _summarize(output),
        "duration_ms": duration_ms,
        "status": status,
        "confidence": confidence,
        "error": error,
    }
    record.update(extra)
    get_logger().log(level, json.dumps(record, ensure_ascii=False, default=str),
                     extra={"human": human})
    return record


def warn(event: str, component: str, *, human: str, **fields) -> dict:
    return emit(event, component, level=logging.WARNING, status="warning",
                human=human, **fields)


def fail(event: str, component: str, exc: BaseException, *, started: float | None = None,
         timestamp: str | None = None, input=None, **fields) -> dict:
    """Log a failed step. Call this, then re-raise or handle the exception."""
    return emit(
        event, component,
        level=logging.ERROR,
        timestamp=timestamp,
        input=input,
        duration_ms=ms_since(started) if started is not None else None,
        status="error",
        error=error_record(exc),
        human=f"[{component}] {event} failed: {type(exc).__name__}: {exc}",
        **fields,
    )


@contextmanager
def stage(event: str, component: str, input=None):
    """
    Time one step and log it once, on exit, whether it worked or not.

        with obs.stage("tool.search_listings", "mcp_server", input=params) as rec:
            rec["output"] = results
            rec["confidence"] = search_confidence(...)

    An exception inside the block is logged with its type, message and
    traceback tail, then re-raised unchanged.
    """
    started = clock()
    stamp = _now()
    box: dict = {"output": None, "confidence": None}
    try:
        yield box
    except BaseException as exc:
        fail(event, component, exc, started=started, timestamp=stamp, input=input)
        raise
    else:
        emit(event, component, timestamp=stamp, input=input, output=box["output"],
             duration_ms=ms_since(started), confidence=box["confidence"])


# ─── Runs ────────────────────────────────────────────────────────────────────


class Run:
    """
    One agent run. Collects its steps so the finished session can carry a
    timing breakdown and an overall confidence, not only the final answer.
    """

    def __init__(self, query: str, wardrobe_items: int):
        self.id = new_id("run_")
        self.query = query
        self.started = clock()
        self.stamp = _now()
        self.steps: list[dict] = []
        _run_id.set(self.id)
        emit("run.start", "agent", timestamp=self.stamp, input={
            "query": query,
            "wardrobe_items": wardrobe_items,
        })

    def step(self, name: str, *, input, output, started: float, timestamp: str,
             confidence: dict | None = None, status: str = "ok",
             error: dict | None = None, note: str = "") -> None:
        duration = ms_since(started)
        self.steps.append({"name": name, "duration_ms": duration, "status": status,
                           "confidence": confidence, "error": error})
        emit("step", "agent", timestamp=timestamp, input=input, output=output,
             duration_ms=duration, status=status, confidence=confidence,
             error=error, step=name, note=note or None)

    def finish(self, session: dict) -> dict:
        """Attach run_id, timings and overall confidence to the session, and log the run."""
        total = ms_since(self.started)
        overall = overall_confidence([s["confidence"] for s in self.steps
                                      if s["confidence"] is not None])
        session["run_id"] = self.id
        session["timing_ms"] = {s["name"]: s["duration_ms"] for s in self.steps}
        session["timing_ms"]["total"] = total
        session["confidence"] = overall

        stopped = session.get("error") is not None and not any(
            s["status"] == "error" for s in self.steps)
        failed = next((s for s in self.steps if s["status"] == "error"), None)
        status = "error" if failed else ("stopped" if stopped else "ok")
        found = session.get("selected_item")
        emit("run.finish", "agent", timestamp=self.stamp,
             input=self.query,
             output={"found": _summarize(found), "stopped": stopped,
                     "fit_card_chars": len(session["fit_card"] or "")},
             duration_ms=total, status=status, confidence=overall,
             error=failed["error"] if failed else None, steps=len(self.steps))
        return session

    def fail(self, exc: BaseException) -> None:
        fail("run.finish", "agent", exc, started=self.started, timestamp=self.stamp,
             input=self.query, steps=len(self.steps))


def start_run(query: str, wardrobe_items: int) -> Run:
    return Run(query, wardrobe_items)


# ─── Confidence ──────────────────────────────────────────────────────────────
# These are heuristics, and they say so. Each returns a score from 0 to 1 and
# the reasons for it, so a low score can be traced to a specific cause. They
# measure whether the output *looks grounded*. They do not measure whether it
# is correct.


def _label(score: float) -> str:
    if score >= 0.8:
        return "high"
    if score >= 0.5:
        return "medium"
    return "low"


def _conf(score: float, reasons: list[str]) -> dict:
    score = round(max(0.0, min(1.0, score)), 2)
    return {"score": score, "label": _label(score), "reasons": reasons}


_WORD = re.compile(r"[a-z0-9]+")


def search_confidence(description: str, results: list[dict]) -> dict:
    """How well the top match covers the words the user typed, and how many matches there were."""
    if not results:
        return _conf(0.0, ["no listings matched"])
    words = [w for w in _WORD.findall((description or "").lower()) if len(w) > 2]
    top = results[0]
    haystack = " ".join([str(top.get("title", "")), str(top.get("description", "")),
                         " ".join(top.get("style_tags") or [])]).lower()
    if not words:
        coverage = 0.5
        reasons = ["no description words to check against the top match"]
    else:
        hits = [w for w in words if w in haystack]
        coverage = len(hits) / len(words)
        reasons = [f"{len(hits)} of {len(words)} description words found in top match"]
    breadth = min(1.0, len(results) / 3)
    reasons.append(f"{len(results)} candidate(s)")
    return _conf(0.5 * coverage + 0.5 * breadth, reasons)


def outfit_confidence(text: str, wardrobe: dict) -> dict:
    """With a wardrobe, the outfit should name pieces the user owns. Without one, it is general advice."""
    if not text or text.lower().startswith("no outfit suggestion came back"):
        return _conf(0.0, ["empty model response"])
    items = (wardrobe or {}).get("items") or []
    if not items:
        return _conf(0.5, ["no wardrobe: general styling advice, not grounded in owned pieces"])
    lowered = text.lower()
    named = [str(it.get("name", "")) for it in items
             if it.get("name") and str(it["name"]).lower() in lowered]
    score = 0.2 + 0.8 * min(1.0, len(named) / 3)
    return _conf(score, [f"{len(named)} wardrobe piece(s) named in the outfit"])


def caption_confidence(caption: str, item: dict) -> dict:
    """A caption should be 2-4 sentences and mention the price and platform, as the brief asks."""
    if not caption or caption.lower().startswith("no valid outfit") \
            or caption.lower().startswith("no caption came back"):
        return _conf(0.0, ["no caption produced"])
    sentences = [s for s in re.split(r"[.!?]+\s", caption.strip()) if s.strip()]
    checks = {
        f"{len(sentences)} sentence(s), expected 2-4": 2 <= len(sentences) <= 4,
        "price mentioned": str(item.get("price", "")) != ""
                           and str(item.get("price")).split(".")[0] in caption,
        "platform mentioned": str(item.get("platform", "")).lower() in caption.lower()
                              and bool(item.get("platform")),
    }
    passed = sum(1 for ok in checks.values() if ok)
    reasons = [name if ok else f"missing: {name}" for name, ok in checks.items()]
    return _conf(passed / len(checks), reasons)


def overall_confidence(parts: list[dict]) -> dict:
    """The run is only as trustworthy as its weakest step, so take the minimum."""
    if not parts:
        return _conf(0.0, ["no scored steps"])
    weakest = min(parts, key=lambda p: p["score"])
    reasons = [f"weakest step: {weakest['score']} ({weakest['label']})"] + weakest["reasons"]
    return _conf(weakest["score"], reasons)
