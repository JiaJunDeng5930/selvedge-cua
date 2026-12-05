import json
import unittest

from report import calibrate, summarize
from scoring import measure, normalized
from tasks import INDEX, LEVELS, generate


def event(kind, value, ms=1000, channel="canvas"):
    return {"kind": kind, "value": value, "ms": ms, "channel": channel}


def state(events=(), samples=()):
    return {"started_at": 1550, "status": "finished", "events": list(events), "samples": list(samples)}


def submitted(truth, events=(), samples=()):
    return state(events, samples) | {"ready_at": 1550, "status": "submitted",
                                    "submitted_ms": truth["duration_ms"]}


def centerline(truth):
    result = []
    for index, (start, end) in enumerate(zip(truth["path"], truth["path"][1:])):
        for step in range(17):
            fraction = step / 16
            result.append({"x": start[0] + fraction * (end[0] - start[0]),
                           "y": start[1] + fraction * (end[1] - start[1]),
                           "shift": truth.get("shift", [False] * len(truth["path"]))[index]})
    return result


def samples(truth):
    return [{"ms": ms, "target_x": 100, "target_y": 100, "x": 100, "y": 100}
            for ms in range(0, truth["duration_ms"] + 1, 250)]


def async_evidence(truth):
    events = []
    for item in truth["schedule"]:
        identity = {k: item[k] for k in ("id", "revision", "action")}
        events.append(event("stimulus", identity, item["at_ms"] + 1, item["channel"]))
        expected = truth["expected"][item["id"]]
        if expected["revision"] == item["revision"]:
            events.append(event("ack", identity, item["at_ms"] + 12, item["channel"]))
    used = set()
    for item in truth["work_schedule"]:
        value = {key: item[key] for key in ("id", "value")}
        events.append(event("work-stimulus", value, item["at_ms"] + 1, "main"))
        if item["wave"] not in used:
            used.add(item["wave"])
            events.append(event("work", value, item["at_ms"] + 12, "main"))
        elif truth["minimum_work"] > 3:
            events.append(event("work", value, item["at_ms"] + 18, "main"))
    return sorted(events, key=lambda item: item["ms"])


class GeneratorsAndVerifiers(unittest.TestCase):
    def test_every_pilot_cell_has_repeatable_fixture_and_pass_and_fail_evidence(self):
        for task in INDEX:
            for level in LEVELS:
                with self.subTest(task=task, level=level):
                    instance = generate(task, level, 36)
                    self.assertEqual(instance, generate(task, level, 36))
                    self.assertNotEqual(instance, generate(task, level, 81))
                    self.assertTrue(instance.prompt)
                    self.assertTrue(instance.fixture.get("canvas") or instance.fixture.get("windows"))
                    truth = instance.truth
                    kind = truth["kind"]
                    if kind == "answer":
                        good = measure(truth, state(), json.dumps(truth["expected"]), 1000)
                        bad = measure(truth, state(), "{}", 1000)
                    elif kind == "commits":
                        data = [event("commit", truth["expected"][ch], 1000 + i, ch)
                                for i, ch in enumerate(truth["channels"])]
                        good = measure(truth, state(data))
                        bad = measure(truth, state(data[:-1]))
                    elif kind in ("trace", "modified"):
                        points = centerline(truth)
                        good = measure(truth, state([event("drag", points)]))
                        bad = measure(truth, state([event("drag", [points[0], points[-1]])]))
                    elif kind == "keys":
                        times = [0]
                        for gap in truth["gaps"]:
                            times.append(times[-1] + gap)
                        keys = [{"key": key, "ms": at} for key, at in zip(truth["keys"], times)]
                        good = measure(truth, state([event("keys", keys)]))
                        bad = measure(truth, state([event("keys", keys[::-1])]))
                    elif kind == "interception":
                        data = [event("click", {"passage": i, "x": 1, "y": 2,
                                                "target_x": 1, "target_y": 2}, i + 1)
                                for i in range(truth["passages"])]
                        good = measure(truth, submitted(truth, data, samples(truth)))
                        bad = measure(truth, submitted(truth, [], samples(truth)))
                    elif kind in ("tracking", "steering"):
                        data = samples(truth)
                        good = measure(truth, submitted(truth, [], data))
                        for sample in data:
                            sample["x"] += 1000
                        bad = measure(truth, submitted(truth, [], data))
                    else:
                        data = async_evidence(truth)
                        good = measure(truth, submitted(truth, data))
                        bad = measure(truth, submitted(truth, [item for item in data if item["kind"] != "work"]))
                    self.assertEqual(normalized(good, 1100), 100)
                    self.assertEqual(normalized(bad, 1000), 0)

    def test_correct_commit_keeps_its_time_across_a_chat_cutoff(self):
        truth = {"kind": "commits", "expected": {"x": {"cell": "A"}},
                 "channels": ["x"], "ordered": False}
        correct = event("commit", {"cell": "A"}, 1450, "x")
        wrong = event("commit", {"cell": "B"}, 1800, "x")
        fixed = event("commit", {"cell": "A"}, 2300, "x")
        trace = state([correct]) | {"status": "closed"}
        self.assertEqual(measure(truth, trace)["duration_ms"], 1450)
        self.assertEqual(measure(truth, state([correct, wrong]))["status"], "incorrect")
        self.assertEqual(measure(truth, state([correct, wrong, fixed]))["duration_ms"], 2300)

    def test_modifier_state_is_an_independent_precision_constraint(self):
        truth = generate("modified-drag", "hard", 36).truth
        points = centerline(truth)
        for point in points:
            point["shift"] = False
        result = measure(truth, state([event("drag", points)]))
        self.assertTrue(result["checks"]["inside_corridor"])
        self.assertFalse(result["checks"]["modifier_regions"])

    def test_sampler_weights_time_and_rejects_a_gap(self):
        truth = generate("pointer-track", "easy", 36).truth
        data = samples(truth)
        for sample in data:
            if sample["ms"] >= 7500:
                sample["x"] = 1000
        self.assertEqual(measure(truth, submitted(truth, [], data))["quality"], 0.5)
        self.assertEqual(measure(truth, submitted(truth, [], data[:4] + data[12:]))["status"], "unmeasured")

    def test_sustained_score_includes_preparation_and_time_to_submit(self):
        truth = generate("pointer-track", "easy", 36).truth
        data = samples(truth)
        for sample in data:
            if sample["ms"] >= 12000:
                sample["x"] = 1000
        evidence = submitted(truth, samples=data) | {"ready_at": 1540, "submitted_ms": 20000}
        manual = measure(truth, evidence)
        self.assertEqual((manual["timing_source"], manual["quality"], manual["total_ms"]),
                         ("fixture_ready", 0.8, 30000))
        self.assertEqual(normalized(manual), 40)
        codex = measure(truth, evidence, delivery=(1545, "codex_prompt"))
        self.assertEqual((codex["timing_source"], codex["total_ms"], normalized(codex)),
                         ("codex_prompt", 25000, 48))

    def test_sustained_window_must_be_submitted_with_valid_timing(self):
        truth = generate("pointer-track", "easy", 36).truth
        evidence = submitted(truth, samples=samples(truth))
        finished = evidence | {"status": "finished", "retired": True, "submitted_ms": None}
        self.assertEqual(normalized(measure(truth, finished)), 0)
        practice = {"ready_at": 1540, "status": "closed", "retired": True}
        result = measure(truth, practice)
        self.assertEqual((result["quality"], normalized(result)), (None, 0))
        self.assertIsNone(normalized(measure(truth, evidence, delivery=(1560, "codex_prompt"))))
        self.assertIsNone(normalized(measure(truth, evidence | {"submitted_ms": 14800})))

    def test_async_duplicates_late_acks_stale_revisions_and_missing_delivery(self):
        truth = generate("revised-alerts", "hard", 36).truth
        data = async_evidence(truth)
        acknowledgements = [item for item in data if item["kind"] == "ack"]
        replaced = next(item for item in acknowledgements if item["value"]["revision"] == "2")
        revised = data[:]
        revised.remove(replaced)
        revised.append(replaced | {"value": replaced["value"] | {"revision": "1"}})
        another = next(item for item in acknowledgements if item is not replaced)
        deadline = truth["expected"][another["value"]["id"]]["deadline_ms"]
        revised.remove(another)
        revised.append(another | {"ms": another["ms"] + deadline})
        duplicate = next(item for item in acknowledgements if item not in (another, replaced))
        revised.append(duplicate)
        result = measure(truth, submitted(truth, revised))
        self.assertTrue(result["checks"]["main_work_minimum"])
        self.assertEqual(result["acknowledged"], len(truth["expected"]) - 2)
        stimulus = next(item for item in data if item["kind"] == "stimulus")
        data.remove(stimulus)
        self.assertEqual(measure(truth, submitted(truth, data))["status"], "unmeasured")

    def test_async_revisions_use_their_own_deadline(self):
        truth = generate("revised-alerts", "hard", 36).truth
        events = async_evidence(truth)
        revision = next(e for e in events if e["kind"] == "ack" and e["value"]["revision"] == "2")
        revision["ms"] += 1000
        self.assertEqual(measure(truth, submitted(truth, events))["acknowledged"], len(truth["expected"]) - 1)

    def test_async_requires_work_during_each_wave(self):
        truth = generate("dispatch-alerts", "hard", 36).truth
        data = async_evidence(truth)
        records = [item for item in truth["work_schedule"] if item["wave"] == 3]
        missed = {item["id"] for item in records}
        data = [item for item in data if item["kind"] != "work" or item["value"]["id"] not in missed]
        result = measure(truth, submitted(truth, data))
        self.assertTrue(result["checks"]["main_work_minimum"])
        self.assertFalse(result["checks"]["all_work_waves"])
        self.assertEqual(result["quality"], 0)
        data.append(event("work", {"id": records[0]["id"], "value": records[0]["value"]}, 1000, "main"))
        self.assertFalse(measure(truth, submitted(truth, data))["checks"]["all_work_waves"])
        data = [item for item in data if item["kind"] != "work-stimulus" or item["value"]["id"] not in missed]
        self.assertEqual(measure(truth, submitted(truth, data))["status"], "unmeasured")

    def test_practice_uses_a_different_instance_of_the_same_question(self):
        for task, (dimension, _) in INDEX.items():
            if dimension in ("realtime", "asynchronous"):
                fixture = generate(task, "hard", 127).fixture
                key = "canvas" if dimension == "realtime" else "schedule"
                self.assertNotEqual(fixture[key], fixture["practice"][key])

    def test_hard_alerts_overlap_while_later_work_starts_hidden(self):
        for seed in (36, 81, 127):
            instance = generate("window-alerts", "hard", seed)
            truth = instance.truth
            arrivals = sorted(item["at_ms"] for item in truth["schedule"])
            self.assertLess(arrivals[2] - arrivals[0], truth["schedule"][0]["deadline_ms"])
            main = next(window for window in instance.fixture["windows"] if window["id"] == "main")
            self.assertTrue(all(item["id"] not in main["html"] for item in truth["work_schedule"]))

    def test_tracking_difficulty_varies_speed_after_begin(self):
        changes = [generate("pointer-track", level, 36).fixture["canvas"]["motion_changes"] for level in LEVELS]
        self.assertEqual([len(level) for level in changes], [0, 4, 8])
        self.assertTrue(all(item["multiplier"] > 0 for item in changes[1]))
        self.assertTrue(any(item["multiplier"] < 0 for item in changes[2]))


class ReferenceAndAggregation(unittest.TestCase):
    def row(self, task, level, seed, elapsed, configuration="reference"):
        return {"version": 2, "configuration": configuration, "task": task, "level": level,
                "seed": seed, "repeat": 1, "macos": "test", "architecture": "arm64", "display": [1000, 800],
                "binary_sha256": "test", "measurement": {"status": "correct", "duration_ms": elapsed},
                "usage": {"complete": True, "total_tokens": 300}}

    def test_calibration_uses_three_runs_and_freezes_a_median(self):
        rows = [self.row("trace-path", "easy", n, t) for n, t in enumerate((900, 3210, 1500))]
        with self.assertRaises(ValueError):
            calibrate(rows[:2], "reference", 2)
        reference = calibrate(rows, "reference", 2)
        self.assertEqual(reference["times"]["trace-path/easy"]["duration_ms"], 1500)

    def test_partial_plan_math_and_duplicate_evidence(self):
        plan = {"version": 2, "tasks": ["trace-path", "pointer-track"], "levels": ["easy"],
                "seeds": [1], "repeats": 1, "configurations": ["candidate"]}
        a = self.row("trace-path", "easy", 1, 2000, "candidate")
        b = self.row("pointer-track", "easy", 1, 0, "candidate")
        b["measurement"] = {"status": "measured", "quality": 0.5, "official_duration_ms": 15000,
                            "total_ms": 30000}
        reference = {"version": 2, "times": {"trace-path/easy": {"duration_ms": 1000}}}
        output = summarize([a, b], plan, reference)["configurations"][0]
        self.assertEqual(output["plan_score"], 37.5)
        sustained = next(cell for cell in output["cells"] if cell["task"] == "pointer-track")
        self.assertEqual((sustained["mean_official_quality"], sustained["mean_total_ms"]), (0.5, 30000))
        self.assertIsNone(output["part_i_score"])
        self.assertEqual(output["mean_tokens"], 300)
        self.assertIsNone(summarize([a, b], plan)["configurations"][0]["plan_score"])
        duplicate = summarize([a, a, b], plan, reference)["configurations"][0]
        self.assertEqual(duplicate["duplicates"], [("trace-path", "easy", 1, 1)])
        self.assertIsNone(duplicate["plan_score"])

    def test_pareto_frontier_uses_two_independent_observations(self):
        plan = {"version": 2, "tasks": ["trace-path"], "levels": ["easy"],
                "seeds": [1], "repeats": 1,
                "configurations": ["fast", "efficient", "dominated", "missing-usage"]}
        reference = {"version": 2, "times": {"trace-path/easy": {"duration_ms": 1000}}}
        rows = [self.row("trace-path", "easy", 1, t, name)
                for t, name in zip((1000, 1250, 2000, 950), plan["configurations"])]
        rows[1]["usage"]["total_tokens"] = 200
        rows[3]["usage"] = None
        self.assertEqual(summarize(rows, plan, reference)["pareto_frontier"], ["fast", "efficient"])
        rows[1]["display"] = [2000, 1600]
        self.assertIsNone(summarize(rows, plan, reference)["pareto_frontier"])


if __name__ == "__main__":
    unittest.main()
