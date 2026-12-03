"""Aggregate the same task instances across configurations and plot the tested points."""

from collections import defaultdict
from html import escape
from itertools import combinations
import json
from random import Random
from statistics import mean, quantiles


def key(row):
    return row["task"], row["seed"], row["repeat"]


def fingerprint(row):
    host = row.get("context") or {}
    desktop = row.get("desktop") or {}
    return (row["macos"], row["architecture"], host.get("model"), host.get("effort"),
            host.get("codex_version"), desktop.get("width"), desktop.get("height"),
            desktop.get("scale"), desktop.get("locale"))


def families_mean(tasks, field):
    grouped = defaultdict(list)
    for task in tasks:
        grouped[task["family"]].append(task[field])
    return mean(mean(values) for values in grouped.values())


def task_rows(runs, index):
    grouped = defaultdict(list)
    for row in runs:
        grouped[row["task"]].append(row)
    summaries = []
    for identifier, trials in sorted(grouped.items()):
        observations = [row["usage"] for row in trials if row["usage"]]
        known = len(observations) == len(trials) and all(u["complete"] for u in observations)
        summaries.append({
            "task": identifier, "family": index[identifier][0],
            "trials": len(trials), "successes": sum(row["success"] for row in trials),
            "success_rate": mean(row["success"] for row in trials),
            "disturbance_rate": mean(bool(row["foreground_violations"]) for row in trials),
            "mean_seconds": mean(row["seconds"] for row in trials)
            if all(row["seconds"] is not None for row in trials) else None,
            "mean_tokens": mean(u["total_tokens"] for u in observations) if known else None,
            "usage_observed": len(observations),
            "usage_complete": sum(u["complete"] for u in observations),
            "observed_tokens_lower_bound": sum(u["total_tokens"] for u in observations),
            "mean_usage": {field: mean(u[field] for u in observations) for field in
                           ("input_tokens", "cached_input_tokens", "uncached_input_tokens", "output_tokens")}
            if known else None,
        })
    return summaries


def summarize(rows, selected, version, index, plan=None):
    wanted = set(selected)
    by_configuration = defaultdict(list)
    for row in rows:
        if row["task"] in wanted:
            by_configuration[row["configuration"]].append(row)
    if plan:
        for label in plan["configurations"]:
            by_configuration[label]
        expected = {(task, seed, repeat) for task in wanted for seed in plan["seeds"]
                    for repeat in range(1, plan["repeats"] + 1)}
    else:
        expected = {key(row) for runs in by_configuration.values() for row in runs}
    no_instances = wanted - {k[0] for k in expected}
    configs = []
    for label, runs in sorted(by_configuration.items()):
        grouped = defaultdict(list)
        invalid = []
        for row in runs:
            if key(row) not in expected:
                continue
            if row["success"] is None or row["version"] != version:
                invalid.append((key(row), row["reason"] or "Incompatible benchmark version"))
                continue
            grouped[key(row)].append(row)
        duplicate = {k for k, variants in grouped.items() if len(variants) > 1}
        missing = expected - grouped.keys()
        valid_rows = [variants[0] for k, variants in grouped.items() if k not in duplicate]
        tasks = task_rows(valid_rows, index)
        environments = {fingerprint(row) for row in valid_rows}
        model_known = all(all(parts[2:]) for parts in environments)
        hashes = {row["binary_sha256"] for row in valid_rows}
        binary_observed = all(row["binary_sha256"] and row["observed_binary_pids"] for row in valid_rows)
        with_usage = all(row["usage"] and row["usage"]["complete"] for row in valid_rows)
        suite_complete = bool(tasks) and not (no_instances or missing or duplicate)
        configs.append({
            "configuration": label, "tasks": tasks, "valid_trials": len(valid_rows),
            "environment": [list(parts) for parts in sorted(environments, key=str)],
            "binary_sha256": sorted(hashes, key=str), "binary_observed": binary_observed,
            "suite_complete": suite_complete, "invalid_attempts": invalid,
            "missing_instances": sorted(missing), "duplicate_instances": sorted(duplicate),
            "success_rate": families_mean(tasks, "success_rate") if suite_complete else None,
            "disturbance_rate": families_mean(tasks, "disturbance_rate") if suite_complete else None,
            "mean_tokens": families_mean(tasks, "mean_tokens") if suite_complete and with_usage else None,
            "mean_usage": {field: families_mean(
                [task | {field: task["mean_usage"][field]} for task in tasks], field)
                           for field in ("input_tokens", "cached_input_tokens",
                                         "uncached_input_tokens", "output_tokens")}
            if suite_complete and with_usage else None,
            "eligible": suite_complete and with_usage and len(environments) == 1 and model_known
                        and binary_observed and len(hashes) == 1,
            "foreground_profiles": {str(k): (variants[0]["foreground_profile"],
                                            variants[0]["task_seconds"],
                                            variants[0]["native_app"],
                                            variants[0]["voice"] if variants[0]["family"] == "audio" else None)
                                    for k, variants in sorted(grouped.items()) if k not in duplicate},
        })
    observed_points = [entry for entry in configs if entry["eligible"]]
    matching_conditions = bool(observed_points) and all(
        (entry["environment"], entry["foreground_profiles"]) ==
        (observed_points[0]["environment"], observed_points[0]["foreground_profiles"])
        for entry in observed_points
    )
    frontier = []
    if matching_conditions:
        for entry in observed_points:
            if not any(dominates(other, entry) for other in observed_points):
                frontier.append(entry["configuration"])
    pairs = [paired_interval(a, b) for a, b in combinations(observed_points, 2)] if matching_conditions else []
    return {
        "benchmark_version": version, "task_ids": sorted(wanted),
        "instances_per_configuration": len(expected),
        "tasks_without_instances": sorted(no_instances),
        "configurations": configs, "matching_conditions": matching_conditions,
        "point_estimate_frontier": frontier, "paired_differences": pairs,
    }


def dominates(a, b):
    return (a["success_rate"] >= b["success_rate"] and a["mean_tokens"] <= b["mean_tokens"]
            and (a["success_rate"] > b["success_rate"] or a["mean_tokens"] < b["mean_tokens"]))


def paired_interval(a, b):
    by_family = defaultdict(list)
    right = {row["task"]: row for row in b["tasks"]}
    for left in a["tasks"]:
        other = right[left["task"]]
        by_family[left["family"]].append((other["success_rate"] - left["success_rate"],
                                         other["mean_tokens"] - left["mean_tokens"]))
    result = {"a": a["configuration"], "b": b["configuration"],
              "success_percentage_points_b_minus_a": 100 * (b["success_rate"] - a["success_rate"]),
              "tokens_b_minus_a": b["mean_tokens"] - a["mean_tokens"]}
    # Resample task prototypes, paired across configurations, within each family.
    if min(map(len, by_family.values())) < 3:
        return result | {"bootstrap_95": None}
    random = Random(37)
    deltas = []
    for _ in range(3000):
        sampled = [random.choices(group, k=len(group)) for group in by_family.values()]
        deltas.append((100 * mean(mean(x for x, _ in group) for group in sampled),
                       mean(mean(y for _, y in group) for group in sampled)))
    intervals = []
    for series in zip(*deltas):
        bounds = quantiles(series, n=40, method="inclusive")
        intervals.append([bounds[0], bounds[-1]])
    return result | {"bootstrap_95": {"success_percentage_points": intervals[0], "tokens": intervals[1]}}


def render_html(summary):
    data = json.dumps(summary, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")
    frontier = set(summary["point_estimate_frontier"])
    rows = []
    for row in summary["configurations"]:
        score = f'{100 * row["success_rate"]:.1f}%' if row["success_rate"] is not None else "—"
        tokens = f'{row["mean_tokens"]:,.0f}' if row["mean_tokens"] is not None else "—"
        label = escape(row["configuration"])
        state = ("Frontier" if row["configuration"] in frontier else
                 "Measured" if row["eligible"] else "Incomplete or unverified")
        rows.append(f"<tr><th>{label}</th><td>{score}</td><td>{tokens}</td>"
                    f'<td>{row["valid_trials"]}</td><td>{state}</td></tr>')
    table = "".join(rows)
    return f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Selvedge shared-desktop benchmark</title>
<style>
body{{font:16px system-ui;max-width:980px;margin:2rem auto;padding:0 1rem;background:#fbfaf7;color:#1e2b33}}
table{{border-collapse:collapse;width:100%}}th,td{{border-bottom:1px solid #c7c9c7;padding:.6rem;text-align:left}}
canvas{{display:block;width:100%;height:auto;background:white;border:1px solid #cbcfcc;margin:1rem 0}}
p{{max-width:72ch}} code{{font-size:.9rem}}
</style>
<h1>Selvedge shared-desktop benchmark</h1>
<table><thead><tr><th scope="col">Configuration</th><th scope="col">Success</th>
<th scope="col">Tokens per task</th><th scope="col">Valid trials</th><th scope="col">Status</th></tr></thead>
<tbody>{table}</tbody></table>
<canvas id="plot" width="940" height="425" aria-label="Success rate versus mean tokens per task"></canvas>
<p id="notice"></p>
<script>
const report={data};
const plot=document.getElementById("plot"), ctx=plot.getContext("2d");
const points=report.matching_conditions ? report.configurations.filter(c=>c.eligible) : [];
const notice=document.getElementById("notice");
notice.textContent=points.length ? "Colored points are on the observed Pareto frontier." :
    "No fully observed configurations on a common paired suite are ready to plot.";
const x0=76,y0=350,w=814,h=302;
const max=Math.max(1,...points.map(c=>c.mean_tokens))*1.15;
ctx.font="14px system-ui";ctx.fillStyle="#283c42";ctx.strokeStyle="#c7d2d1";
for(let i=0;i<=5;i++){{
    const y=y0-i*h/5,x=x0+i*w/5;
    ctx.beginPath();ctx.moveTo(x0,y);ctx.lineTo(x0+w,y);ctx.stroke();
    ctx.fillText((i*20)+"%",24,y+4);
    ctx.fillText(Math.round(i*max/5).toLocaleString(),x-10,y0+23);
}}
ctx.fillText("Task success",24,24); ctx.fillText("Mean tokens per assigned task",x0+250,y0+55);
for(const item of points){{
    const x=x0+item.mean_tokens/max*w,y=y0-item.success_rate*h;
    ctx.fillStyle=report.point_estimate_frontier.includes(item.configuration) ? "#08735a" : "#677b90";
    ctx.beginPath();ctx.arc(x,y,6,0,Math.PI*2);ctx.fill();
    ctx.fillText(item.configuration,x+9,y+4);
}}
</script></html>
"""
