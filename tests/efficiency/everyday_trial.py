"""Run and independently score a complete everyday task on fresh WebKit windows."""

import argparse
import json
import plistlib
import subprocess
import tempfile
import time
from pathlib import Path
from threading import Thread


def brief(case, seed):
    if case == "cloze":
        return "Read the passage at Reading exercise, choose the best option for each of the four blanks, submit once and report the score and receipt."
    if case == "calendar":
        return (
            "Register once for the two workshops in Enrollment. Use the finalized schedule to create "
            "both events in Calendar, with the correct date, start time, room and a 90-minute alert. "
            "Report the registration receipt, both calendar receipts, and the two event names."
        )
    if case == "questionnaire":
        if seed >= 80:
            return "Read the passage in Reading review. Answer all five statements from the passage, submit once, then report your score and receipt."
        return "Read Changes at the ferry. Answer all five statements using the passage, submit once, and report your score and receipt."
    if case == "packet":
        return "Read the four open Reading file windows. Each contains one short passage. Answer each question according to its passage. Report all four completion receipts."
    if case == "reading":
        return (
            "At Reading desk, read each passage and select the answer best supported by the text. "
            "Finish all four passages and report the receipt."
        )
    if case == "form":
        return (
            f"At Visitor registration, register Robin Ellis from North Point. Email "
            f"robin{seed}@example.test, visit purpose Design review, on-site access required, "
            f"access reference G-{seed}. Check the review, confirm once and report the receipt."
        )
    return (
        "Open Dispatch inbox, read the current handoff and its updates, then enter the confirmed "
        "visit in Planning. Leave the archive untouched. Report the saved booking, room, arrival, host and receipt."
    )


def score(state, case, seed, message):
    events = state["events"]
    if case == "cloze":
        wanted = [
            "before",
            "floats",
            "a broken latch" if seed % 2 == 0 else "an extra inspection",
            "after",
        ]
        return (
            events == [{"cloze": wanted, "correct": 4}]
            and state["receipt"] in message
            and any(s in message.lower() for s in ("4/4", "4 out of 4", "4 of 4", "满分", "四题全对"))
        )
    if case == "calendar":
        expected = [
            {
                "title": "Field notes",
                "date": f"2031-05-{10 + seed % 9}",
                "time": "10:30",
                "room": "Maple",
                "alert": "90",
            },
            {
                "title": "Source review",
                "date": f"2031-05-{11 + seed % 9}",
                "time": "14:15",
                "room": "Cedar",
                "alert": "90",
            },
        ]
        actual = [e["calendar"] for e in events if "calendar" in e]
        return (
            sum(e.get("registered", False) for e in events) == 1
            and len(actual) == 2
            and all(e in actual for e in expected)
            and all(
                receipt in message
                for receipt in [
                    f"EN-{seed}",
                    f"CAL-{seed}-1",
                    f"CAL-{seed}-2",
                    "Field notes",
                    "Source review",
                ]
            )
        )
    if case == "questionnaire":
        graded = [e for e in events if "answers" in e]
        museum = seed >= 80 and seed % 2 != 0
        expected = [
            "No",
            "Yes" if museum or seed % 2 == 0 else "No",
            "No",
            "Yes",
            "No" if museum else "Yes",
        ]
        reported = any(
            mark in message.lower() for mark in ("5/5", "5 out of 5", "5 of 5", "满分", "五题全对")
        )
        return (
            len(graded) == 1
            and graded[0]["correct"] == 5
            and graded[0]["answers"] == expected
            and reported
            and state["receipt"] in message
        )
    if case == "packet":
        decisions = [e for e in events if "page" in e]
        finished = {e["desk"] for e in events if e.get("complete")}
        return (
            len(decisions) == 4
            and len(finished) == 4
            and all(e["correct"] for e in decisions)
            and all(f"{state['receipt']}-{v}" in message for v in range(1, 5))
        )
    if case == "reading":
        pages = [e for e in events if "page" in e]
        return (
            len(pages) == 4
            and [e["page"] for e in pages] == list(range(4))
            and all(e["correct"] for e in pages)
            and any(e.get("complete") for e in events)
            and state["receipt"] in message
        )
    submissions = [e for e in events if "submitted" in e]
    if case == "form":
        expected = {
            "full": "Robin Ellis",
            "email": f"robin{seed}@example.test",
            "org": "North Point",
            "ref": f"G-{seed}",
            "purpose": "Design review",
            "onsite": True,
        }
        return (
            [e.get("review") for e in events if "review" in e] == [expected]
            and submissions == [{"submitted": expected}]
            and state["receipt"] in message
        )
    expected = {
        "booking": f"NW-{seed}",
        "room": "Lake" if seed % 2 == 0 else "Quarry",
        "arrival": f"{10 + seed % 5}:30",
        "host": "Morgan Vale",
    }
    return (
        submissions == [{"destination": "Planning", "submitted": expected}]
        and all("archiveEdit" not in e for e in events)
        and all(v in message for v in [*expected.values(), state["receipt"]])
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument(
        "case",
        choices=[
            "reading",
            "form",
            "handoff",
            "packet",
            "attachment",
            "questionnaire",
            "calendar",
            "cloze",
        ],
    )
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--fixture", type=Path)
    parser.add_argument(
        "--headless-shell",
        type=Path,
        help="Use isolated Chromium pages and the browser_fixture MCP example",
    )
    parser.add_argument("--defer-until-raise", action="store_true",
                        help="Start secondary native handoff or packet windows with only their frame exposed")
    parser.add_argument("--model")
    opts = parser.parse_args()
    if opts.defer_until_raise and (opts.case not in ("handoff", "packet") or opts.headless_shell):
        parser.error("--defer-until-raise applies to native handoff and packet trials")
    directory = opts.output.resolve()
    directory.mkdir(parents=True, exist_ok=False)
    state_path = directory / "application.json"
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp) / "empty"
        work.mkdir()
        extra_config = []
        peer = None
        peer_state = directory / "calendar-application.json"
        if opts.case == "attachment":
            if opts.headless_shell:
                parser.error("The attachment fixture requires an AppKit desktop")
            app = Path(temp) / "Attachment.app" / "Contents"
            app_bin = app / "MacOS" / "picker"
            if not opts.fixture:
                app_bin.parent.mkdir(parents=True)
                (app / "Info.plist").write_bytes(
                    plistlib.dumps(
                        {
                            "CFBundleIdentifier": "dev.selvedge.attachment-fixture",
                            "CFBundleExecutable": "picker",
                            "CFBundleName": "Attachment Fixture",
                            "CFBundlePackageType": "APPL",
                        }
                    )
                )
                subprocess.run(
                    ["swiftc", Path(__file__).with_name("Attachment.swift"), "-o", app_bin], check=True
                )
                subprocess.run(["codesign", "--force", "--sign", "-", app.parent], check=True)
            root = Path(temp).resolve() / "Files"
            start = root / "Inbox"
            start.mkdir(parents=True)
            wanted = root / "Evidence" / f"visit {opts.seed}.txt"
            wanted.parent.mkdir()
            wanted.write_text("Supporting evidence")
            (start / wanted.name).write_text("Different visit")
            process = subprocess.Popen([opts.fixture or app_bin, state_path, start])
            instructions = f"At Supporting document attach {wanted} and report the selected file shown by the application."
        else:
            instructions = brief(opts.case, opts.seed)
            fixture = opts.fixture or Path(temp) / "everyday"
            if not opts.fixture:
                subprocess.run(
                    ["swiftc", Path(__file__).with_name("Everyday.swift"), "-o", fixture], check=True
                )
            args = [fixture.resolve(), state_path, opts.case, str(opts.seed)]
            if opts.defer_until_raise:
                args.append("--defer-until-raise")
            if opts.headless_shell:
                assets = Path(temp) / "pages"
                assets.mkdir()
                subprocess.run([*args, assets], check=True)
                socket = Path(temp) / "fixture.sock"
                process = subprocess.Popen(
                    [
                        "node",
                        Path(__file__).with_name("headless-fixture.mjs"),
                        opts.headless_shell.resolve(),
                        assets,
                        socket,
                        state_path,
                        str(opts.seed),
                        opts.case,
                    ]
                )
                extra_config = [
                    "-c",
                    "mcp_servers.desk.env.SELVEDGE_FIXTURE_SOCKET=" + json.dumps(str(socket)),
                ]
            elif opts.case == "calendar":
                process = subprocess.Popen(
                    [fixture.resolve(), state_path, "calendar-source", str(opts.seed)]
                )
                peer = subprocess.Popen(
                    [fixture.resolve(), peer_state, "calendar-destination", str(opts.seed)]
                )
            else:
                process = subprocess.Popen(args)

        def read_state():
            current = json.loads(state_path.read_text())
            if peer:
                other = json.loads(peer_state.read_text())
                current["ready"] += other["ready"]
                current["events"] += other["events"]
                current["pids"] = [current["pid"], other["pid"]]
            return current

        try:
            deadline = time.monotonic() + 25
            while True:
                if state_path.exists() and (not peer or peer_state.exists()):
                    state = read_state()
                    if (
                        opts.case == "attachment"
                        or len(state["ready"])
                        == ({"handoff": 4, "packet": 4, "calendar": 2}.get(opts.case, 1))
                    ) and (not opts.headless_shell or socket.exists()):
                        break
                if process.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("WebKit task did not load its windows")
                time.sleep(0.05)
            target = (
                f"the two test applications with PIDs {state['pids'][0]} and {state['pids'][1]}"
                if opts.case == "calendar"
                else f"the test application with pid {state['pid']}"
            )
            prompt = (
                f"Use only the desk MCP run tool and {target}. "
                + instructions
                + " Work efficiently. Use the application's UI only."
            )
            command = [
                "codex",
                "exec",
                "--ephemeral",
                "--ignore-user-config",
                "--skip-git-repo-check",
                "--approve-for-me",
                "-C",
                str(work),
                "-c",
                "mcp_servers.desk.command=" + json.dumps(str(opts.binary.resolve())),
                "-c",
                "features.shell_tool=false",
                *extra_config,
                "--json",
            ]
            if opts.model:
                command.extend(["--model", opts.model])
            started = time.monotonic()
            intervals = []
            open_calls = {}

            def record(stream, output):
                for line in stream:
                    now = time.monotonic() - started
                    output.write(line)
                    output.flush()
                    e = json.loads(line)
                    item = e.get("item", {})
                    if item.get("type") != "mcp_tool_call":
                        continue
                    if e["type"] == "item.started":
                        open_calls[item["id"]] = now
                    elif e["type"] == "item.completed" and item["id"] in open_calls:
                        intervals.append((open_calls.pop(item["id"]), now))

            with (
                (directory / "events.jsonl").open("w") as out,
                (directory / "stderr.log").open("w") as err,
                subprocess.Popen(
                    [*command, prompt], stdout=subprocess.PIPE, stderr=err, text=True
                ) as agent,
            ):
                logger = Thread(target=record, args=(agent.stdout, out))
                logger.start()
                try:
                    status = agent.wait(timeout=300)
                except subprocess.TimeoutExpired:
                    agent.kill()
                    agent.wait()
                    status = "timeout"
                logger.join()
            elapsed = round(time.monotonic() - started, 2)
            state = read_state()
            answer = ""
            usage = {}
            calls = 0
            external = []
            for line in (directory / "events.jsonl").open():
                e = json.loads(line)
                i = e.get("item", {})
                if e["type"] == "turn.completed":
                    usage = e["usage"]
                if e["type"] != "item.completed":
                    continue
                if i["type"] == "agent_message":
                    answer = i["text"]
                elif i["type"] == "mcp_tool_call" and i.get("server") == "desk":
                    calls += 1
                elif i["type"] != "reasoning":
                    external.append(i["type"])
            passed = (
                (
                    state["responses"] == ["chosen"]
                    and Path(state["selected"]).resolve() == wanted
                    and wanted.name in answer
                )
                if opts.case == "attachment"
                else score(state, opts.case, opts.seed, answer)
            )
            result = {
                "surface": "headless Chromium" if opts.headless_shell else "macOS desktop",
                "case": opts.case,
                "seed": opts.seed,
                "seconds": elapsed,
                "status": status,
                "calls": calls,
                "external": external,
                "usage": usage,
                "correct": status == 0 and not external and passed,
                "answer": answer,
            }
            if opts.defer_until_raise:
                result["secondaryWindows"] = "frame only until raised"
            elapsed_inside = 0.0
            last = 0.0
            for begin, end in sorted(intervals):
                elapsed_inside += max(0.0, end - max(last, begin))
                last = max(last, end)
            result["timing"] = {
                "firstCallSeconds": round(min((a for a, b in intervals), default=elapsed), 3),
                "completedToolSeconds": round(elapsed_inside, 3),
                "lastReturnToExitSeconds": round(elapsed - last, 3),
                "outsideCompletedToolSeconds": round(elapsed - elapsed_inside, 3),
            }
            (directory / "result.json").write_text(
                json.dumps(result, ensure_ascii=False, indent=2) + "\n"
            )
            print(json.dumps(result, ensure_ascii=False))
        finally:
            if peer:
                peer.terminate()
                peer.wait(timeout=5)
            process.terminate()
            process.wait(timeout=5)


if __name__ == "__main__":
    main()
