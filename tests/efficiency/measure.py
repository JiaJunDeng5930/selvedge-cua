"""Compare complete read-only MCP workloads on an immutable AppKit price list.

Run on an authorized macOS desktop. Pass an old and a current executable.
The native-reads comparison sends one independently chosen question at a time.
The caller-cache control gives the old implementation all questions' source
data in one read. Each strategy is checked against all expected answers.
"""
import argparse
import base64
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from acceptance import Client, png_attachments, screenshot


@contextmanager
def board(fixture, root, seed, count=120):
    log = root / f"board-{count}.json"
    process = subprocess.Popen([fixture, log, str(seed), str(count)])
    try:
        deadline = time.monotonic() + 8
        while not log.exists():
            if process.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError("Background price list did not open")
            time.sleep(.05)
        yield json.loads(log.read_text())["windowId"]
    finally:
        process.terminate()
        process.wait(timeout=5)


def measured(client, code, metrics):
    reply = client.run(code)[0]
    metrics["calls"] += 1
    metrics["replyBytes"] += len(json.dumps(reply, ensure_ascii=False, separators=(",", ":")).encode())
    metrics["codeBytes"] += len(code.encode())
    return reply["result"]


def measure(binary, window, seed, strategy):
    indices = [(17 + 47 * i) % 120 for i in range(32)]
    answers = []
    metrics = dict(calls=0, replyBytes=0, codeBytes=0)
    with Client(binary) as client:
        # AppKit can issue a compositor ID before it publishes the AX tree.
        ready = client.run(f"""return (await waitForUI({{windowId:{window},maxNodes:20,maxDepth:5,
            fields:["value"],timeoutMs:8000}}, u=>JSON.stringify(u.window).includes("SKU "))).status""")[0]
        assert ready["result"] == "matched", ready
        start = time.perf_counter()
        if strategy == "retained":
            snapshot = measured(client, f"return (await ui.capture({{windowId:{window}}})).snapshot", metrics)
            assert snapshot, "Window did not match"
        read = f"""
          const s=await readUI({{windowId:{window},maxDepth:12,maxNodes:500,fields:["value"]}});
          const rows=[];
          function visit(n) {{
            if (!n) return;
            if (typeof n.value === "string" && n.value.startsWith("SKU ")) rows.push(n.value);
            for (const child of n.children) visit(child);
          }}
          visit(s.window);
        """
        if strategy == "caller-cache":
            rows = measured(client, read + "return rows", metrics)
        for i in indices:
            prefix = f"SKU {31000 + i} ·"
            if strategy == "caller-cache":
                answers.append(next(r for r in rows if r.startswith(prefix)))
            elif strategy == "retained":
                answers.append(measured(client, f"return (await ui.read({{snapshot:{json.dumps(snapshot)},text:{json.dumps(prefix)}}})).rows[0].name", metrics))
            else:
                answers.append(measured(client, read + f"return rows.find(s=>s.startsWith({json.dumps(prefix)}))", metrics))
        metrics["seconds"] = round(time.perf_counter() - start, 3)
        expected = [f"SKU {31000 + i} · available {(37 * i + seed) % 97}" for i in indices]
        assert answers == expected, (strategy, next((a, b) for a, b in zip(answers, expected) if a != b))
        metrics["answers"] = len(answers)
        return metrics


def screen_detail(binary, window):
    with Client(binary) as client:
        label = client.run(f'return (await ui.read({{windowId:{window},name:"Revision 0 of 8",bounds:true}})).rows[0].bounds')[0]["result"]
        def capture(**options):
            args = json.dumps(dict(target={"windowId": window}, **options))
            reply, content = client.run(f"await observeScreen({args})")
            return (screenshot(content, 0), reply["observations"][0]["viewport"]["desktopRect"],
                    base64.b64decode(png_attachments(content)[0]["data"]))
        full_size, rect, full = capture()
        roi = dict(x=label[0]-rect["x"], y=label[1]-rect["y"], width=56, height=24)
        detail_size, detail_rect, detail = capture(crop=roi)
        sx, sy = full_size[0] / rect["width"], full_size[1] / rect["height"]
        x = round((detail_rect["x"] - rect["x"]) * sx)
        y = round((detail_rect["y"] - rect["y"]) * sy)
        w, h = detail_size
        assert abs(detail_rect["x"]-label[0]) <= 1/sx and abs(detail_rect["y"]-label[1]) <= 1/sy
        assert abs(w - 56*sx) <= 2 and abs(h - 24*sy) <= 2
        def pixels(png, *options):
            return subprocess.run(["magick", "png:-", *options, "-depth", "8", "rgba:-"],
                                  input=png, capture_output=True, check=True).stdout
        actual = pixels(detail)
        expected = pixels(full, "-crop", f"{w}x{h}+{x}+{y}", "+repage")
        assert actual == expected and len(actual) == w*h*4, "ROI differs from the full-resolution pixels"
        colors = len({actual[i:i+4] for i in range(0, len(actual), 4)})
        assert colors > 1, "ROI did not contain the label"
        return dict(full=full_size, detail=detail_size, matchingPixels=w*h, colors=colors)


def inventory(binary, window, expected):
    with Client(binary) as client:
        reply = client.run(f"""
            const view = await ui.wait({{windowId:{window},role:"AXScrollArea",timeoutMs:8000}},
                v => v.rows.some(r => r.childCount > 500));
            const target = view.ui.rows.find(r => r.childCount > 500).target;
            const rows = new Map(); let sum = 0;
            for await (const row of ui.children({{target,pageSize:80}})) {{
                const match = /^SKU ([0-9]+) · available ([0-9]+)$/.exec(row.name);
                if (!match) continue;
                if (rows.has(match[1])) throw Error("duplicate SKU");
                sum += Number(match[2]); rows.set(match[1],Number(match[2]));
            }}
            return {{count:rows.size,sum,first:[...rows][0],last:[...rows].at(-1)}};
        """)[0]["result"]
        assert reply == dict(count=expected["count"], sum=expected["sum"],
                             first=["31000", expected["first"]],
                             last=[str(31000+expected["count"]-1), expected["last"]]), reply
        return reply


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    parser.add_argument("--fixture", type=Path, help="An already compiled RevisionBoard.swift")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as path:
        root = Path(path)
        fixture = args.fixture or root / "board"
        if not args.fixture:
            subprocess.run(["swiftc", Path(__file__).with_name("RevisionBoard.swift"), "-o", fixture], check=True)
        with board(fixture, root, 17) as window:
            report = {strategy: measure(binary.resolve(), window, 17, strategy)
                      for strategy, binary in (("live", args.old), ("retained", args.new), ("caller-cache", args.old))}
            report["windowPngDimensions"] = screen_detail(args.new.resolve(), window)
        with board(fixture, root, 83, 1360) as window:
            report["inventory"] = inventory(args.new.resolve(), window, json.loads((root / "board-1360.json").read_text()))
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
