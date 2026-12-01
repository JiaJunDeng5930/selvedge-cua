"""Attribute completed Codex turns to recorded tool intervals and model responses."""

import argparse
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path


def classify(call, sites):
    name = call.get("name", "")
    namespace = call.get("namespace", "")
    code = call.get("input", call.get("arguments", ""))
    if "cua_repl" in namespace + name:
        engine = "Codex CUA"
    elif (
        call["call_id"] in sites
        or "mcp__selvedge_cua_mcp" in namespace + name
        or "mcp__selvedge_cua_mcp__run(" in code
        or re.search(r"""eval\(load\(["'](?:runner|sel-flow|sel-runner)""", code)
    ):
        engine = "Selvedge/host"
    elif name in ("wait", "sleep") or ("clock" in namespace and "sleep" in name):
        return "yield/wait"
    else:
        return "other tools"
    if re.search(
        r"\b(?:performUIAction|pointer|keyboard|insertText|paste|click|pressKey|fill|press|scroll|typeText|selectOption)\s*\(",
        code,
    ):
        return engine + " action or mixed"
    if re.search(
        r"\b(?:readUI|observeScreen|getAXState|domSnapshot|getScreenshot|snapshot|listTabs|listWindows)\s*\(",
        code,
    ):
        return engine + " observe/discover"
    return engine + " helper/other"


def union(spans):
    total = end = 0
    for a, b in sorted(spans):
        total += max(0, b - max(a, end))
        end = max(end, b)
    return round(total, 1)


def measure(stream, selected, sites):
    turn = 0
    active = False
    seen, batch, pending = set(), [], {}
    counts, seconds = Counter(), Counter()
    spans, waits = [], []
    groups = defaultdict(lambda: [0, 0, 0, 0])
    active_seconds = 0
    for line in stream:
        event = json.loads(line)
        p = event["payload"]
        kind = p.get("type")
        if event["type"] == "event_msg" and kind == "task_started":
            turn += 1
            active = turn in selected
            batch, pending = [], {}
        if not active:
            continue
        t = datetime.fromisoformat(event["timestamp"]).timestamp()
        if event["type"] == "event_msg" and kind == "task_complete":
            active_seconds += p["duration_ms"] / 1000
            active = False
        elif event["type"] == "response_item" and kind in ("function_call", "custom_tool_call"):
            category = classify(p, sites)
            batch.append(category)
            pending[p["call_id"]] = (t, category)
        elif event["type"] == "response_item" and kind in (
            "function_call_output",
            "custom_tool_call_output",
        ):
            start = pending.pop(p.get("call_id"), None)
            if start:
                a, category = start
                spans.append((a, t))
                if category == "yield/wait":
                    waits.append((a, t))
                counts[category] += 1
                seconds[category] += t - a
        elif event["type"] == "token_usage_record" and p["response_id"] not in seen:
            seen.add(p["response_id"])
            cats = set(batch)
            group = (
                next(iter(cats))
                if len(cats) == 1
                else ("multiple tool classes" if cats else "no tool call")
            )
            u = p["usage"]
            values = [
                1,
                u["input_tokens"],
                u["input_tokens"] - u["cached_input_tokens"],
                u["output_tokens"],
            ]
            groups[group] = [a + b for a, b in zip(groups[group], values)]
            batch = []
    return {
        "turns": sorted(selected),
        "activeSeconds": round(active_seconds, 1),
        "toolSeconds": union(spans),
        "explicitWaitSeconds": union(waits),
        "responses": groups,
        "toolCounts": counts,
        "callSeconds": {k: round(v, 1) for k, v in seconds.items()},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rollout", type=Path)
    parser.add_argument("--turns", required=True, help="Comma-separated one-based turn numbers")
    parser.add_argument(
        "--selvedge-call-ids", type=Path, help="Optional JSON list of resolved call IDs for wrappers"
    )
    options = parser.parse_args()
    sites = set()
    if options.selvedge_call_ids:
        sites = {
            x if isinstance(x, str) else x["id"]
            for x in json.loads(options.selvedge_call_ids.read_text())
        }
    opener = open
    if options.rollout.suffix == ".zst":
        from compression import zstd

        opener = zstd.open
    with opener(options.rollout, "rb") as stream:
        print(json.dumps(measure(stream, set(map(int, options.turns.split(","))), sites), indent=2))
