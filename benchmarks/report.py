"""Freeze reference times and aggregate independent Part I task cells."""

from collections import defaultdict
import hashlib
from html import escape
from itertools import product
import json
from statistics import mean, median

from scoring import normalized, reference_key
from tasks import CATALOG, DIMENSIONS, INDEX, LEVELS


def point(row):
    return row["task"], row["level"], row["seed"], row["repeat"]


def environment(row):
    context = row.get("codex", {}).get("context") or {}
    return (row["macos"], row["architecture"], tuple(row["display"]),
            context.get("model"), context.get("effort"), context.get("codex_version"))


def calibrate(rows, configuration, version):
    candidates = {}
    conditions = set()
    for row in rows:
        if (row["version"] != version or row["configuration"] != configuration
                or row["measurement"]["status"] != "correct"):
            continue
        key = point(row)
        if key in candidates:
            raise ValueError(f"Duplicate correct reference run for {key}")
        candidates[key] = row["measurement"]["duration_ms"]
        conditions.add(environment(row))
    if len(conditions) > 1:
        raise ValueError("Reference runs use inconsistent measurement conditions")
    by_cell = defaultdict(list)
    for (task, level, seed, repeat), elapsed in candidates.items():
        by_cell[reference_key(task, level)].append((seed, repeat, elapsed))
    times = {}
    insufficient = {}
    for name, measured in sorted(by_cell.items()):
        if len(measured) < 3:
            insufficient[name] = len(measured)
            continue
        times[name] = {"duration_ms": median(row[2] for row in measured), "runs": measured}
    if not times:
        raise ValueError("Calibrate after at least three correct independent runs in a completion cell")
    return {"version": version, "configuration": configuration, "environment": list(conditions),
            "times": times, "insufficient": insufficient}


def complete_mean(values):
    return mean(values) if values and all(value is not None for value in values) else None


def summarize(rows, plan, reference=None):
    if reference and reference["version"] != plan["version"]:
        raise ValueError("The timing reference belongs to another suite version")
    expected = set(product(plan["tasks"], plan["levels"], plan["seeds"], range(1, plan["repeats"] + 1)))
    times = reference["times"] if reference else {}
    configurations = []
    selected = set(plan["tasks"])
    full_plan = selected == INDEX.keys() and set(plan["levels"]) == set(LEVELS)
    for configuration in plan["configurations"]:
        valid = defaultdict(list)
        unavailable = []
        for row in rows:
            if row["configuration"] != configuration or row["version"] != plan["version"] or point(row) not in expected:
                continue
            evidence = row["measurement"]
            if evidence["status"] == "unmeasured":
                unavailable.append({"case": point(row), "reason": evidence["reason"]})
                continue
            valid[point(row)].append(row)
        duplicates = sorted(key for key, matching in valid.items() if len(matching) > 1)
        missing = sorted(expected - valid.keys())
        selected_rows = {key: matched[0] for key, matched in valid.items() if len(matched) == 1}
        conditions = {environment(row) for row in selected_rows.values()}
        versions = {row["binary_sha256"] for row in selected_rows.values()}
        cells = []
        for task in plan["tasks"]:
            for level in plan["levels"]:
                wanted = [(task, level, seed, repeat) for seed in plan["seeds"]
                          for repeat in range(1, plan["repeats"] + 1)]
                recorded = [selected_rows[key] for key in wanted if key in selected_rows]
                reference_time = times.get(reference_key(task, level), {}).get("duration_ms")
                results = [[row["seed"], row["repeat"], row["measurement"]] for row in recorded]
                normalized_values = [normalized(row[2], reference_time) for row in results]
                usages = [row["usage"] for row in recorded]
                scored = len(recorded) == len(wanted)
                calibrated = INDEX[task][0] in {"realtime", "asynchronous"} or reference_time is not None
                submissions = [row[2] for row in results if row[2]["status"] == "measured"]
                cells.append({
                    "task": task, "level": level, "measured": len(recorded), "expected": len(wanted),
                    "score": complete_mean(normalized_values) if scored and calibrated else None,
                    "reference_ms": reference_time, "runs": results,
                    "mean_official_quality": mean(item["quality"] for item in submissions) if submissions else None,
                    "mean_total_ms": mean(item["total_ms"] for item in submissions) if submissions else None,
                    "mean_tokens": mean(usage["total_tokens"] for usage in usages)
                    if scored and all(usage and usage["complete"] for usage in usages) else None,
                })
        questions = {}
        for task in plan["tasks"]:
            subset = [entry for entry in cells if entry["task"] == task]
            questions[task] = {field: complete_mean([item[field] for item in subset])
                               for field in ("score", "mean_tokens")}
        dimensions = {}
        for dimension, catalog in CATALOG.items():
            subset = [questions[task] for task in catalog if task in questions]
            dimensions[dimension] = {field: complete_mean([item[field] for item in subset])
                                     for field in ("score", "mean_tokens")} | {"questions": len(subset)}
        dimensions_present = [result for result in dimensions.values() if result["questions"]]
        comparable = len(conditions) == 1 and len(versions) == 1
        aggregate = {field: complete_mean([item[field] for item in dimensions_present])
                     if comparable else None for field in ("score", "mean_tokens")}
        configurations.append({
            "name": configuration, "cells": cells, "dimensions": dimensions, "missing": missing,
            "duplicates": duplicates, "unmeasured_attempts": unavailable,
            "environment": sorted(conditions, key=str), "binary_sha256": sorted(versions, key=str),
            "plan_score": aggregate["score"], "part_i_score": aggregate["score"] if full_plan else None,
            "mean_tokens": aggregate["mean_tokens"],
        })
    common_environment = (
        len(configurations) >= 2
        and all(entry["part_i_score"] is not None for entry in configurations)
        and all(entry["environment"] == configurations[0]["environment"] for entry in configurations)
    )
    paired = [entry for entry in configurations
              if entry["plan_score"] is not None and entry["mean_tokens"] is not None]
    frontier = None
    if len(paired) >= 2 and all(entry["environment"] == paired[0]["environment"] for entry in paired):
        frontier = []
        for entry in paired:
            score, tokens = entry["plan_score"], entry["mean_tokens"]
            dominated = any(other["plan_score"] >= score and other["mean_tokens"] <= tokens
                            and (other["plan_score"] > score or other["mean_tokens"] < tokens)
                            for other in paired)
            if not dominated:
                frontier.append(entry["name"])
    fingerprint = hashlib.sha256(json.dumps(reference, sort_keys=True).encode()).hexdigest() if reference else None
    return {"plan": plan, "reference_sha256": fingerprint, "official_matrix": full_plan,
            "common_environment": common_environment, "pareto_frontier": frontier,
            "configurations": configurations}


def display(value):
    return "—" if value is None else f"{value:,.2f}"


def render_html(report):
    columns = "".join(f"<th>{escape(label)}</th>" for label in DIMENSIONS.values())
    rows = ""
    cells = ""
    for entry in report["configurations"]:
        name = escape(entry["name"])
        values = "".join(f'<td>{display(item["score"])}</td>' for item in entry["dimensions"].values())
        rows += (f'<tr><th>{name}</th>{values}<td>{display(entry["plan_score"])}</td>'
                 f'<td>{display(entry["mean_tokens"])}</td></tr>')
        for cell in entry["cells"]:
            quality = cell["mean_official_quality"]
            time = cell["mean_total_ms"]
            cells += (
                f'<tr><td>{name}</td><th>{escape(cell["task"])}</th><td>{escape(cell["level"])}</td>'
                f'<td>{cell["measured"]}/{cell["expected"]}</td><td>{display(cell["score"])}</td>'
                f'<td>{display(100 * quality if quality is not None else None)}</td>'
                f'<td>{display(time / 1000 if time is not None else None)}</td>'
                f'<td>{display(cell["mean_tokens"])}</td></tr>'
            )
    reference = escape(report["reference_sha256"] or "No frozen timing reference")
    score_label = "Part I score" if report["official_matrix"] else "Planned subset score"
    frontier = escape(", ".join(report["pareto_frontier"] or []))
    frontier_summary = (
        f"<p>Pareto frontier among comparable configurations with complete scores and token data: {frontier}.</p>"
        if frontier else ""
    )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width">
<title>CUA benchmark · Part I</title>
<style>
body{{font:16px system-ui;background:#f5f7f4;color:#15312e;padding:1rem;margin:auto;max-width:1100px}}
table{{border-collapse:collapse;width:100%;background:#fff;margin-bottom:1.5rem}}
th,td{{border-bottom:1px solid #d2ded8;text-align:left;padding:.55rem;vertical-align:top}}
thead{{background:#e4eee8}} .table{{overflow-x:auto}} code{{overflow-wrap:anywhere}}
</style>
<h1>CUA benchmark · Part I</h1>
<p>Timing reference <code>{reference}</code></p>
<div class="table"><table><thead><tr><th>Configuration</th>{columns}<th>{score_label}</th>
<th>Mean tokens</th></tr></thead>
<tbody>{rows}</tbody></table></div>
{frontier_summary}
<h2>Difficulty cells</h2>
<div class="table"><table><thead><tr><th>Configuration</th><th>Question</th><th>Level</th>
<th>Measured</th><th>Score</th><th>Mean official quality (%)</th><th>Mean total time (s)</th>
<th>Mean tokens</th></tr></thead><tbody>{cells}</tbody></table></div>
</html>
"""
