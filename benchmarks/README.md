# Selvedge CUA benchmark · Part I

Part I measures six controlled CUA dimensions on a real macOS desktop. It
contains 18 task generators with three difficulty levels each. The
[design](DESIGN.md) defines the measurements, task parameters, and reference
time calibration. The [task instructions](TASKS.md) describe each question.

The harness writes a seeded task instance, opens the fixture, records native
application evidence, and scores it. Use a fresh ordinary **local Codex chat**
with the installed Selvedge plug-in to do a task. The runner does not start
Codex or make model calls. For real-time and asynchronous questions, the
fixture opens the task windows for practice. Try the controls and restart
practice freely. Press Begin for the single official attempt, then press
Submit result when the window ends. For the other questions, Begin reveals
the first challenge in the same window and starts the fixture clock.

Requirements are macOS with a lit, unlocked console, Python 3.11 or later,
Xcode command-line tools, and an ordinarily configured Selvedge installation.
The Swift fixture is compiled on first preparation. Native input goes to the
test application. The harness neither simulates an unrelated desktop user
nor monitors other apps. Use a quiet, reproducible desktop and the same
machine, display, Codex settings and reference file for comparisons.

## Commands

Run from the repository root:

```sh
python3 benchmarks/bench.py list
python3 benchmarks/bench.py generate trace-path /tmp/cua-trace-36 --level easy --seed 36
python3 benchmarks/bench.py --root target/cua-pilot plan \
  --tasks record-lookup trace-path dispatch-alerts --levels easy --seeds 36 81 127 \
  --configurations reference candidate
```

The generate command writes participant fixture data, separate verifier truth,
and a task description in a new directory. It opens no applications. A plan
is immutable for its output root. Omit task and level filters to use Part I in
full. Use another root for a changed plan.

```sh
python3 benchmarks/bench.py --root target/cua-pilot prepare record-lookup \
  --level easy --seed 36 --configuration candidate
```

If identifying an installed build, pass `--binary` with the executable's real
path. The record includes its SHA-256. Paste the printed prompt into a fresh
local Codex chat and attach Selvedge. Do not provide the grading directory to
the participant. The prompt identifies the fixture PID and the Begin window.
Use a fresh Selvedge connection after changing the installed build.

The runner prints a directory for each attempt:

```sh
python3 benchmarks/bench.py status '/absolute/path/to/run'
python3 benchmarks/bench.py grade '/absolute/path/to/run' --close
```

For fixed-duration tasks, wait for the fixture to reach `submitted` before
closing it. An attempt retired without submission scores zero. A completion
task uses its application commits at the moment the
evidence is frozen. It can be scored even before a final Codex message if the
requested application output has already been recorded. Observation questions
need a final JSON answer. The grader attempts to find the run marker in the
local Codex log, and uses the time of the observed answer. Pass
`--codex-log /path/to/rollout.jsonl` to select a particular log, including
an archived one. Calibration operators outside Codex can submit a JSON
answer at the end of their attempt using `grade --answer '{...}' --close`.
The command records the answer at submission time. Only one fixture owns the
desktop at a time. Use `close RUN` to retire an abandoned fixture without
grading it. A recorded run includes the raw application journal, task truth,
measurement, and any corresponding Codex usage.

## Calibrate and report

Run independent reference trials on the same question and level. Freeze the
timing file after at least three correct reference observations per completion
cell. Use a separate reference operator or configuration whose meaning is
documented in the report. A reference operator must use the actual fixture.

```sh
python3 benchmarks/bench.py --root target/cua-pilot calibrate \
  --configuration reference --output target/cua-pilot/reference.json
python3 benchmarks/bench.py --root target/cua-pilot report \
  --reference target/cua-pilot/reference.json --html target/cua-pilot/report.html
```

A successful completion reports measured time even if no reference exists.
For real-time and asynchronous questions, the report includes official
quality, total time from prompt to submission, and the combined score.
The report shows missing cells, duplicates, reference
identity, per-question results and each dimension. It only publishes a
Part I total for the complete planned catalog and difficulty range. Token
counts come from Codex telemetry when available and remain diagnostic. A
partial or missing usage observation is left explicit. Where at least two
configurations have a complete score and complete token usage under the same
conditions, the report shows the Pareto frontier for higher score and lower
mean tokens per trial.

Run offline generator and verifier checks:

```sh
python3 -m unittest discover -s benchmarks -p 'test_*.py'
```
