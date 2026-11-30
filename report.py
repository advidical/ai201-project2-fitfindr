#!/usr/bin/env python3
"""
Read logs/fitfindr.jsonl and say what happened.

    python report.py              every run in the log
    python report.py --last 5     only the most recent five runs
    python report.py --run run_ab12cd34ef56

For each run: when it started, how long it took, the status, the overall
confidence and the reasons for it, the time spent in each step, and any errors.
Then a summary across the runs shown.

Every line in the log is JSON (see obs.py). This script only reads them.
"""

import argparse
import json
import statistics
import sys
from collections import defaultdict

import config


def _load(path):
    records = []
    if not path.exists():
        return records
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # a torn line from a killed process is not a reason to stop
    return records


def _group(records):
    by_run = defaultdict(list)
    for rec in records:
        if rec.get("run_id"):
            by_run[rec["run_id"]].append(rec)
    return by_run


def _fmt_conf(conf):
    if not conf:
        return "n/a"
    return f"{conf.get('score')} ({conf.get('label')})"


def _print_run(run_id, recs):
    finish = next((r for r in recs if r["event"] == "run.finish"), None)
    start = next((r for r in recs if r["event"] == "run.start"), None)
    if finish is None:
        print(f"{run_id}  (no run.finish record, the process may have died mid-run)")
        return

    query = (start or {}).get("input", {}) or {}
    query = query.get("query") if isinstance(query, dict) else finish.get("input")
    print(f"{run_id}  {finish['timestamp']}  status={finish['status']}  "
          f"total={finish.get('duration_ms')} ms  confidence={_fmt_conf(finish.get('confidence'))}")
    print(f"  query:      {query}")

    steps = [r for r in recs if r["event"] == "step"]
    for s in steps:
        conf = _fmt_conf(s.get("confidence")) if s.get("confidence") else "-"
        print(f"  step:       {s.get('step'):<20} {str(s.get('duration_ms')):>8} ms  "
              f"status={s['status']:<6} confidence={conf}")
        if s.get("note"):
            print(f"              note: {s['note']}")
        if s.get("error"):
            print(f"              error: {s['error']['type']}: {s['error']['message']}")

    conf = finish.get("confidence") or {}
    for reason in conf.get("reasons", []):
        print(f"  why:        {reason}")

    errors = [r for r in recs if r.get("status") == "error" or r.get("error")]
    if errors:
        print(f"  errors:     {len(errors)}")
        for e in errors:
            err = e.get("error") or {}
            print(f"    - {e['timestamp']} [{e['component']}] {e['event']}: "
                  f"{err.get('type')}: {err.get('message')}")
    print()


def _summary(by_run, all_records):
    finishes = [next(r for r in recs if r["event"] == "run.finish")
                for recs in by_run.values()
                if any(r["event"] == "run.finish" for r in recs)]
    if not finishes:
        print("No finished runs in the log yet.")
        return

    counts = defaultdict(int)
    for f in finishes:
        counts[f["status"]] += 1
    totals = sorted(f["duration_ms"] for f in finishes if f.get("duration_ms") is not None)
    scores = [f["confidence"]["score"] for f in finishes if f.get("confidence")]

    print("── summary ──")
    print(f"runs:         {len(finishes)}  "
          + "  ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    if totals:
        p50 = statistics.median(totals)
        p95 = totals[min(len(totals) - 1, int(round(0.95 * (len(totals) - 1))))]
        print(f"total time:   p50={p50:.0f} ms  p95={p95:.0f} ms  "
              f"min={totals[0]:.0f} ms  max={totals[-1]:.0f} ms")
    if scores:
        print(f"confidence:   mean={statistics.mean(scores):.2f}  "
              f"min={min(scores):.2f}  max={max(scores):.2f}")

    model_calls = [r for r in all_records if r["event"] == "model.call"]
    cache = sum(1 for r in model_calls if r["status"] == "cache_hit")
    failed = sum(1 for r in model_calls if r["status"] == "error")
    limited = sum(1 for r in all_records if r["event"] == "model.rate_limited")
    print(f"model calls:  {len(model_calls)} logged  ({cache} from cache, "
          f"{failed} failed, {limited} rate-limit retries)")

    http = [r for r in all_records if r["event"] == "http.request"]
    if http:
        http_fail = sum(1 for r in http if r["status"] == "error")
        print(f"http:         {len(http)} requests, {http_fail} with an error status")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--last", type=int, help="only the most recent N runs")
    parser.add_argument("--run", help="only this run id")
    args = parser.parse_args(argv)

    records = _load(config.LOG_FILE)
    if not records:
        print(f"No log yet at {config.LOG_FILE}. Run `python app.py ask '...'` first.")
        return 0

    by_run = _group(records)
    order = sorted(by_run, key=lambda rid: min(r["timestamp"] for r in by_run[rid]))
    if args.run:
        order = [rid for rid in order if rid == args.run]
        if not order:
            print(f"No run with id {args.run} in the log.")
            return 1
    if args.last:
        order = order[-args.last:]

    for rid in order:
        _print_run(rid, sorted(by_run[rid], key=lambda r: r["timestamp"]))
    _summary({rid: by_run[rid] for rid in order}, records)
    return 0


if __name__ == "__main__":
    sys.exit(main())
