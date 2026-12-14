#!/usr/bin/env python3
"""Make a usage.json from the gateway's usage log.

The event's own `harness usage` reads Claude Code and Codex session logs only. The seats of this
factory run on OpenCode through tools/gateway_proxy.py, which records the model that answered and the
token counts of each call (--usage-log). This script sums that file per model in the same shape
`harness usage` writes: input, cache_write, cache_read and output tokens, with the first and last time.

Usage: python3 tools/usage_json.py LOG --workspace PATH --out usage.json [--since TIME] [--until TIME] [--seats N]

Times are UTC, like the log ("2026-12-15T00:00:00Z"). "input" is the prompt tokens that were neither read from nor written to the cache;
"cache_read" and "cache_write" are the cached parts the engine reports. "sessions" is the
number of seats (--seats, default 4). Each model also carries "calls" and "cost_usd", the engine's own figure.
"""
import argparse
import json
import sys


def summarise(lines, since="", until="", seats=4):
    models = {}
    for line in lines:
        line = line.strip()
        if not line:
            continue
        call = json.loads(line)
        at = call.get("t", "")
        if (since and at < since) or (until and at > until):
            continue
        model = call.get("served") or call.get("requested") or "unknown"
        entry = models.setdefault(model, {"input": 0, "cache_write": 0, "cache_read": 0, "output": 0,
                                          "first": at, "last": at, "sessions": seats, "calls": 0, "cost_usd": 0.0})
        cached = call.get("cached_tokens") or 0
        written = call.get("cache_write_tokens") or 0
        entry["input"] += max((call.get("prompt_tokens") or 0) - cached - written, 0)
        entry["cache_read"] += cached
        entry["cache_write"] += written
        entry["output"] += call.get("completion_tokens") or 0
        entry["calls"] += 1
        entry["cost_usd"] = round(entry["cost_usd"] + (call.get("cost_usd") or 0.0), 6)
        entry["first"], entry["last"] = min(entry["first"], at), max(entry["last"], at)
    return models


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("log")
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--since", default="")
    parser.add_argument("--until", default="")
    parser.add_argument("--seats", type=int, default=4)
    args = parser.parse_args(argv)
    with open(args.log, encoding="utf-8") as handle:
        models = summarise(handle, args.since, args.until, args.seats)
    document = {"workspace": args.workspace, "sessions": args.seats, "models": models}
    with open(args.out, "w", encoding="utf-8") as out:
        json.dump(document, out, indent=2)
        out.write("\n")
    for model, entry in models.items():
        print("%s: %d calls, %d output tokens, US$%.4f" % (model, entry["calls"], entry["output"], entry["cost_usd"]), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
