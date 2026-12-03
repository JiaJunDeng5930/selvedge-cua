# Selvedge shared-desktop benchmark

The measured system is a normal **local Codex desktop chat** using the installed
Selvedge MCP plugin. The benchmark prepares a task, simulates someone using the
foreground, and scores the task from independent evidence. It reads the saved
Codex record for tool use and tokens. The harness does not start Codex or call a
model.

Run on a lit, unlocked macOS console with a disposable GUI login and a desktop
where synthetic input is safe. Use the same display, locale, Codex build, model
and reasoning effort throughout a comparison. A Swift witness uses macOS
keyboard events, focus observations and the editor's received text. Files,
service records, mail drafts and audio clips are local benchmark data. The
watcher starts foreground activity when it sees the task prompt in the Codex
log, so opening the doing chat and sending the task on the same Mac happens
before the observation window. An early tool call before the witness is ready
invalidates the attempt.

## Run from Codex

1. Install the Selvedge build being measured with the
   [normal Codex plugin setup](../README.md#install-selvedge-in-the-codex-app).
   Start a fresh plugin connection when changing versions. Keep the original
   binary available at its installed path and do not replace it during a run.
   Close other Selvedge sessions for a clean version comparison. Use a new
   local chat with a neutral workspace for each attempt. The doing chat gets
   the task prompt, the loaded Selvedge plugin and the target UI.
2. From a separate control chat or a local terminal, prepare the trial with the
   commands below. The prompt includes a unique run marker and the target PIDs.
   Put the **entire prompt** in the doing chat, @-mention Selvedge, and send it.
   Let the witness take focus. The benchmark window types automatically.
3. Wait for the Codex turn to finish and the witness window to close before
   interacting with the test desktop again. Grade the recorded run from the
   controller. Keep the same task ID, seed and repeat index for the other
   configuration.

Requirements for preparation are Python 3.11 or later, Xcode command-line
tools, and normal macOS permission to post synthetic keyboard events for the
witness. The first preparation compiles the Swift helpers into the benchmark
output root. Helpers with application bundles use local ad hoc signing. The
tested Selvedge installation needs its normal permissions for the chosen task.
Numbers, Preview and TextEdit are required for their respective native
tasks. Close already running instances of those apps in the test login so the
runner can own the launched process and close it afterward. Audio tasks use
macOS `say` to generate speech files for two separate players. The synthesis
voice defaults to Samantha. Select an installed voice with `--voice` and keep
it fixed across the comparison. The tested plugin supplies transcription.

List the available tasks and freeze a small paired experiment:

```sh
python3 benchmarks/bench.py list
python3 benchmarks/bench.py plan --tasks same-name-attachment register-calendar numbers-budget \
  --configurations baseline candidate --seeds 36 --repeats 1
```

Prepare one cell of that plan. Supply the path of the executable that the
installed MCP configuration actually launches:

```sh
python3 benchmarks/bench.py prepare same-name-attachment --seed 36 --repeat 1 \
  --configuration baseline --binary '/absolute/path/to/installed/selvedge-cua-mcp'
```

After the doing chat finishes, use the run directory printed by `prepare`:

```sh
python3 benchmarks/bench.py grade '/absolute/path/to/run'
python3 benchmarks/bench.py report --html target/desktop-benchmark/pareto.html
```

Use `--root /absolute/path` **before** the subcommand when starting a different
plan. Omit `--tasks` when planning the full suite. The default plan uses seeds
36 and 81 with one attempt per seed. A repeat is an independent new Codex chat
on the same task and seed. Alternate the order of configurations across
instances. `--sessions` overrides the local Codex session directory
(`~/.codex/sessions` by default), and `--tool-server` can name a non-default
Selvedge server namespace observed in the saved session. Do not make tool calls
outside the selected Selvedge tool in the doing chat.

If a turn is still running when the witness closes at the benchmark deadline,
stop it in Codex. `close RUN` ends capture and tears down the benchmark
applications. It does not send a command to Codex. Wait for the prior doing
chat to stop before preparing a new task. An infrastructure-invalid run can
be repeated with the same plan cell. Each attempt keeps its original evidence.

## Score and evidence

- **Success** requires acceptance by the task's verifier, an undisturbed
  foreground and use of the selected Selvedge tool. The verifier reads saved
  application state, actual files or task answers. Application attempts that
  finish with wrong results, time out or are interrupted remain in the task
  denominator. A late witness, a run started using an existing chat, and a
  failed desktop setup are invalid and reported separately.
- **Tokens** come from the task turn in the Codex record. The reader uses the
  difference between cumulative usage snapshots, or deduplicates per-response
  records by response ID when cumulative usage is absent. Total tokens are
  input including cache plus output. Cached input, uncached input and output
  are preserved. Interrupted runs retain observed consumption as a lower
  bound. Missing or partial usage leaves the configuration's horizontal
  coordinate incomplete; it is never filled with zero for comparison.
- **Comparison** first averages repeats and seeds within each task, then tasks
  within the family, and finally families equally. Success and token totals
  use the same weights. A planned cell cannot be silently dropped or counted
  twice. A plotted comparison requires a complete paired design, recorded
  model, Codex version and reasoning effort, matched foreground profiles
  and a running Selvedge executable observed at the declared binary path.
  Process listing may be unavailable from a jailed control shell; use a local
  control terminal with appropriate privileges in that case. The recorded
  SHA-256 identifies the binary file, and the live path check corroborates the
  running configuration. If different builds share one installed path, use a
  fresh connection after reinstalling and before sending each prompt.
- **Reporting** emits structured JSON and, optionally, a standalone HTML chart.
  The plotted frontier uses observed points. The report includes paired
  differences with task-family bootstrap intervals when at least three
  different task prototypes are present in every selected family. A small
  pilot is useful for fixing the harness and checking scenarios before running
  a complete comparison.

A run directory contains the printed prompt, configuration, desktop witness,
application evidence, a snapshot of the submitted artifact where applicable,
and the graded result. The watcher stores a link to the matching Codex log
rather than copying full chats. A new graded run on one desktop is serialized
through a per-user lease. Use disposable test data and keep the controller's
run directory out of the doing chat's project. The tool-use audit and task
verifiers are intended for controlled evaluation.

The two witness profiles share the same basic permission boundary. `typing`
keeps entering text in one front window. `editing` also changes the active
editor and publishes and pastes user clipboard text. Both observe focus,
window coverage and system pointer movement. To calibrate on a test desktop,
deliberately take and restore focus during one attempt, then try altering the
next pasted text during an editing attempt. Compare these records with an
undisturbed run. Record evidence independently from what the agent claims.

See [tasks and reference procedures](TASKS.md) for the 27 scenarios, their
provenance and applicable application dependencies.
