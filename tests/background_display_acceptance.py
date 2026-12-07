"""Check automatic background display placement through MCP on an authorized Mac."""

import argparse
import json
import os
import plistlib
from pathlib import Path
import select
import statistics
import subprocess
import tempfile
import time

from acceptance import Client, result, screenshot


class Fixture:
    def __init__(self, binary, *args):
        self.channels = None
        self.pid = None
        if args[0] == "display":
            self.proc = subprocess.Popen(
                [binary, *map(str, args)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0
            )
            self.input, self.output = self.proc.stdin, self.proc.stdout
        else:
            # LaunchServices respects background activation on packaged apps.
            # A directly executed AppKit fixture can occasionally become active.
            self.channels = tempfile.TemporaryDirectory(prefix="selvedge-display-pipes-")
            root = Path(self.channels.name)
            input_path, output_path = root / "input", root / "output"
            os.mkfifo(input_path, 0o600)
            os.mkfifo(output_path, 0o600)
            self.input = os.fdopen(os.open(input_path, os.O_RDWR), "wb", buffering=0)
            self.output = os.fdopen(os.open(output_path, os.O_RDWR), "rb", buffering=0)
            self.proc = subprocess.Popen([
                "open", "-g", "-n", "-W", "-a", str(binary.parents[2]),
                "--stdin", input_path, "--stdout", output_path, "--stderr", root / "stderr",
                "--args", *map(str, args),
            ])

    def event(self, name):
        deadline = time.monotonic() + 6
        line = bytearray()
        while True:
            if not select.select([self.output], [], [], max(0, deadline - time.monotonic()))[0]:
                raise TimeoutError(name)
            byte = self.output.read(1)
            if not byte:
                raise RuntimeError(f"fixture exited before {name}: {self.proc.poll()}")
            line.extend(byte)
            if byte != b"\n":
                continue
            event = json.loads(line)
            if event["event"] == "ready":
                self.pid = event["pid"]
            if event["event"] == name:
                return event
            line.clear()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        if self.channels:
            self.input.write(b"q")
        self.input.close()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            if self.pid:
                os.kill(self.pid, 15)
            self.proc.kill()
            self.proc.wait(timeout=5)
        finally:
            self.output.close()
            if self.channels:
                self.channels.cleanup()


def node_code(window, title):
    return f"""
        const ui = await readUI({{windowId:{window}}});
        const tree = n => n ? [n, ...(n.children ?? []).flatMap(tree)] : [];
        const button = tree(ui.window).find(n => n.title === {json.dumps(title)});
        if (!button) throw Error("Fixture control unavailable");
    """


def press(client, window, title):
    return result(client, node_code(window, title) + 'return await performUIAction({target:button.target,action:"AXPress"});')


def clip(client, window):
    reply, content = client.run(f"await observeScreen({{target:{{windowId:{window}}}}});")
    assert all(x > 0 for x in screenshot(content, 0))
    return reply["observations"][0]["viewport"]["desktopRect"]


def rect(client, window):
    deadline = time.monotonic() + 3
    while True:
        response = result(client, f"""
            const ui = await readUI({{windowId:{window}}});
            return ui.window?.windowId
                ? {{...ui.window.position,...ui.window.size}}
                : {{pending:ui.windowInput, diagnostics:ui.windowDiagnostics}};
        """)
        if "pending" not in response:
            return response
        assert time.monotonic() < deadline, (window, response)
        time.sleep(.06)


def click(client, window, frame):
    # The fixture puts this control 85 points from the left and 75 points
    # below the window's top edge. Use the original compositor coordinates.
    x, y = frame["x"] + 85, frame["y"] + 75
    return result(client, f"""
        return await pointer({{windowId:{window},path:[[{x},{y}]],buttons:[0]}});
    """)


def repeat_press(client, target):
    return result(client, f"""
        return await performUIAction({{target:{json.dumps(target)},action:"AXPress"}});
    """)


def timing(values):
    return {
        "samples": len(values), "median_ms": round(statistics.median(values), 3),
        "p95_ms": round(sorted(values)[int(.95 * (len(values) - 1))], 3),
    }


def bench(cases, window, fixture, samples=32):
    controls = [
        result(client, node_code(window, "Raise original window") + "return button.target;")
        for client in cases
    ]
    timings = [[] for _ in controls]
    for i in range(samples + 2):
        for j in range(len(controls)):
            index = (i + j) % len(controls)
            start = time.perf_counter()
            repeat_press(cases[index], controls[index])
            elapsed = (time.perf_counter() - start) * 1000
            if i >= 2:
                timings[index].append(elapsed)
            fixture.event("press")
    return [timing(values) for values in timings]


def overlaps(rect, bounds):
    x, y, width, height = bounds
    return rect["x"] < x + width and x < rect["x"] + rect["width"] and rect["y"] < y + height and y < rect["y"] + rect["height"]


def run(binary, fixture, topology):
    display = topology["id"]
    # Use an ordinary visible target for timing, including the complete MCP call.
    with Fixture(fixture, "visible", display) as app:
        target = app.event("ready")
        assert target["inside"], target
        window = target["id"]
        with Client(binary) as enabled, Client(binary, ["--no-background-display"]) as disabled:
            first = rect(enabled, window)
            enabled_time, disabled_time = bench([enabled, disabled], window, app)
            print(json.dumps({"visible_enabled": enabled_time, "visible_disabled": disabled_time}), flush=True)
            assert rect(enabled, window) == first, (first, rect(enabled, window))

    # A fully covered window must also stay put when the same process has
    # another visible window in the user's layout.
    with Fixture(fixture, "with-peer", display) as app, Client(binary) as client:
        handles = app.event("ready")
        assert handles["inside"], handles
        window, peer = handles["id"], handles["peer"]
        with Fixture(fixture, "cover", display) as cover:
            covered_by = cover.event("ready")
            assert covered_by["inside"], covered_by
            before, sibling = rect(client, window), rect(client, peer)
            press(client, window, "Raise original window")
            app.event("press")
            assert rect(client, window) == before and rect(client, peer) == sibling

    # A full-alpha window with transparent content is not valid cover.
    with Fixture(fixture, "target", display) as app, Client(binary) as client:
        target = app.event("ready")
        assert target["inside"], target
        window = target["id"]
        with Fixture(fixture, "transparent-cover", display) as cover:
            covering = cover.event("ready")
            assert covering["inside"], covering
            before = rect(client, window)
            press(client, window, "Raise original window")
            app.event("press")
            assert rect(client, window) == before

    # The old point is still usable on the first request which places a
    # window. Both its ID and the actual recipient of the press are checked.
    with Fixture(fixture, "target", display) as app, Client(binary) as client:
        target = app.event("ready")
        assert target["inside"], target
        window = target["id"]
        with Fixture(fixture, "cover", display) as cover:
            covered_by = cover.event("ready")
            assert covered_by["inside"], covered_by
            before = rect(client, window)
            assert clip(client, window) == before, "A read-only call moved the target"
            start = time.perf_counter()
            try:
                click(client, window, before)
            except AssertionError:
                print("Failed placement", before, rect(client, window), flush=True)
                raise
            first_isolated = (time.perf_counter() - start) * 1000
            app.event("press")
            moved = clip(client, window)
            assert any(overlaps(before, screen) for screen in topology["bounds"]), before
            assert not any(overlaps(moved, screen) for screen in topology["bounds"]), (before, moved)
            click(client, window, before)
            app.event("press")
            isolated_time, = bench([client], window, app)
            press(client, window, "Open panel")
            panel = app.event("panel")["id"]
            panel_frame = clip(client, panel)
            # Default placement is expected on the same dedicated display,
            # not at the fixture's centering coordinates on the main screen.
            assert not any(overlaps(panel_frame, screen) for screen in topology["bounds"]), panel_frame
            recovered = result(client, f"return await desktop.restoreWindow({{windowId:{window}}});")
            assert recovered["status"] == "ready", recovered
            assert rect(client, window) == before, (rect(client, window), before)
    return {"visible_enabled": enabled_time, "visible_disabled": disabled_time,
            "first_isolated_ms": round(first_isolated, 3), "isolated": isolated_time}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="selvedge-display-acceptance-") as tmp:
        contents = Path(tmp) / "SelvedgeFixture.app" / "Contents"
        fixture = contents / "MacOS" / "fixture"
        fixture.parent.mkdir(parents=True)
        (contents / "Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": "dev.selvedge.background-display-fixture",
            "CFBundleExecutable": "fixture",
            "CFBundlePackageType": "APPL",
            "LSUIElement": True,
        }))
        subprocess.run(["clang", "-fobjc-arc", "-framework", "Cocoa", "-framework", "ApplicationServices",
                        str(Path(__file__).with_name("BackgroundDisplayFixture.m")), "-o", fixture], check=True)
        with Fixture(fixture, "display") as display:
            report = run(str(options.binary.resolve()), fixture, display.event("display"))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
