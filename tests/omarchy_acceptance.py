"""Exercise the Linux binary via MCP stdio in an isolated Omarchy-compatible desktop."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from acceptance import Client, observation, screenshot
from omarchy.session import HERE, dispatch, eventually, events, hypr, isolated, query


def result(client, code):
    return client.run(code)[0]["result"]


def one(client, pid):
    windows = result(client, f"return (await listWindows({{pid:{pid}}})).windows")
    assert len(windows) == 1, windows
    return windows[0]


def tree(client, window):
    return result(client, f"return await readUI({{windowId:{window}}})")


def find(root, title):
    if root.get("title") == title:
        return root
    for item in root.get("children", []):
        if found := find(item, title):
            return found


def reading(client, pid, wid):
    view = tree(client, wid)
    root = view["window"]
    assert root["title"] == "Target" and not view["truncated"], view
    assert view["focused"]["title"] == "Name", view
    assert result(client, "return (await readUI({maxDepth:0})).focused.title") == "Name"
    assert "secret-never-export" not in json.dumps(view)
    password = find(root, "Password")
    assert password["subrole"] == "AXSecureTextField" and "value" not in password, password
    for node in [password, find(root, "Disabled")]:
        client.run(f'return await performUIAction({{target:"{node["target"]}",action:"AXPress"}})',
                   expect_error=True)
    level = find(root, "Level")
    assert "AXSetValue" in level["actions"], level
    value = result(client, f"""
        const target = "{level["target"]}";
        await performUIAction({{target,action:"AXSetValue",value:7}});
        return (await readElement({{target}})).root.value;
    """)
    assert value == 7 and ["level", 7] in events("Target"), value
    group = root["children"][0]
    names = result(client, f"""
        const names=[];
        for await (const row of ui.children({{target:"{group['target']}",pageSize:3}}))
            names.push(row.name);
        return names;
    """)
    assert "Submit" in names and names[-1] == "Canvas", names
    bar = result(client, f"return (await desktop.readMenuBar({{pid:{pid}}})).menuBar")
    assert bar["role"] == "AXMenuBar" and find(bar, "File"), bar
    selected = result(client, f"""
        const {{focused:{{target}}}}=await readUI({{windowId:{wid}}});
        const selection=await desktop.selectText({{target,text:"世界🙂"}});
        await insertText({{target,text:"新名字"}});
        await desktop.selectText({{target,text:"新名字"}});
        const paste=await desktop.paste({{target,text:"new🙂"}});
        return {{range:selection.range,paste,after:(await readElement({{target}})).root.value}};
    """)
    assert selected["range"] == {"location": 6, "length": 4}, selected
    assert selected["after"] == "Hello new🙂" and selected["paste"]["clipboardRestored"], selected
    assert ["text", "Hello new🙂"] in events("Target")
    expired = client.run(f"""
        const target=(await readUI({{windowId:{wid}}})).window.target;
        for (let n=0;n<8;n++) await readUI({{windowId:{wid},maxDepth:0}});
        return await readElement({{target}});
    """, expect_error=True)[0]
    assert "expired" in expired["error"], expired
    print("PASS  AT-SPI window, focus, menu, paging, target lifetime, protected input and Unicode", flush=True)


def capture(client, options):
    reply, content = client.run(f"await observeScreen({json.dumps(options)})")
    frame = observation(reply, content)["viewport"]
    return frame["desktopRect"], screenshot(content, frame["imageIndex"])


def captures(client, binary, window):
    info = result(client, "return await listWindows({})")
    display, = info["displays"]
    assert display["scale"] == 2 and display["bounds"] == [0, 0, 960, 540], display
    bounds = window["bounds"]
    target = {"windowId": window["windowId"]}
    rect, pixels = capture(client, {"target": target})
    assert list(rect[k] for k in ("x", "y", "width", "height")) == bounds, rect
    assert pixels == tuple(d * 2 for d in bounds[2:]), (pixels, bounds)
    rect, pixels = capture(client, {"target": target, "crop": {"x": 5, "y": 7, "width": 80, "height": 40}})
    assert pixels == (160, 80) and rect["x"] == bounds[0] + 5 and rect["y"] == bounds[1] + 7, rect
    region = {"x": 13, "y": 17, "width": 50, "height": 80}
    assert capture(client, {"target": {"region": region}}) == (region, (100, 160))
    for options in ({}, {"target": {"displayId": display["displayId"]}}):
        rect, pixels = capture(client, {**options, "maxDimension": 480})
        assert rect["width"] == 960 and pixels == (480, 270), (rect, pixels)
    # The parent compositor uses the same numeric coordinates. A stale
    # WAYLAND_DISPLAY must not redirect a capture away from the selected IPC instance.
    display_name = os.environ["WAYLAND_DISPLAY"]
    try:
        os.environ["WAYLAND_DISPLAY"] = "wayland-1"
        with Client(binary) as nested:
            assert capture(nested, {"target": target})[1] == tuple(d * 2 for d in bounds[2:])
    finally:
        os.environ["WAYLAND_DISPLAY"] = display_name
    with Client(binary) as other:
        params = {"name": "run", "arguments": {"code": f"await observeScreen({{target:{json.dumps(target)}}})"}}
        jobs = [(c, c.start("tools/call", params)) for c in (client, other)]
        for c, job in jobs:
            reply = c.wait(job)
            assert not reply.get("isError"), reply["content"][0]
            observation(reply["structuredContent"], reply["content"])
    print("PASS  window isolation, two clients, display and region capture, HiDPI coordinates", flush=True)


def address(pid):
    return next(w["address"] for w in query("clients") if w["pid"] == pid)


def move(pid, workspace):
    dispatch(f'hl.dsp.window.move({{window="address:{address(pid)}", workspace="{workspace}", follow=false}})')


def form(client, wid, events_title="Target"):
    reply = result(client, f"""
        return await ui.act({wid}, [{{fill:{{Name:"Ada"}}}}, {{check:"Visible"}},
                        {{press:"Submit",expect:["Submitted Ada"]}}]);
    """)
    assert reply["status"] == "done", reply
    if events_title:
        assert reply["sent"] == 3, reply
        assert ["checked", True] in events(events_title) and ["submitted", "Ada"] in events(events_title)
    assert "Submitted Ada" in result(client, f"return (await ui.page({wid})).text")
    if events_title:
        print("PASS  verified background form edits through ui.act", flush=True)


def capture_during_input(client, wid):
    toggle = find(tree(client, wid)["window"], "Visible")
    assert toggle["value"] is True
    x, y = toggle["position"]["x"] + 9, toggle["position"]["y"] + 9
    reply, content = client.run(f"""
        const screen = observeScreen({{target:{{windowId:{wid}}},durationMs:950,
            intervalMs:100, maxDimension:480, preserveInputBoundaries:true}});
        const before = await screen.started;
        const sent = await pointer({{windowId:{wid},path:[[{x},{y}]],buttons:[0]}});
        await screen.finished;
        return {{before:before.atMs,click:sent.events[0].sentAtMs}};
    """)
    frames = observation(reply, content)["frames"]
    assert len(frames) >= 2 and frames[0]["firstAtMs"] == reply["result"]["before"], frames
    assert frames[0]["firstAtMs"] <= reply["result"]["click"] < frames[-1]["lastAtMs"], reply
    assert all(a["lastAtMs"] < b["firstAtMs"] for a, b in zip(frames, frames[1:])), frames
    assert ["checked", False] in events("Target")
    assert find(tree(client, wid)["window"], "Visible")["value"] is False
    print("PASS  background capture begins before input and retains the later window state", flush=True)


def directed(client, binary, pid, wid, front):
    root = tree(client, wid)["window"]
    button = find(root, "Submit")["position"]
    canvas = find(root, "Canvas")["position"]
    x, y = canvas["x"], canvas["y"]
    start = len(events("Target"))
    result(client, f"""
        await pointer({{windowId:{wid},path:[[{button['x']+24},{button['y']+14}]],buttons:[0]}});
        await pointer({{windowId:{wid},path:[[{x+12},{y+16}],[{x+60},{y+62}]],buttons:[0],durationMs:80}});
        return await scroll({{windowId:{wid},x:{x+70},y:{y+42},events:[{{dy:80}}]}});
    """)
    # The receipt confirms dispatch. GTK processes the Wayland events on
    # its own loop, which may still be draining the drag when the reply arrives.
    eventually(lambda: ["scroll", 70, 42] in events("Target")[start:])
    received = events("Target")[start:]
    for event in (["submitted", "Ada"], ["down", 12, 16], ["motion", 60, 62], ["up", 60, 62], ["scroll", 70, 42]):
        assert event in received, (event, received)
    held = result(client, f"""
        return await keyboard({{pid:{pid},windowId:{wid},hold:true,events:[{{key:"ShiftLeft",down:true}}]}});
    """)
    assert held["windowId"] == wid and held["operation"], held
    end = result(client, f"""
        return await keyboard({{operation:{held['operation']},events:[
            {{key:"KeyR",down:true}},{{key:"KeyR",down:false}},{{key:"ShiftLeft",down:false}}
        ]}});
    """)
    assert not end["held"]["keys"], end
    eventually(lambda: ["release", "Shift_L"] in events("Target"))
    assert ["key", "R"] in events("Target")
    client.run(f'return await keyboard({{pid:{front},windowId:{wid},events:[{{key:"KeyQ",down:true}}]}})',
               expect_error=True)
    client.run(f"""
        const chord = await keyboard({{pid:{pid},hold:true,events:[{{key:"ShiftLeft",down:true}}]}});
        await pointer({{operation:chord.operation,path:[[{x+5},{y+5}],[{x+30},{y+40}]],
                        buttons:[0],hold:true}});
        throw Error("abort gesture");
    """, expect_error=True)
    assert tree(client, wid)["input"]["operation"] is None
    eventually(lambda: ["up", 30, 40] in events("Target"))
    assert ["shift", "motion"] in events("Target")
    gesture = f"return await pointer({{windowId:{wid},path:[[{x+25},{y+30}]],buttons:[0],hold:true}})"
    with Client(binary) as peer:
        receipt = result(peer, gesture)
        assert receipt["held"]["buttons"] == [0], receipt
        peer.process.kill()
        peer.process.wait()
    eventually(lambda: ["up", 25, 30] in events("Target"))
    result(client, gesture.replace("hold:true", "hold:false"))
    print("PASS  directed click, drag, scroll, held modifiers, owner checks and client crash cleanup", flush=True)


def unload(client, pid, wid, plugin):
    result(client, f"""
        return await keyboard({{pid:{pid},hold:true,events:[{{key:"ControlLeft",down:true}}]}});
    """)
    eventually(lambda: ["key", "Control_L"] in events("Target"))
    assert hypr("plugin", "unload", plugin) == "ok"
    eventually(lambda: ["release", "Control_L"] in events("Target"))
    assert not result(client, "return (await listWindows({})).directedInput")
    assert tree(client, wid)["input"]["operation"] is None
    reply = result(client, f"""
        return await ui.act({wid}, [{{fill:{{Name:"Grace"}}}},
                                    {{press:"Submit",expect:["Submitted Grace"]}}]);
    """)
    assert reply["status"] == "done", reply
    text = result(client, f'return (await readWindowText({{windowId:{wid}}})).text')
    assert "Submitted Grace" in text, text
    assert hypr("plugin", "load", plugin) == "ok"
    print("PASS  plugin unload releases input and hidden edits and capture still work", flush=True)


def takeover(client, window):
    wid, pid = window["windowId"], window["pid"]
    held = result(client, f"""
        return await keyboard({{pid:{pid},hold:true,events:[{{key:"ShiftLeft",down:true}}]}});
    """)
    eventually(lambda: ["key", "Shift_L"] in events("Launched"))
    dispatch('hl.dsp.workspace.toggle_special("selvedge")')
    eventually(lambda: one(client, pid)["underUserControl"])
    eventually(lambda: ["release", "Shift_L"] in events("Launched"))
    assert tree(client, wid)["input"]["operation"] is None
    client.run(f'return await pointer({{operation:{held["operation"]}}})', expect_error=True)
    node = find(tree(client, wid)["window"], "Name")
    for action in [
        f'return await keyboard({{pid:{pid},events:[{{key:"KeyE",down:true}}]}})',
        f'return await performUIAction({{target:"{node["target"]}",action:"AXSetValue",value:"Unexpected"}})',
    ]:
        error = client.run(action, expect_error=True)[0]["error"]
        assert "user control" in error, error
    assert find(tree(client, wid)["window"], "Name")["value"] == "Hello 世界🙂"
    dispatch('hl.dsp.workspace.toggle_special("selvedge")')
    eventually(lambda: not one(client, pid)["underUserControl"])
    action = result(client, f'return await ui.act({wid},[{{fill:{{Name:"Resumed"}}}}])')
    assert action["status"] == "done", action
    print("PASS  area takeover releases a held key, pauses edits and preserves observation", flush=True)


def toolkits(session, client):
    for command in (["qml6", HERE / "fixture.qml"], [sys.executable, HERE / "gtk4.py"]):
        app = session.start(*command, QT_LINUX_ACCESSIBILITY_ALWAYS_ON="1", QT_QPA_PLATFORM="wayland",
                            QSG_RHI_BACKEND="software", GSK_RENDERER="cairo")
        eventually(lambda: any(w["pid"] == app.pid for w in query("clients")))
        wid = one(client, app.pid)["windowId"]
        eventually(lambda: find(tree(client, wid)["window"], "Name"))
        move(app.pid, "52")
        target = find(tree(client, wid)["window"], "Visible")
        assert target["role"] == "AXCheckBox" and target["value"] is False, target
        if "AXPress" not in target["actions"]:
            x, y = target["position"]["x"] + 9, target["position"]["y"] + 12
            result(client, f'return await pointer({{windowId:{wid},path:[[{x},{y}]],buttons:[0]}})')
            eventually(lambda: find(tree(client, wid)["window"], "Visible")["value"])
        form(client, wid, events_title=None)
        app.terminate()
        app.wait(timeout=3)
    print("PASS  Qt Quick and GTK 4 window reads, checkbox state, editing and submit", flush=True)
    shared = session.start(sys.executable, HERE / "gtk4.py", SELVEDGE_WEB_APPS="1", GSK_RENDERER="cairo")
    eventually(lambda: sum(w["pid"] == shared.pid for w in query("clients")) == 2)
    for name in ["Mail", "Notes"]:
        windows = result(client, f'return (await listWindows({{bundleId:"Test {name}"}})).windows')
        assert len(windows) == 1 and windows[0]["title"] == name, windows
    print("PASS  distinct Omarchy launcher classes sharing a PID", flush=True)


def launch_and_restore(client, pid, wid, front):
    before = query("cursorpos"), events("Foreground")
    launched = result(client, 'return await desktop.launchApp({name:"Selvedge Launcher"})')
    assert launched == result(client, 'return await desktop.launchApp({bundleId:"Test App"})')
    entry, = result(client, 'return (await listWindows({bundleId:"Test App"})).windows')
    assert entry["pid"] == launched["pid"] and entry["workspace"]["name"] == "special:selvedge", entry
    assert entry["background"] and not entry["onScreen"], entry
    page = result(client, 'return await ui.page({bundleId:"Test App"})')
    assert page["title"] == "Launched" and page["controls"], page
    assert before == (query("cursorpos"), events("Foreground")) and query("activewindow")["pid"] == front
    takeover(client, entry)
    restored = result(client, f'return await desktop.restoreWindow({{windowId:{entry["windowId"]}}})')
    assert restored["status"] == "ready" and one(client, launched["pid"])["onScreen"], restored
    # These are the same tag and move used by omarchy-hyprland-window-minimize.
    dispatch(f'hl.dsp.window.tag({{tag="+omarchy-minimized-from-43",window="address:{address(pid)}"}})')
    move(pid, "special:minimized")
    assert one(client, pid)["minimized"] and tree(client, wid)["windowInput"]["status"] == "unavailable"
    client.run(f'await observeScreen({{target:{{windowId:{wid}}}}})', expect_error=True)
    restored = result(client, f'return await desktop.restoreWindow({{windowId:{wid}}})')
    assert restored["status"] == "ready" and one(client, pid)["workspace"]["id"] == 43, restored
    print("PASS  XDG launch, silent workspace, instance reuse, Omarchy dock and explicit restore", flush=True)


def ambiguity(session, client):
    twins = session.fixture("Twins")
    windows = eventually(lambda: [w for w in query("clients") if w["pid"] == twins]
                         if sum(w["pid"] == twins for w in query("clients")) == 2 else None)
    wid = int(windows[0]["stableId"], 16)
    view = tree(client, wid)
    assert "windowDiagnostics" in view and not view["window"].get("target"), view
    client.run(f"return await ui.page({{pid:{twins}}})", expect_error=True)
    assert result(client, f"return (await ui.page({wid})).controlsUnavailable")
    print("PASS  no guessed AT-SPI target for identical titles in the same process", flush=True)


def ordinary_launch(binary):
    with Client(binary, ["--no-background-display"]) as client:
        workspace = query("activeworkspace")["id"]
        launched = result(client, 'return await desktop.launchApp({bundleId:"Ordinary"})')
        window = one(client, launched["pid"])
        assert window["workspace"]["id"] == workspace and window["onScreen"], window
    print("PASS  opting out of background placement respects the active workspace", flush=True)


def audio(session, binary, model):
    session.audio()
    os.environ["SELVEDGE_WHISPER_MODEL"] = str(model)
    speech = subprocess.check_output([
        "ffmpeg", "-loglevel", "error", "-i", "/usr/share/sounds/alsa/Front_Left.wav",
        "-ac", "2", "-ar", "16000", "-f", "s16le", "-",
    ])
    with Client(binary) as client:
        failed = client.run(f"return await startListening({{pid:{os.getpid()},language:'en'}})", expect_error=True)[0]
        assert "No PipeWire playback stream" in failed["error"], failed
        for command in (["pw-play", "--raw", "--format=s16", "--rate=16000", "--channels=2", "-"],
                        ["pacat", "--raw", "--format=s16le", "--rate=16000", "--channels=2"]):
            with subprocess.Popen(command, stdin=subprocess.PIPE) as player:
                try:
                    player.stdin.write(bytes(32000))
                    player.stdin.flush()
                    time.sleep(.25)
                    code = f"""
                        const started = await startListening({{pid:{player.pid},durationMs:5000,language:'en'}});
                        const batch = await readTranscript({{waitMs:5000}});
                        return {{started,batch,last:await readTranscript({{stop:true}})}};
                    """
                    job = client.start("tools/call", {"name": "run", "arguments": {"code": code}})
                    time.sleep(.55)
                    player.stdin.write(bytes(32000) + speech + bytes(18000) + speech + bytes(50000))
                    player.stdin.flush()
                    reply = client.wait(job, timeout=25)["structuredContent"]
                    assert "result" in reply, reply
                    value = reply["result"]
                    assert value["started"] == {"pid": player.pid, "backend": "whisper"}, value
                    assert value["last"]["finished"], value
                    segments = value["batch"]["segments"] + value["last"]["segments"]
                    text = " ".join(s["text"] for s in segments).lower()
                    assert text.count("front") == 2 and text.count("left") == 2, value
                    assert all(0 <= s["startMs"] < s["endMs"] <= 5000 for s in segments), value
                    print(f"PASS  {command[0]} playback and transcript through final stop", flush=True)
                finally:
                    player.terminate()


def desktop(session, binary, plugin):
    with Client(binary) as client:
        pid = session.fixture("Target")
        wid = one(client, pid)["windowId"]
        eventually(lambda: tree(client, wid)["window"].get("target"))
        reading(client, pid, wid)
        assert not result(client, "return (await listWindows({})).directedInput")
        no_plugin = client.run(f'return await keyboard({{pid:{pid},events:[{{key:"KeyZ",down:true}}]}})',
                               expect_error=True)[0]
        assert "plugin" in no_plugin["error"], no_plugin
        assert hypr("plugin", "load", plugin) == "ok"
        assert result(client, "return (await listWindows({})).directedInput")
        captures(client, binary, one(client, pid))
        front = session.fixture("Foreground", NO_AT_BRIDGE="1")
        move(pid, "43")
        hidden = one(client, pid)
        assert hidden["background"] and not hidden["onScreen"], hidden
        eventually(lambda: query("activewindow").get("pid") == front)
        fallback = result(client, f"return await ui.page({{pid:{front}}})")
        assert fallback.get("source") == "screenText" and "FOREGROUND" in fallback["text"].upper(), fallback
        before = events("Foreground"), query("cursorpos")
        form(client, wid)
        text = result(client, f'return (await readWindowText({{windowId:{wid}}})).text')
        assert "Submitted Ada" in text, text
        capture_during_input(client, wid)
        directed(client, binary, pid, wid, front)
        unload(client, pid, wid, plugin)
        assert before == (events("Foreground"), query("cursorpos")), (before, events("Foreground"))
        assert query("activewindow")["pid"] == front
        print("PASS  OCR fallback, no transient foreground focus loss, no foreground input or cursor movement", flush=True)
        launch_and_restore(client, pid, wid, front)
        ordinary_launch(binary)
        ambiguity(session, client)
        toolkits(session, client)


def locked(session, binary):
    with Client(binary) as client:
        window = result(client, "return (await listWindows({})).windows.find(w=>w.title==='Target')")
        wid, pid = window["windowId"], window["pid"]
        node = find(tree(client, wid)["window"], "Name")
        session.lock()
        for code in (
            "return await listWindows({})",
            f"return await readUI({{windowId:{wid}}})",
            f"return await observeScreen({{target:{{windowId:{wid}}}}})",
            f"""return await performUIAction({{target:"{node['target']}",action:"AXSetValue",value:"Locked"}})""",
            f'return await keyboard({{pid:{pid},events:[{{key:"KeyN",down:true}}]}})',
        ):
            reply = client.run(code, expect_error=True)[0]
            assert "locked" in reply["error"], reply
    print("PASS  compositor lock prevents discovery, capture, editing and key input", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--plugin", type=Path, default=Path("target/selvedge-input.so"))
    parser.add_argument("--model", type=Path, help="Also test native and Pulse audio with an English Whisper model")
    args = parser.parse_args()
    with isolated() as session:
        desktop(session, args.binary.resolve(), args.plugin.resolve())
        if args.model:
            audio(session, args.binary.resolve(), args.model.resolve())
        locked(session, args.binary.resolve())


if __name__ == "__main__":
    main()
