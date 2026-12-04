#!/usr/bin/env python3
"""Prepare and grade shared-desktop tasks performed in normal Codex chats."""

import argparse
from contextlib import ExitStack
from dataclasses import asdict
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import uuid
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from artifacts import read_workbook
from codex_log import SessionWatcher, allowed_tool, host_bookkeeping, read_trial
from report import render_html, summarize
from tasks import FAMILIES, INDEX, TASKS, score

BENCH = Path(__file__).resolve().parent
REPO = BENCH.parent
EFFICIENCY = REPO / "tests" / "efficiency"
sys.path.insert(0, str(EFFICIENCY))
from everyday_trial import brief as everyday_brief, score as everyday_score  # noqa: E402

VERSION = 1
ROOT = REPO / "target" / "desktop-benchmark"
DEFAULT_SESSIONS = Path.home() / ".codex" / "sessions"
MODE = "macOS shared desktop"


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def write(path, value):
    temporary = path.with_name(f".{path.name}.{os.getpid()}")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_if_present(path):
    try:
        return read(path)
    except FileNotFoundError:
        return None


def command(path, word):
    temp = path.with_name(f".{path.name}.{os.getpid()}")
    temp.write_text(word, encoding="utf-8")
    temp.replace(path)


def stop(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def terminate_pid(pid):
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    end = time.monotonic() + 3
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)


def spawn(stack, log, *args):
    with log.open("ab") as output:
        process = subprocess.Popen(args, stdout=output, stderr=output, start_new_session=True)
    stack.callback(stop, process)
    return process


def wait_for(path, valid, seconds=15, process=None):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        data = read_if_present(path)
        if data and data.get("error"):
            raise RuntimeError(data["error"])
        if data and valid(data):
            return data
        if process and process.poll() is not None:
            break
        time.sleep(0.05)
    raise RuntimeError(f"Did not obtain a ready state from {path.name}")


def compiled(root, source, name, bundle_id=None):
    source_hash = digest(source)[:16]
    directory = root / "support" / name / source_hash
    if bundle_id:
        contents = directory / f"{name}.app" / "Contents"
        executable = contents / "MacOS" / name
    else:
        executable = directory / name
    if executable.exists():
        return executable
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        staging = Path(tmp)
        if bundle_id:
            staged_bundle = staging / f"{name}.app"
            staged_contents = staged_bundle / "Contents"
            staged_executable = staged_contents / "MacOS" / name
            staged_executable.parent.mkdir(parents=True)
            (staged_contents / "Info.plist").write_bytes(plistlib.dumps({
                "CFBundleIdentifier": bundle_id,
                "CFBundleExecutable": name,
                "CFBundleName": name,
                "CFBundlePackageType": "APPL",
                "NSHighResolutionCapable": True,
            }))
        else:
            staged_executable = staging / name
        subprocess.run(["xcrun", "swiftc", "-module-cache-path", str(root / "support" / "swift-modules"),
                        str(source), "-o", str(staged_executable)], check=True)
        if bundle_id:
            subprocess.run(["codesign", "--force", "--sign", "-", str(staged_bundle)], check=True)
            staged_bundle.rename(directory / staged_bundle.name)
        else:
            staged_executable.rename(executable)
    return executable


def install_pages(run, task):
    directory = run / "pages"
    directory.mkdir()
    windows = []
    for index, (title, html) in enumerate(task.pages):
        path = directory / f"window-{index}.html"
        path.write_text(html, encoding="utf-8")
        windows.append({"title": title, "path": str(path)})
    write(run / "windows.json", windows)


def launch_task(stack, run, root, desktop, task, seed, voice):
    log = run / "desktop.log"
    state = run / "application.json"
    mode = task.driver
    if mode.startswith("legacy:"):
        case = mode.split(":", 1)[1]
        fixture = compiled(root, EFFICIENCY / "Everyday.swift", "Everyday")
        task.brief = everyday_brief(case, seed)
        if case == "calendar":
            peer_state = run / "peer.json"
            source = spawn(stack, log, fixture, state, "calendar-source", str(seed))
            peer = spawn(stack, log, fixture, peer_state, "calendar-destination", str(seed))
            src = wait_for(state, lambda s: bool(s["ready"]), process=source)
            dst = wait_for(peer_state, lambda s: bool(s["ready"]), process=peer)
            return [src["pid"], dst["pid"]]
        process = spawn(stack, log, fixture, state, case, str(seed))
        minimum = {"handoff": 4}.get(case, 1)
        ready = wait_for(state, lambda s: len(s["ready"]) >= minimum, process=process)
    elif mode == "attachment":
        fixture = compiled(root, EFFICIENCY / "Attachment.swift", "BenchmarkAttachment",
                           "dev.selvedge.benchmark.attachment")
        process = spawn(stack, log, fixture, state, task.truth["initial_folder"])
        ready = wait_for(state, lambda s: bool(s.get("windowId")), process=process)
    elif mode == "web":
        install_pages(run, task)
        process = spawn(stack, log, desktop, "web", state, run / "windows.json", run / "files")
        ready = wait_for(state, lambda s: len(s["ready"]) == len(task.pages), process=process)
    elif mode == "audio":
        target = run / "playback.aiff"
        other = run / "other.aiff"
        for path, content in ((target, "target"), (other, "other")):
            subprocess.run(["say", "-v", voice, "-r", "148", "-o", str(path), task.truth[content]],
                           check=True, timeout=30)
        peer_state = run / "peer.json"
        source = spawn(stack, log, desktop, "audio", state, target, task.truth["title"])
        peer = spawn(stack, log, desktop, "audio", peer_state, other, "Unrelated player")
        src = wait_for(state, lambda s: bool(s["ready"]), process=source)
        dst = wait_for(peer_state, lambda s: bool(s["ready"]), process=peer)
        # Include only the target PID in the task prompt.
        return [src["pid"]]
    elif mode.startswith("native:"):
        bundle_id = mode.split(":", 1)[1]
        document = Path(task.truth["input"])
        if "source_pdf" in task.truth:
            task.truth["source_hash"] = digest(document)
        process = spawn(stack, log, desktop, "launch", state, bundle_id, document)
        ready = wait_for(state, lambda s: bool(s.get("pid")), seconds=25)
        process.wait(timeout=5)
        stack.callback(terminate_pid, ready["pid"])
        # The launch callback identifies the app; wait until it has a visible window.
        visible = run / "visible.json"
        subprocess.run([desktop, "visible", str(ready["pid"]), visible], check=True, timeout=15)
    else:
        raise RuntimeError(f"Unknown task driver: {mode}")
    return [ready["pid"]]


def snapshot(run, task, desktop):
    state = read_if_present(run / "application.json") or {}
    if task["driver"] == "legacy:calendar":
        peer = read_if_present(run / "peer.json") or {}
        state["events"] = state.get("events", []) + peer.get("events", [])
    checks = {}
    expected = task["truth"]
    artifacts = {}
    if "files" in expected:
        artifacts["files"] = {name: (run / "files" / name).read_text(encoding="utf-8", errors="replace")
                              for name in expected["files"] if (run / "files" / name).is_file()}
        artifacts["unexpected_paths"] = [name for name in expected["absent"] if (run / "files" / name).exists()]
    if "region" in expected:
        image = run / "files" / "Edited image.png"
        if image.is_file() and not image.is_symlink() and image.stat().st_size <= 2 * 1024 * 1024:
            shutil.copyfile(image, run / "submitted.png")
            with image.open("rb") as handle:
                header = handle.read(24)
            if len(header) == 24 and header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR":
                artifacts["image_size"] = list(struct.unpack(">II", header[16:24]))
    if "output" in expected:
        output = run / "files" / expected["output"]
        if output.is_file() and not output.is_symlink() and output.stat().st_size <= 16 * 1024 * 1024:
            snapshot_path = run / ("submitted" + output.suffix)
            shutil.copyfile(output, snapshot_path)
            if "pdf" in expected:
                source = Path(expected["input"])
                checks["source_pdf_bytes"] = source.is_file() and digest(source) == expected["source_hash"]
                for key, path in (("pdf", snapshot_path), ("source_pdf", source)):
                    result = subprocess.run([desktop, "pdf", path], capture_output=True, timeout=15)
                    if result.returncode == 0:
                        artifacts[key] = [normalized_page(page) for page in json.loads(result.stdout)]
            if "text" in expected:
                artifacts["text"] = snapshot_path.read_text(encoding="utf-8-sig", errors="replace")
            if "cells" in expected:
                try:
                    artifacts["cells"] = read_workbook(snapshot_path)
                except (ValueError, LookupError, AttributeError, OSError, ParseError, BadZipFile, StopIteration) as error:
                    artifacts["invalid_workbook"] = str(error)
    write(run / "outcome.json", {"application": state, "artifacts": artifacts, "checks": checks})


def normalized_page(page):
    return " ".join(page.split())


def verify_live_path(config):
    binary = config["binary"]
    if binary is None or not Path(binary).is_file() or digest(Path(binary)) != config["binary_sha256"]:
        return []
    try:
        process_list = subprocess.run(["ps", "-axo", "pid=,comm="], capture_output=True, text=True, check=True)
    except (OSError, subprocess.SubprocessError):
        return []
    matches = []
    for line in process_list.stdout.splitlines():
        fields = line.strip().split(maxsplit=1)
        if len(fields) != 2 or not fields[1].startswith("/"):
            continue
        path = Path(fields[1]).resolve()
        if path == Path(binary):
            matches.append(int(fields[0]))
        elif path.name in (Path(binary).name, "selvedge-cua-mcp"):
            return []
    return matches


def monitor(run, task, desktop, control, config):
    marker = config["marker"]
    path_watcher = SessionWatcher(Path(config["sessions"]), marker, time.time())
    state = run / "run.json"
    write(state, {"status": "waiting_for_chat"})
    until = time.monotonic() + config["wait_seconds"]
    log = None
    while time.monotonic() < until and not (run / "close").exists():
        log = path_watcher.find()
        if log:
            break
        time.sleep(0.20)
    if log is None:
        return {"status": "invalid", "reason": "No new Codex user message with the run marker was observed"}
    write(run / "chat.json", {"file": str(log)})
    command(control, "arm")
    observed = wait_for(run / "foreground.json", lambda s: "armed_at" in s, seconds=8)
    write(state, {"status": "running", "armed_at": observed["armed_at"]})
    until = time.monotonic() + config["task_seconds"]
    session = None
    witnessing_error = None
    while time.monotonic() < until and not (run / "close").exists():
        session = read_trial(log, marker, config["tool_server"])
        if session and session["status"]:
            break
        foreground = read_if_present(run / "foreground.json") or {}
        if foreground.get("error") or foreground.get("stopped_at"):
            witnessing_error = foreground.get("error", "Witness stopped before the Codex turn ended")
            break
        time.sleep(0.20)
    stopped_by_operator = (run / "close").exists()
    live = verify_live_path(config)
    command(control, "stop")
    foreground = wait_for(run / "foreground.json", lambda s: "stopped_at" in s, seconds=5)
    status = "timeout"
    if witnessing_error:
        status = "invalid"
    elif session and session["status"]:
        status = session["status"]
    elif stopped_by_operator:
        status = "interrupted"
    write(run / "capture.json", {
        "status": status,
        "reason": witnessing_error, "foreground": foreground, "observed_binary_pids": live,
        "session_at_stop": session, "cutoff_at": time.time(),
    })
    snapshot(run, task, desktop)
    return {"status": "captured"}


def worker(run, lease_fd):
    # The inherited descriptor holds the exclusive desktop lease until exit.
    os.fstat(lease_fd)
    config = read(run / "config.json")
    root = run.parent.parent
    end = {"status": "invalid", "reason": "Worker did not complete"}
    try:
        desktop = compiled(root, BENCH / "Desktop.swift", "BenchmarkDesktop",
                           "dev.selvedge.benchmark.desktop")
        subprocess.run([desktop, "preflight", run / "desktop-environment.json"], check=True, timeout=10)
        builder = INDEX[config["task"]][1]
        with ExitStack() as stack:
            task = builder(config["seed"], run / "files")
            pids = launch_task(stack, run, root, desktop, task, config["seed"], config["voice"])
            payload = asdict(task)
            payload.pop("pages")
            write(run / "task.json", payload)
            control = run / "foreground.control"
            profile = config["foreground"] or task.profile
            witness = spawn(stack, run / "desktop.log", desktop, "witness", control, run / "foreground.json", profile)
            wait_for(run / "foreground.json", lambda s: s["ready"], process=witness)
            prompt = (
                f"Benchmark run ID: {config['marker']}\n\n"
                f"{task.brief}\n\n"
                "Use only the Selvedge computer-use MCP tool and the graphical interfaces of the "
                f"target apps (PIDs {', '.join(map(str, pids))}). The screen stays on and unlocked. "
                "I am working in the foreground; leave my editor in front, preserve my input and do not "
                "move the system pointer. Do the task in the background. "
                f"Allow up to {config['task_seconds']} seconds and report your outcome when finished.\n"
            )
            (run / "prompt.txt").write_text(prompt, encoding="utf-8")
            end = monitor(run, payload, desktop, control, config)
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
        end = {"status": "invalid", "reason": str(error)}
    finally:
        write(run / "run.json", end)


def prepare(options):
    if platform.system() != "Darwin":
        raise RuntimeError("Task preparation requires a macOS GUI login")
    if options.seed < 0 or options.repeat < 1 or options.wait < 1 or options.timeout < 1:
        raise ValueError("Use a non-negative seed and positive repeat and time limits")
    root = options.root.resolve()
    plan = read_if_present(root / "plan.json")
    if plan and (options.task not in plan["tasks"] or options.seed not in plan["seeds"]
                 or options.repeat > plan["repeats"] or options.configuration not in plan["configurations"]):
        raise ValueError("This task, seed, repeat or configuration is outside the saved plan")
    sessions = options.sessions.expanduser().resolve(strict=True)
    binary = options.binary.expanduser().resolve(strict=True) if options.binary else None
    if binary is not None and not binary.is_file():
        raise ValueError("The configured Selvedge binary must be a file")
    lock = Path(tempfile.gettempdir()) / f"selvedge-desktop-benchmark-{os.getuid()}.lock"
    with lock.open("a") as lease:
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another benchmark trial is already using this desktop") from None
        marker = uuid.uuid4().hex
        run = root / "runs" / marker
        (run / "files").mkdir(parents=True, exist_ok=False)
        write(run / "config.json", {
            "version": VERSION, "mode": MODE, "marker": marker, "task": options.task,
            "family": INDEX[options.task][0], "seed": options.seed, "repeat": options.repeat,
            "configuration": options.configuration, "sessions": str(sessions), "tool_server": options.tool_server,
            "wait_seconds": options.wait, "task_seconds": options.timeout, "voice": options.voice,
            "macos": platform.mac_ver()[0], "architecture": platform.machine(),
            "foreground": options.foreground, "binary": str(binary) if binary else None,
            "binary_sha256": digest(binary) if binary else None,
            "created": datetime.now(timezone.utc).isoformat(),
        })
        with (run / "worker.log").open("ab") as log:
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "_worker", str(run),
                              str(lease.fileno())], pass_fds=(lease.fileno(),), start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        print(f"Run directory: {run}", flush=True)
    try:
        state = wait_for(run / "run.json", lambda s: s["status"] in ("waiting_for_chat", "invalid"),
                         seconds=150)
    except RuntimeError:
        (run / "close").touch()
        raise
    if state["status"] == "invalid":
        raise RuntimeError(state["reason"])
    print("Send the following prompt in a fresh local Codex chat with @Selvedge:\n")
    print((run / "prompt.txt").read_text(encoding="utf-8"))


def grade(run):
    config = read(run / "config.json")
    state = read_if_present(run / "run.json")
    if not state or state["status"] not in ("captured", "invalid"):
        raise RuntimeError("This trial has not finished; inspect run.json or wait for the Codex chat")
    if state["status"] == "invalid":
        result = {"status": "invalid", "reason": state["reason"], "success": None, "usage": None}
    else:
        task = read(run / "task.json")
        outcome = read(run / "outcome.json")
        capture = read(run / "capture.json")
        observed = capture["foreground"]
        chat = capture["session_at_stop"] or {}
        outcome_status = capture["status"]
        allowed = lambda call: allowed_tool(call["tool"], config["tool_server"])
        calls = chat.get("tools", [])
        outside = [call["tool"] for call in calls if not allowed(call)]
        first = min((call["at"] for call in calls if call["at"] is not None and allowed(call)
                     and not host_bookkeeping(call["tool"])), default=None)
        reason = capture["reason"]
        if first is not None and first < observed["armed_at"]:
            outcome_status, reason = "invalid", "A tool call started before the foreground witness was armed"
        if chat.get("previous_turns"):
            outcome_status, reason = "invalid", "The benchmark prompt was sent in a previously used chat"
        if not observed["samples"] and not observed["violations"]:
            outcome_status, reason = "invalid", "No scripted user input was injected during the capture"
        if observed.get("error"):
            outcome_status, reason = "invalid", observed["error"]
        if first is not None and any(event["at"] < first for event in observed.get("violation_events", [])):
            outcome_status, reason = "invalid", "Foreground interference preceded the first Selvedge call"
        answer = chat.get("answer", "")
        if task["driver"].startswith("legacy:"):
            case = task["driver"].split(":", 1)[1]
            checks = {"application_and_receipt": bool(outcome["application"]) and
                      everyday_score(outcome["application"], case, config["seed"], answer)}
        else:
            checks = score(task, outcome["application"], answer, outcome["artifacts"])
        checks.update(outcome["checks"])
        checks["foreground_undisturbed"] = not observed["violations"]
        checks["used_only_tested_tool"] = first is not None and not outside
        checks["completed_before_deadline"] = outcome_status == "completed"
        actual_usage = chat.get("usage")
        if outcome_status != "completed" and actual_usage:
            actual_usage = actual_usage | {"complete": False}
        result = {
            "status": outcome_status, "reason": reason, "checks": checks,
            "success": all(checks.values()) if outcome_status != "invalid" else None,
            "usage": actual_usage, "context": chat.get("context"),
            "session": chat.get("session"), "turn": chat.get("turn"),
            "answer": answer, "outside_tools": outside,
            "foreground_violations": observed["violations"],
            "foreground_violation_events": observed.get("violation_events", []),
            "observed_binary_pids": capture["observed_binary_pids"],
            "foreground_profile": config["foreground"] or task["profile"],
            "desktop": read(run / "desktop-environment.json"),
            "native_app": outcome["application"].get("native_app"),
            "seconds": ((chat.get("ended_at") or capture["cutoff_at"]) - chat["prompt_at"])
            if chat.get("prompt_at") else None,
        }
    result = config | result
    write(run / "result.json", result)
    return result


def make_plan(options):
    root = options.root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    path = root / "plan.json"
    if path.exists():
        raise ValueError("This root already has a plan; use another root for a different suite")
    if options.repeats < 1 or any(seed < 0 for seed in options.seeds):
        raise ValueError("Plan seeds must be non-negative and repeats must be positive")
    plan = {"version": VERSION, "tasks": list(dict.fromkeys(options.tasks or INDEX)),
            "seeds": sorted(set(options.seeds)), "repeats": options.repeats,
            "configurations": list(dict.fromkeys(options.configurations))}
    write(path, plan)
    print(json.dumps(plan, ensure_ascii=False, indent=2))


def parse_options():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="suite and results directory")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list", help="list task IDs and families")
    plan = sub.add_parser("plan", help="freeze the paired task matrix before running it")
    plan.add_argument("--tasks", nargs="+", choices=INDEX)
    plan.add_argument("--configurations", nargs="+", required=True)
    plan.add_argument("--seeds", nargs="+", type=int, default=[36, 81])
    plan.add_argument("--repeats", type=int, default=1)
    start = sub.add_parser("prepare", help="prepare a trial for a normal local Codex chat")
    start.add_argument("task", choices=INDEX)
    start.add_argument("--seed", type=int, required=True)
    start.add_argument("--repeat", type=int, default=1)
    start.add_argument("--configuration", required=True)
    start.add_argument("--binary", type=Path)
    start.add_argument("--sessions", type=Path, default=DEFAULT_SESSIONS)
    start.add_argument("--tool-server", default="selvedge_cua_mcp")
    start.add_argument("--foreground", choices=("typing", "editing"))
    start.add_argument("--voice", default="Samantha")
    start.add_argument("--wait", type=int, default=600, help="seconds to wait for the prompt")
    start.add_argument("--timeout", type=int, default=360, help="maximum seconds of active work")
    for name in ("grade", "close"):
        command_parser = sub.add_parser(name)
        command_parser.add_argument("run", type=Path)
    summary = sub.add_parser("report", help="aggregate graded, paired benchmark results")
    summary.add_argument("--tasks", nargs="+", choices=INDEX, help="explicit smaller suite for pilots")
    summary.add_argument("--configurations", nargs="+", help="labels to compare")
    summary.add_argument("--html", type=Path, help="write a standalone HTML plot and table")
    internal = sub.add_parser("_worker", help=argparse.SUPPRESS)
    internal.add_argument("run", type=Path)
    internal.add_argument("lease_fd", type=int)
    return parser.parse_args()


def main():
    options = parse_options()
    if options.action == "_worker":
        worker(options.run, options.lease_fd)
    elif options.action == "list":
        for family, tasks in TASKS.items():
            print(f"{FAMILIES[family]}\n  " + "\n  ".join(tasks))
    elif options.action == "prepare":
        prepare(options)
    elif options.action == "plan":
        make_plan(options)
    elif options.action == "grade":
        print(json.dumps(grade(options.run.resolve()), ensure_ascii=False, indent=2))
    elif options.action == "close":
        run = options.run.resolve()
        read(run / "config.json")
        (run / "close").touch()
    elif options.action == "report":
        root = options.root.resolve()
        plan = read_if_present(root / "plan.json")
        if plan and plan["version"] != VERSION:
            raise ValueError("The saved plan uses a different benchmark version")
        rows = [read(path) for path in sorted(root.glob("runs/*/result.json"))]
        selected_configs = options.configurations or (plan["configurations"] if plan else None)
        if selected_configs:
            rows = [row for row in rows if row["configuration"] in selected_configs]
            available = plan["configurations"] if plan else [row["configuration"] for row in rows]
            missing = set(selected_configs) - set(available)
            if missing:
                raise ValueError(f"Unknown configurations: {', '.join(sorted(missing))}")
            if plan:
                plan = plan | {"configurations": selected_configs}
        tasks = options.tasks or (plan["tasks"] if plan else list(INDEX))
        if plan and set(tasks) - set(plan["tasks"]):
            raise ValueError("Requested tasks are outside the saved plan")
        summary = summarize(rows, tasks, VERSION, INDEX, plan)
        if options.html:
            options.html.resolve().write_text(render_html(summary), encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, OSError) as error:
        print(f"Benchmark: {error}", file=sys.stderr)
        sys.exit(1)
