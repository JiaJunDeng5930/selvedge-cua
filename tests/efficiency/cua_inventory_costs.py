"""Summarize indexed Codex CUA calls and their full response usage.

The JSONL index uses kind=cua, cid (call ID), ts, end, code, and path to
the original rollout. Rows duplicated by chat forks share their call ID.
"""

import argparse
import collections
import json
import re
import statistics
from datetime import datetime
from pathlib import Path

from compression import zstd

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("index", type=Path)
options = parser.parse_args()
with options.index.open() as index:
    rows = [json.loads(line) for line in index]
paths = sorted({r["path"] for r in rows if r.get("kind") == "cua"})
sites = {}
for r in rows:
    if r.get("kind") == "cua" and (
        r["cid"] not in sites or ("end" in r and "end" not in sites[r["cid"]])
    ):
        sites[r["cid"]] = r


def group(code):
    f = set(re.findall(r"\.(\w+)\s*\(", code))
    read = bool(f & {"getAXState", "domSnapshot", "getScreenshot", "screenshot"})
    edit = bool(f & {"fill", "typeText", "insertText", "setValue", "selectOption", "check", "uncheck"})
    act = edit or bool(
        f
        & {
            "click",
            "dblclick",
            "press",
            "pressKey",
            "scroll",
            "drag",
            "move",
            "goto",
            "navigate",
            "reload",
        }
    )
    scope = bool(
        f
        & {
            "getApp",
            "getTab",
            "getState",
            "createBrowserTab",
            "getBrowser",
            "listWindows",
            "getWindow",
            "listTabs",
        }
    )
    if edit:
        return "explicit field edit"
    if read and act:
        return "action with an explicit observation"
    if read:
        return "explicit observation without a recognized action"
    if scope:
        return "scope selection or inventory"
    if act:
        return "other recognized action"
    return "other or indirect"


categories = {cid: group(r["code"]) for cid, r in sites.items()}
times = collections.defaultdict(list)
groups = collections.defaultdict(lambda: [0] * 4)
observed = set()
for cid, r in sites.items():
    if r.get("end"):
        a = datetime.fromisoformat(r["ts"])
        b = datetime.fromisoformat(r["end"])
        times[categories[cid]].append((b - a).total_seconds())
for path in paths:
    batch = []
    with (zstd.open if path.endswith(".zst") else open)(path, "rb") as f:
        for line in f:
            if not any(
                obj in line
                for obj in (
                    b"token_usage_record",
                    b"function_call",
                    b"custom_tool_call",
                    b"task_started",
                )
            ):
                continue
            v = json.loads(line)
            p = v["payload"]
            kind = p.get("type")
            if v["type"] == "event_msg" and kind == "task_started":
                batch = []
            if v["type"] == "response_item" and kind in ("function_call", "custom_tool_call"):
                batch.append(p.get("call_id"))
            if v["type"] != "token_usage_record":
                continue
            ids = batch
            batch = []
            if len(ids) != 1 or ids[0] not in categories or p["response_id"] in observed:
                continue
            observed.add(p["response_id"])
            a = groups[categories[ids[0]]]
            u = p["usage"]
            for j, value in enumerate(
                [1, u["input_tokens"], u["input_tokens"] - u["cached_input_tokens"], u["output_tokens"]]
            ):
                a[j] += value
out = {}
for cat, count in collections.Counter(categories.values()).items():
    ts = times[cat]
    out[cat] = {
        "uniqueCalls": count,
        "pairedCalls": len(ts),
        "medianSeconds": round(statistics.median(ts), 3) if ts else None,
        "summedSeconds": round(sum(ts), 1),
        "responseCountInputUncachedOutput": groups[cat],
    }
print(json.dumps(out, indent=2))
