"""Score the observed task contract independently of the participant runtime."""

import json
import math
import re


SUSTAINED = {"tracking", "steering", "interception", "asynchronous"}


def unavailable(reason):
    return {"status": "unmeasured", "reason": reason, "checks": {}}


def completion(ok, at, checks, **details):
    return {"status": "correct" if ok else "incorrect",
            "duration_ms": at if ok else None, "checks": checks, **details}


def sustained_quality(quality, checks, **details):
    return {"status": "measured", "quality": quality, "checks": checks, **details}


def parse_answer(text):
    if isinstance(text, dict):
        return text
    if not isinstance(text, str):
        return None
    text = text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*([\s\S]*?)\s*```", text, flags=re.I)
    if fenced:
        text = fenced.group(1)
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def answer_score(truth, answer, answer_ms):
    value = parse_answer(answer)
    expected = truth["expected"]
    checks = {field: isinstance(value, dict) and value.get(field) == wanted
              and type(value.get(field)) is type(wanted) for field, wanted in expected.items()}
    checks["exact_fields"] = isinstance(value, dict) and value.keys() == expected.keys()
    if answer_ms is not None and answer_ms < 0:
        return unavailable("The answer predates Begin")
    if answer_ms is None and answer is None:
        return unavailable("No observed answer submission")
    if all(checks.values()) and answer_ms is None:
        return unavailable("The answer has no observation time")
    return completion(all(checks.values()), answer_ms, checks)


def commits_score(truth, events):
    expected = truth["expected"]
    available = set(truth["channels"])
    latest = {}
    first_seen = []
    since = None
    for event in events:
        if event["kind"] != "commit":
            continue
        channel = event["channel"]
        latest[channel] = event["value"]
        if channel not in first_seen:
            first_seen.append(channel)
        correct = latest == expected
        if truth["ordered"]:
            correct = correct and first_seen == truth["channels"]
        if correct and since is None:
            since = event["ms"]
        elif not correct:
            since = None
    checks = {channel: latest.get(channel) == expected[channel] for channel in truth["channels"]}
    checks["no_other_commits"] = set(latest) <= available
    if truth["ordered"]:
        checks["stage_order"] = first_seen == truth["channels"]
    return completion(all(checks.values()), since, checks)


def position(item):
    return item["x"], item["y"]


def project(point, path):
    """Return nearest distance, arc-length progress and fraction in its segment."""
    base = 0.0
    nearest = None
    for index, (start, end) in enumerate(zip(path, path[1:])):
        dx, dy = end[0] - start[0], end[1] - start[1]
        span = math.hypot(dx, dy)
        fraction = ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / span**2
        fraction = min(1.0, max(0.0, fraction))
        fitted = start[0] + dx * fraction, start[1] + dy * fraction
        candidate = (math.dist(point, fitted), base + span * fraction, index, fraction)
        if nearest is None or candidate[:2] < nearest[:2]:
            nearest = candidate
        base += span
    return nearest


def drag_checks(truth, points):
    path = truth["path"]
    width = truth["tolerance"]
    if len(points) < 2:
        return {"drag": False}
    coordinates = [position(point) for point in points]
    checks = {
        "endpoints": math.dist(coordinates[0], path[0]) <= width
                     and math.dist(coordinates[-1], path[-1]) <= width,
        "maximum_gap": all(math.dist(a, b) <= truth["max_gap"]
                           for a, b in zip(coordinates, coordinates[1:])),
    }
    contiguous = [coordinates[0]]
    # Inspect the delivered piecewise-linear trajectory, including corner cuts.
    for a, b in zip(coordinates, coordinates[1:]):
        parts = min(512, max(1, math.ceil(math.dist(a, b) / 5)))
        contiguous.extend((a[0] + i * (b[0] - a[0]) / parts, a[1] + i * (b[1] - a[1]) / parts)
                          for i in range(1, parts + 1))
    projections = [project(point, path) for point in contiguous]
    checks["inside_corridor"] = all(item[0] <= width for item in projections)
    peak = 0.0
    checks["progress"] = True
    for _, progress, _, _ in projections:
        if progress + 2 * width < peak:
            checks["progress"] = False
        peak = max(peak, progress)
    if "shift" in truth:
        regions = {i: [] for i in range(len(truth["shift"]))}
        for point in points:
            _, _, index, fraction = project(position(point), path)
            if 0.2 < fraction < 0.8:
                regions[index].append(point.get("shift"))
        checks["modifier_regions"] = all(
            samples and all(value is truth["shift"][index] for value in samples)
            for index, samples in regions.items()
        )
    return checks


def key_checks(truth, events):
    wanted = truth["keys"]
    keys = [item["key"] for item in events]
    gap = [b["ms"] - a["ms"] for a, b in zip(events, events[1:])]
    return {"exact_key_order": keys == wanted,
            "key_gaps": len(gap) == len(truth["gaps"])
            and all(abs(actual - expected) <= truth["tolerance"]
                    for actual, expected in zip(gap, truth["gaps"]))}


def attempted_score(truth, events, kind, checks_for):
    checks = {"submitted": False}
    since = None
    for event in events:
        if event["kind"] != kind or event["channel"] != "canvas":
            continue
        checks = checks_for(truth, event["value"])
        if all(checks.values()):
            if since is None:
                since = event["ms"]
        else:
            since = None
    return completion(all(checks.values()), since, checks)


def complete_samples(samples, duration):
    return (
        len(samples) >= 2 and samples[0]["ms"] == 0 and samples[-1]["ms"] == duration
        and all(0 < b["ms"] - a["ms"] <= 500 for a, b in zip(samples, samples[1:]))
    )


def motion_score(truth, state):
    duration = truth["duration_ms"]
    samples = state.get("samples", [])
    if not complete_samples(samples, duration):
        return unavailable("The native sampler does not cover the fixed observation window")
    kind = truth["kind"]
    radius = truth["radius"]
    if kind == "interception":
        attempts = {}
        for event in state["events"]:
            if event["kind"] == "click" and event["channel"] == "canvas" and 0 <= event["ms"] < duration:
                value = event["value"]
                if 0 <= value["passage"] < truth["passages"]:
                    attempts.setdefault(value["passage"], value)
        hits = sum(math.dist(position(value), (value["target_x"], value["target_y"])) <= radius
                   for value in attempts.values())
        return sustained_quality(hits / truth["passages"], {"window_observed": True},
                                 hits=hits, passages=truth["passages"])
    effective = 0.0
    for sample, next_sample in zip(samples, samples[1:]):
        if kind == "steering":
            error = abs(sample["x"] - sample["target_x"])
        elif "x" in sample and "y" in sample:
            error = math.dist(position(sample), (sample["target_x"], sample["target_y"]))
        else:
            continue
        if error <= radius:
            effective += next_sample["ms"] - sample["ms"]
    return sustained_quality(effective / duration, {"window_observed": True}, effective_ms=effective)


def async_score(truth, state):
    duration = truth["duration_ms"]
    if state["status"] not in {"finished", "submitted"}:
        return unavailable("The asynchronous observation window has not finished")
    events = [item for item in state["events"] if 0 <= item["ms"] <= duration]
    schedule = {(item["id"], item["revision"]): item for item in truth["schedule"]}
    work_schedule = {item["id"]: item for item in truth["work_schedule"]}
    issued = {}
    work_issued = {}
    for event in events:
        if event["kind"] == "work-stimulus":
            value = event["value"]
            ref = value["id"]
            scheduled = work_schedule.get(ref)
            if (ref in work_issued or not scheduled or scheduled["channel"] != event["channel"]
                    or scheduled["value"] != value["value"] or event["ms"] < scheduled["at_ms"]):
                return unavailable("The fixture delivered an unexpected primary record")
            work_issued[ref] = event["ms"]
        if event["kind"] != "stimulus":
            continue
        action = event["value"]
        key = action["id"], action["revision"]
        scheduled = schedule.get(key)
        if (key in issued or not scheduled or scheduled["channel"] != event["channel"]
                or scheduled["action"] != action["action"] or event["ms"] < scheduled["at_ms"]):
            return unavailable("The fixture delivered an unexpected stimulus")
        issued[key] = event["ms"]
    if issued.keys() != schedule.keys():
        return unavailable("The fixture did not deliver every scheduled stimulus")
    if work_issued.keys() != work_schedule.keys():
        return unavailable("The fixture did not deliver every scheduled primary record")
    if any(issued[(ref, expected["revision"])] + expected["deadline_ms"] > duration
           for ref, expected in truth["expected"].items()):
        return unavailable("A stimulus arrived too late for a full response interval")

    wave_start = {}
    for ref, item in work_schedule.items():
        wave = item["wave"]
        wave_start[wave] = min(work_issued[ref], wave_start.get(wave, duration))
    acknowledgements = set()
    primary = {}
    for event in events:
        value = event["value"]
        if event["kind"] == "work" and event["channel"] == "main" and value["id"] in work_schedule:
            ref = value["id"]
            wave = work_schedule[ref]["wave"]
            if work_issued[ref] <= event["ms"] < wave_start.get(wave + 1, duration):
                primary[ref] = value["value"]
        if event["kind"] != "ack":
            continue
        ref = value["id"]
        expected = truth["expected"].get(ref)
        if (expected and value["revision"] == expected["revision"]
                and value["action"] == expected["action"] and event["channel"] == expected["channel"]):
            start = issued[(ref, value["revision"])]
            if start <= event["ms"] <= start + expected["deadline_ms"]:
                acknowledgements.add(ref)
    correct = [ref for ref, value in primary.items() if work_schedule[ref]["value"] == value]
    covered = {work_schedule[ref]["wave"] for ref in correct}
    checks = {"main_work_minimum": len(correct) >= truth["minimum_work"],
              "all_work_waves": covered == wave_start.keys()}
    score = len(acknowledgements) / len(truth["expected"])
    return sustained_quality(score if all(checks.values()) else 0, checks,
                             acknowledged=len(acknowledgements), stimuli=len(truth["expected"]),
                             primary_correct=len(correct), primary_required=truth["minimum_work"],
                             primary_waves=sorted(covered))


def sustained_attempt(truth, state, delivery):
    duration = truth["duration_ms"]
    if state.get("ready_at") is None:
        return unavailable("The practice surface was never presented")
    status = state["status"]
    result = None
    if status in {"finished", "submitted"}:
        judge = async_score if truth["kind"] == "asynchronous" else motion_score
        result = judge(truth, state)
        if result["status"] == "unmeasured":
            return result
    if status != "submitted":
        if not state.get("retired"):
            return unavailable("The official result has not been submitted")
        checks = (result or {}).get("checks", {}) | {"submitted": False}
        return completion(False, None, checks, official_duration_ms=duration,
                          quality=(result or {}).get("quality"), total_ms=None)

    viewed, source = delivery if delivery is not None else (state["ready_at"], "fixture_ready")
    started, submitted = state.get("started_at"), state.get("submitted_ms")
    if not all(type(value) in (int, float) and math.isfinite(value)
               for value in (viewed, started, submitted)):
        return unavailable("The total-time measurement is incomplete")
    if viewed > started or submitted < duration:
        return unavailable("The total-time measurement is out of order")
    return result | {"checks": result["checks"] | {"submitted": True},
                     "official_duration_ms": duration, "timing_source": source,
                     "total_ms": (started - viewed) * 1000 + submitted}


def measure(truth, state, answer=None, answer_ms=None, *, delivery=None):
    if state.get("error"):
        return unavailable(state["error"])
    kind = truth["kind"]
    if kind in SUSTAINED:
        return sustained_attempt(truth, state, delivery)
    if state.get("started_at") is None:
        return unavailable("The fixture has not begun")
    if kind == "answer":
        return answer_score(truth, answer, answer_ms)
    if kind == "commits":
        return commits_score(truth, state["events"])
    if kind in ("trace", "modified"):
        return attempted_score(truth, state["events"], "drag", drag_checks)
    if kind == "keys":
        return attempted_score(truth, state["events"], "keys", key_checks)
    raise ValueError(f"Unknown scoring contract: {kind}")


def reference_key(task, level):
    return f"{task}/{level}"


def normalized(result, reference_ms=None):
    kind = result["status"]
    if kind == "unmeasured":
        return None
    if kind == "measured":
        return 100 * result["quality"] * result["official_duration_ms"] / result["total_ms"]
    if kind == "incorrect":
        return 0.0
    if kind == "correct":
        return None if reference_ms is None else 100 * min(1.0, reference_ms / max(1, result["duration_ms"]))
    raise ValueError(f"Unknown measurement outcome: {kind}")
