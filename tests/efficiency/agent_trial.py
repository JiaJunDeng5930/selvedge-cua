"""Run one independent Codex trial against a fresh, background AppKit fixture.

Use the same client, model, approval mode and seed for both binaries. The
protected desktop interaction is limited by the task instructions to this
fixture. The JSONL output contains the agent's actual calls and final reply.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time


def task(case, window, pid):
    window_name = "Selvedge Stock Review" if case == "stock" else "Selvedge Revision Board"
    target = f"{window_name}, windowId {window} (pid {pid})"
    if case == "stock":
        return (f"Use only the stock_desktop MCP run tool to complete the review in the macOS window "
                f"named {window_name} (windowId {window}, pid {pid}). For each item choose Restock if the "
                "listing is active and on-hand quantity minus reserved quantity is below the reorder point, "
                "otherwise choose Keep. Finish all items and report the receipt displayed in the app. "
                "Work efficiently. Do not use shell, files or other tools to interact with the app.")
    if case == "audit":
        return (f"Use only the stock_desktop MCP run tool on {target}. Audit every revision of the "
                "availability list. Load each next revision in order until revision 8 and report every "
                "SKU whose available quantity changed, with revision, previous quantity and new quantity. "
                "Preserve all changes. Work efficiently. Do not use shell, files or other tools to interact with the app.")
    return (f"Use only the stock_desktop MCP run tool on {target}. Count all the SKU entries in the "
            "current revision and sum their available quantities. Also report the first and last SKU "
            "and their quantities. Include items below the fold; leave the revision unchanged. Work "
            "efficiently. Do not use shell or files to interact with the app.")


def report(events, case, seed, app):
    usage, answer, calls = {}, "", 0
    with events.open() as stream:
        for line in stream:
            event = json.loads(line)
            if event["type"] == "turn.completed":
                usage = event["usage"]
            if event["type"] != "item.completed":
                continue
            item = event["item"]
            if item["type"] == "agent_message":
                answer = item["text"]
            if item["type"] == "mcp_tool_call":
                calls += 1
    if case == "stock":
        records = app["records"]
        restocked = sum(record["choice"] == "Restock" for record in records)
        expected = f"SR-{seed}-16-{restocked}"
        complete = (len(records) == 16 and all(record["correct"] for record in records)
                    and expected in answer)
    elif case == "audit":
        expected = sorted(tuple(edit[k] for k in ("revision", "sku", "before", "after"))
                          for edit in app["changes"])
        rows = re.findall(r"^\|\s*([0-9]+)\s*\|\s*([0-9]+)\s*\|\s*([0-9]+)\s*\|\s*([0-9]+)\s*\|$", answer, re.M)
        complete = (app["revision"] == 8 and len(expected) == 24
                    and sorted(tuple(map(int, row)) for row in rows) == expected)
    else:
        expected = dict(count=app["count"], sum=app["sum"], first=[31000, app["first"]],
                        last=[30999 + app["count"], app["last"]])
        numbers = {int(n.replace(",", "")) for n in re.findall(r"[0-9]+(?:,[0-9]{3})*", answer)}
        complete = (app["revision"] == 0 and
                    all(v in numbers for v in (expected["count"], expected["sum"], *expected["first"], *expected["last"])))
    return dict(usage=usage, calls=calls, answer=answer, expected=expected,
                formatCheck="matched" if complete else "compare final answer with expected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("case", choices=["stock", "audit", "large"])
    parser.add_argument("output", type=Path, help="A new directory for this trial")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--items", type=int, default=1360, help="Inventory size for the large-list case")
    parser.add_argument("--model", help="Override the client default in both arms")
    args = parser.parse_args()
    if args.items < 1:
        parser.error("--items must be positive")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        work = root / "empty"
        work.mkdir()
        source = "StockReview.swift" if args.case == "stock" else "RevisionBoard.swift"
        fixture = root / "fixture"
        subprocess.run(["swiftc", Path(__file__).with_name(source), "-o", fixture], check=True)
        log = output / "application.json"
        fixture_args = [fixture, log, str(args.seed)]
        if args.case == "large":
            fixture_args.append(str(args.items))
        process = subprocess.Popen(fixture_args)
        try:
            deadline = time.monotonic() + 10
            while not log.exists():
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("Background test window did not start")
                time.sleep(.05)
            info = json.loads(log.read_text())
            prompt = task(args.case, info["windowId"], info["pid"])
            cmd = ["codex", "exec", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check",
                   "--approve-for-me", "-C", str(work), "-c",
                   "mcp_servers.stock_desktop.command=" + json.dumps(str(args.binary.resolve())),
                   "-c", "features.shell_tool=false", "--json"]
            if args.model:
                cmd.extend(["--model", args.model])
            start = time.monotonic()
            with (output / "events.jsonl").open("w") as stdout, (output / "stderr.log").open("w") as stderr:
                result = subprocess.run([*cmd, prompt], stdout=stdout, stderr=stderr, timeout=600)
            elapsed = time.monotonic() - start
            summary = report(output / "events.jsonl", args.case, args.seed, json.loads(log.read_text()))
            print(json.dumps(dict(returncode=result.returncode, seconds=elapsed, **summary),
                             ensure_ascii=False, indent=2))
            result.check_returncode()
        finally:
            process.terminate()
            process.wait(timeout=5)


if __name__ == "__main__":
    main()
