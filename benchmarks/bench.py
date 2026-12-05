#!/usr/bin/env python3
"""Prepare, score and compare controlled desktop tasks without starting Codex."""

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import subprocess
import sys
import tempfile
import time
import uuid

from codex_log import SessionWatcher, read_trial
from report import calibrate, render_html, summarize
from scoring import measure, normalized
from tasks import CATALOG, DIMENSIONS, INDEX, LEVELS, generate


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent / "target" / "cua-benchmark"
SESSIONS = Path.home() / ".codex" / "sessions"
VERSION = 5


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def write(path, value):
    temporary = path.with_name(f".{path.name}.{os.getpid()}")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                         encoding="utf-8")
    temporary.replace(path)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_optional(path):
    try:
        return read(path)
    except FileNotFoundError:
        return None


def wait_for_state(path, predicate, timeout=20, process=None):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        state = read_optional(path)
        if state and predicate(state):
            return state
        if process is not None and process.poll() is not None:
            break
        time.sleep(0.06)
    raise RuntimeError(f"No matching fixture state in {path}")


def compile_fixture(root):
    source = HERE / "Desktop.swift"
    support = root / "support"
    location = support / digest(source)[:16]
    bundle = location / "CUABenchmark.app"
    binary = bundle / "Contents" / "MacOS" / "CUABenchmark"
    if binary.is_file():
        return binary
    location.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=location) as temporary:
        stage = Path(temporary) / bundle.name
        executable = stage / "Contents" / "MacOS" / binary.name
        executable.parent.mkdir(parents=True)
        (stage / "Contents" / "Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": "dev.selvedge.benchmark.fixture",
            "CFBundleExecutable": binary.name,
            "CFBundleName": "CUA Benchmark",
            "CFBundlePackageType": "APPL",
            "NSHighResolutionCapable": True,
        }))
        subprocess.run(["xcrun", "swiftc", "-module-cache-path", str(support / "swift-modules"),
                        str(source), "-o", str(executable)], check=True)
        stage.rename(bundle)
    return binary


def write_instance(directory, task, level, seed):
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    instance = generate(task, level, seed)
    write(directory / "fixture.json", instance.fixture)
    write(directory / "truth.json", instance.truth)
    (directory / "instruction.txt").write_text(instance.prompt + "\n", encoding="utf-8")
    return instance


def describe_manifest(options):
    if any(seed < 0 for seed in options.seeds) or options.repeats < 1:
        raise ValueError("Seeds must be non-negative and repeats must be positive")
    return {"version": VERSION, "tasks": list(dict.fromkeys(options.tasks or INDEX)),
            "levels": list(dict.fromkeys(options.levels)), "seeds": sorted(set(options.seeds)),
            "repeats": options.repeats, "configurations": list(dict.fromkeys(options.configurations))}


def checked_plan(root):
    plan = read_optional(root / "plan.json")
    if plan and plan["version"] != VERSION:
        raise ValueError("The saved plan uses a different benchmark version; choose a new root")
    return plan


def start_fixtures(run, instance, fixture, lease_fd):
    windows = defaultdict(list)
    for specification in instance.fixture.get("windows", []):
        windows[specification.get("process", "")].append(specification)
    peers = [name for name in windows if name]
    source = run / "fixture.json"
    clock = str(run / "clock.json")
    if peers:
        source = run / "main-fixture.json"
        write(source, instance.fixture | {"windows": windows[""], "publish_clock": clock})
    processes = []
    states = []
    try:
        with (run / "fixture.log").open("ab") as log:
            for index, peer in enumerate(["", *peers]):
                journal = run / ("journal.json" if not peer else f"peer-{index}.journal.json")
                if peer:
                    source = run / f"peer-{index}.json"
                    write(source, {"windows": windows[peer], "follow_clock": clock})
                process = subprocess.Popen([fixture, source, journal, run / "close"],
                                           pass_fds=(lease_fd,), start_new_session=True,
                                           stdin=subprocess.DEVNULL, stdout=log, stderr=log)
                processes.append(process)
                state = wait_for_state(journal, lambda s: s["status"] in ("ready", "error"), process=process)
                if state["status"] == "error":
                    raise RuntimeError(state["error"])
                states.append(state)
    except BaseException:
        (run / "close").touch()
        for process in processes:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
        raise
    return states


def prepare(options):
    if platform.system() != "Darwin":
        raise ValueError("The fixture requires a local macOS desktop")
    if options.seed < 0 or options.repeat < 1:
        raise ValueError("Use a non-negative seed and a positive repeat")
    root = options.root.resolve()
    plan = checked_plan(root)
    if plan and (options.task not in plan["tasks"] or options.level not in plan["levels"]
                 or options.seed not in plan["seeds"] or not 1 <= options.repeat <= plan["repeats"]
                 or options.configuration not in plan["configurations"]):
        raise ValueError("This trial is not in the saved plan")
    binary = options.binary.expanduser().resolve(strict=True) if options.binary else None
    if binary and not binary.is_file():
        raise ValueError("The selected Selvedge executable must be a file")
    # A single fixture owns the desktop. The child inherits the locked
    # descriptor and releases it when it exits, even after the parent returns.
    lock = Path(tempfile.gettempdir()) / f"selvedge-desktop-benchmark-{os.getuid()}.lock"
    with lock.open("a") as lease:
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another benchmark fixture is using this desktop") from None
        marker = uuid.uuid4().hex
        run = root / "runs" / marker
        instance = write_instance(run, options.task, options.level, options.seed)
        config = {"version": VERSION, "marker": marker, "task": options.task,
                  "dimension": INDEX[options.task][0], "level": options.level,
                  "seed": options.seed, "repeat": options.repeat,
                  "configuration": options.configuration, "sessions": str(options.sessions.expanduser().resolve()),
                  "binary": str(binary) if binary else None, "binary_sha256": digest(binary) if binary else None,
                  "creation_epoch": time.time(), "created": datetime.now(timezone.utc).isoformat(),
                  "macos": platform.mac_ver()[0], "architecture": platform.machine()}
        write(run / "config.json", config)
        print(f"Run directory: {run}", flush=True)
        fixture = compile_fixture(root)
        states = start_fixtures(run, instance, fixture, lease.fileno())
    state = states[0]
    pids = ", ".join(str(item["pid"]) for item in states)
    if "practice_window" in state:
        instructions = (
            f"Use Start practice in window {state['practice_window']} to try the task. Restart practice as needed. "
            "When ready, press Begin for the single official attempt. After it ends, click Submit result. "
            "The score includes the time from receiving this prompt through submission."
        )
    else:
        instructions = (
            f"Press Begin in CUA benchmark · Start (window {state['gate_window']}) when ready. "
            "Begin is replaced by the first challenge in the same window, and the task clock starts."
        )
    prompt = (
        f"Benchmark run ID: {marker}\n\n"
        f"{instance.prompt}\n\n"
        f"The benchmark application PIDs are {pids}. "
        "Use the installed Selvedge plug-in to operate the challenge. "
        f"{instructions}"
    )
    (run / "prompt.txt").write_text(prompt + "\n", encoding="utf-8")
    print(prompt)


def codex_record(config, explicit):
    if explicit:
        path = explicit.expanduser().resolve(strict=True)
    else:
        path = SessionWatcher(Path(config["sessions"]), config["marker"], config["creation_epoch"]).find()
    if path is None:
        return None, None
    trial = read_trial(path, config["marker"])
    if trial is None and explicit:
        raise ValueError("The supplied log does not contain this run's prompt")
    return trial, str(path)


def close(run):
    read(run / "config.json")
    (run / "close").touch()
    for journal in journals(run):
        wait_for_state(journal, lambda state: state.get("retired") or state["status"] == "error", timeout=4)


def journals(run):
    paths = [run / "journal.json", *sorted(run.glob("peer-*.journal.json"))]
    return [path for path in paths if path.exists()]


def collect(run):
    main = read(run / "journal.json")
    peers = [read(path) for path in sorted(run.glob("peer-*.journal.json"))]
    if not peers:
        return main
    merged = main | {
        "events": sorted(main["events"] + [event for peer in peers for event in peer["events"]],
                         key=lambda event: event["ms"]),
        "peer_journals": peers,
    }
    if main.get("started_at") is not None:
        if any(peer.get("started_at") != main["started_at"] for peer in peers):
            merged["error"] = "A peer fixture did not join the shared clock"
    return merged


def grade(options):
    run = options.run.resolve()
    config = read(run / "config.json")
    if config["version"] != VERSION:
        raise ValueError("This run uses the earlier benchmark contract")
    if options.close:
        close(run)
    journal = collect(run)
    truth = read(run / "truth.json")
    trial, path = codex_record(config, options.codex_log)
    start = journal.get("started_at")
    answer = options.answer
    answer_time = None
    if answer is not None:
        answer_time = time.time()
    elif trial and trial.get("status") == "completed":
        answer = trial["answer"]
        answer_time = trial.get("ended_at")
    answer_ms = 1000 * (answer_time - start) if start is not None and answer_time is not None else None
    delivery = (trial.get("prompt_at"), "codex_prompt") if trial else None
    observed = measure(truth, journal, answer, answer_ms, delivery=delivery)
    result = config | {
        "measurement": observed, "score": normalized(observed), "usage": trial.get("usage") if trial else None,
        "codex": {"file": path, **({field: trial.get(field) for field in
                      ("session", "turn", "context", "status", "tools", "prompt_at")} if trial else {})},
        "answer": answer, "answer_ms": answer_ms,
        "display": [journal.get("display_width"), journal.get("display_height")],
    }
    write(run / "evidence.json", journal)
    write(run / "result.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


def result_rows(root):
    return [read(path) for path in sorted(root.glob("runs/*/result.json"))]


def parse_options():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list", help="list the six benchmark dimensions")
    plan = sub.add_parser("plan", help="freeze a matrix of comparable trials")
    plan.add_argument("--tasks", nargs="+", choices=INDEX)
    plan.add_argument("--levels", nargs="+", choices=LEVELS, default=LEVELS)
    plan.add_argument("--seeds", nargs="+", type=int, default=[36, 81, 127])
    plan.add_argument("--repeats", type=int, default=1)
    plan.add_argument("--configurations", nargs="+", required=True)
    gen = sub.add_parser("generate", help="produce a local instance without opening the desktop")
    gen.add_argument("task", choices=INDEX)
    gen.add_argument("output", type=Path)
    prep = sub.add_parser("prepare", help="open a fresh controlled macOS fixture")
    prep.add_argument("task", choices=INDEX)
    for command in (gen, prep):
        command.add_argument("--level", choices=LEVELS, required=True)
        command.add_argument("--seed", type=int, required=True)
    prep.add_argument("--configuration", required=True)
    prep.add_argument("--repeat", type=int, default=1)
    prep.add_argument("--binary", type=Path)
    prep.add_argument("--sessions", type=Path, default=SESSIONS)
    scoring = sub.add_parser("grade")
    scoring.add_argument("run", type=Path)
    scoring.add_argument("--codex-log", type=Path)
    scoring.add_argument("--answer", help="submit a reference operator's JSON answer now")
    scoring.add_argument("--close", action="store_true")
    for name in ("status", "close"):
        sub.add_parser(name).add_argument("run", type=Path)
    refs = sub.add_parser("calibrate", help="freeze medians from correct reference runs")
    refs.add_argument("--configuration", required=True)
    refs.add_argument("--output", type=Path, required=True)
    report = sub.add_parser("report")
    report.add_argument("--reference", type=Path)
    report.add_argument("--html", type=Path)
    return parser.parse_args()


def main():
    options = parse_options()
    root = options.root.resolve()
    if options.action == "list":
        for dimension, group in CATALOG.items():
            print(f"{DIMENSIONS[dimension]}\n  " + "\n  ".join(group))
    elif options.action == "plan":
        root.mkdir(parents=True, exist_ok=True)
        path = root / "plan.json"
        if path.exists():
            raise ValueError("Use another root to change a frozen plan")
        write(path, describe_manifest(options))
        print(path)
    elif options.action == "generate":
        if options.seed < 0:
            raise ValueError("Seed must be non-negative")
        print(write_instance(options.output.resolve(), options.task, options.level, options.seed).prompt)
    elif options.action == "prepare":
        prepare(options)
    elif options.action == "grade":
        grade(options)
    elif options.action == "close":
        close(options.run.resolve())
    elif options.action == "status":
        print(json.dumps(read(options.run / "journal.json"), ensure_ascii=False, indent=2))
    elif options.action == "calibrate":
        reference = calibrate(result_rows(root), options.configuration, VERSION)
        with options.output.open("x", encoding="utf-8") as handle:
            json.dump(reference, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
        print(options.output)
    elif options.action == "report":
        plan = checked_plan(root)
        if plan is None:
            raise ValueError("Freeze a plan before computing comparison scores")
        reference = read(options.reference) if options.reference else None
        result = summarize(result_rows(root), plan, reference)
        if options.html:
            options.html.write_text(render_html(result), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print(f"Benchmark: {error}", file=sys.stderr)
        sys.exit(1)
