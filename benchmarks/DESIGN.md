# Selvedge CUA benchmark, Part I

The [design discussion](chatgpt-conversation://6b126ae5-1978-83e8-95e0-3d9b56999854)
defines a controlled benchmark in six dimensions, followed by a real-application
benchmark. This implementation covers the controlled benchmark.

## Measurement

Each question declares one observable objective. Difficulty changes an
explicit parameter of the question. Seeds independently choose concrete data
or geometry. Questions in the same dimension have different challenges.
The fixture displays Begin in the first task window on a lit, unlocked macOS
desktop. Begin presents the official instance in the same window and starts
a native monotonic clock. Benchmark comparisons use matching suite versions.
A normal local Codex chat can act through the installed Selvedge plug-in.
The harness never starts Codex or invokes a model. A reference operator can
drive the same fixture. The scoring contract is based on task evidence
rather than desktop foreground activity, the participant's tool choices,
or whether the Codex turn has already ended.

**Completion questions.** Correctness and the task's indispensable quality
constraints are gates. The first correct commit is the completion time if
the final committed state still passes. A later incorrect commit revokes
success. Intermediate edits and routes are unrestricted. The trajectory
itself is a requested result for precision questions. Read-only questions
use an explicitly structured answer supplied by the participant and the
time it is supplied. Application tasks take the finish time from fixture
events. A correct result scores `100 × min(1, Tref / T)`. An evaluated
incorrect or missing result scores zero. An infrastructure failure is
unmeasured. A safety cutoff can preserve observed evidence without turning an
already completed correct result into a failure.

**Reference times.** Freeze the median from at least three independent correct
reference runs for each completion question and difficulty under declared
conditions. A correct run without its reference still reports its duration.
It has no normalized score. The report identifies the reference file used.
The initial difficulty settings are pilot values. Declare a new suite version
when calibrated parameter ranges or scoring rules change.

**Difficulty calibration.** Run the same participant settings and seeds across
levels. Give the participant the task prompt and application surface. Record
raw outcomes and timings for each level. Compare those results before using a
level in a published comparison. A fixture acceptance script can use verifier
data to exercise a judge. Such a run supplies no evidence about difficulty or
participant performance.

**Sustained questions.** The real-time and asynchronous questions have an
open-ended practice phase. The task windows and controls are available before
the official clock starts. The participant can observe, act, see the results
in the application, and restart practice as many times as needed. Practice
uses a separate deterministic draw at the same difficulty. Both tools get
the same practice instance and the same official instance for a given seed.

Begin starts the sole official attempt. It resets the canvas, held input and
event queue. Practice events and samples are excluded from the official
journal. The official instance runs for 15 seconds in real-time questions
and 25 seconds in asynchronous questions. When the window ends, official
evidence is frozen and the application enables Submit result. The first
submission ends the total-time measurement. Further input cannot change the
result.

Pointer and steering tasks score the proportion of that interval within the
requested error bound. Interception scores the fraction of target passages
hit. The fixture samples target state and received input independently of
Codex. Pointer tracking also samples when received input enters or leaves
the tolerance region between target updates. A stalled measurement is
unmeasured, whereas observed inactive control is a real zero. The asynchronous
tasks score timely correct response rates
after an absolute correct-throughput minimum and one correct submission in
each primary-work wave. Work is revealed in three seed-dependent waves with
alerts arriving during each wave. A new wave replaces its predecessor's work.
Higher levels bunch more alerts inside a shorter time span. A response
must match the event's ID, owning window, requested action and current
revision. Each event counts once, with enough time for a response before
the measurement interval ends. Stale revisions cannot earn credit.

Let `Q` be that official quality ratio, `D` the fixed official duration, and
`T` the total time from delivery of the task prompt to Submit result. A local
manual run starts `T` when the practice surface is shown. Report the timing
source with each result. A Codex run uses the prompt timestamp for the time
before Begin and the fixture's monotonic clock from Begin to submission.
The final score is `100 × Q × D / T`. For example, 80% quality on a 15-second
question scores 40 with 30 seconds total and 20 with 60 seconds total. Practice
and time spent submitting both count toward `T`. A retired attempt without
submission scores zero. Fixture failures, missing evidence from a finished
official window and invalid timing evidence are unmeasured. Report `Q`, `D`
and `T` independently of the combined score.

Suite version 5 applies this rule to these six questions. The other twelve
questions retain the existing reference-time scoring rule.

**Aggregation.** Average seeds and repeats within each difficulty, difficulty
cells within each question, questions within each dimension, and finally the
six dimension scores equally. A full total requires a complete planned
matrix and reference times. Publish the raw matrix and its missing cells.
Token use, tool calls and other diagnostics are retained independently.
Fix the task plan, seeds, fixture version, model settings and environment
before comparisons. The earlier nine-family prototype uses different
questions and scoring. Its scores cannot enter a Part I report.

## Task catalog

Levels are easy, medium and hard in that order. These parameters define the
pilot range, not its measured operating limits.

| Dimension and question | Parameters | Evidence |
| --- | --- | --- |
| Observation · Record lookup | 30/120/360 records; seed chooses order, codes and distractors | Correct code and status for the requested ID |
| Observation · Window census | 2/4/7 windows; seed changes title order and receipt strings | Complete title-to-receipt map |
| Observation · Visual tile search | 4/6/8 square tile grid; seed chooses unique marker and distractors | Exact row and column of the marker, rendered on a canvas |
| Precision · Trace a path | 2/4/6 waypoints; tolerance 20/14/10 points | Received drag starts and ends at the right points, remains in the corridor, progresses through the path and respects its sampling limit |
| Precision · Modified drag | 2/3/4 control regions; seed varies path and Shift roles | Drag geometry and actual Shift state in each region, with neutral boundaries |
| Precision · Timed key sequence | 4/6/8 keys; gap tolerance 130/95/65 ms; seeded keys and gaps | Received key-down order and native gap errors; extra key-downs fail the attempt |
| Batch · Select records | 16/48/120 records; different initial and desired sets | Full committed selection set and unchanged non-targets |
| Batch · Apply structured edits | 8/24/60 records with independently generated patch values | Full committed record map equals the patch applied to the original |
| Batch · Order cards | 6/12/20 cards; seeded starting permutation | Exact committed card order |
| Real time · Pointer tracking | 0.25/0.40/0.60 Hz base speed, radius 44/32/22 points, and 0/4/8 seeded speed changes over 15 s; hard can reverse direction. The app exposes only the current position in the readout. | Time within target radius using window-local delivered pointer positions |
| Real time · Keyboard steering | Amplitude 58/88/118, half-width 48/34/24 over 15 s | Time the controlled marker stays within the lane, using received held-key state |
| Real time · Moving interception | 5/8/12 passages, radius 42/32/25 over 15 s | Moving passages hit on the first click of each passage |
| Asynchronous · Dispatch alerts | 3/6/9 events, 4/3/2 s deadlines over 25 s | Correct timely acknowledgement and 3/5/7 correct primary records |
| Asynchronous · Alerts across windows | 2/3/4 windows, 4/7/10 events, 4/3/2 s deadlines over 25 s | Acknowledgements received in the correct window and 3/5/7 primary records |
| Asynchronous · Changing instructions | 4/7/10 requests, alternating revisions, 4/3/2 s for new alerts and 3.5/1.4/0.7 s for revised alerts | Correct timely final-revision acknowledgement and 3/5/7 correct primary records |
| Workflow · Approval and handoff | 2/3/4 dependent stages in separate windows | Every application commit is correct and the chain reaches its final destination |
| Workflow · Reconcile delivery | 4/9/16 entries across two sources and a destination | Committed reconciliation uses amended values and excludes distractors |
| Workflow · Route requests | 3/7/12 requests and 2/3/4 destination processes with explicit rules | Every destination has its exact request set |

## Implementation and acceptance

The catalog owns the question parameters. Each generator emits participant
material and separate verifier truth. A Swift fixture owns the clock and
journal. Native AppKit owns pointer and keyboard input for precision and
real-time challenges, including local coordinates, held keys and timestamps.
WebKit renders text, cells, forms and windows. Scheduled stimuli are delivered
from the fixture independently of Agent calls. The verifier checks actual
application evidence, not native-dispatch receipts.

The runner prepares and retires fixture processes, associates a separately
opened Codex chat by a run marker when present, records results, and reports
a frozen plan. A result can be independently regraded from retained evidence.
Offline checks cover every generator and adjudicator, timing and quality
boundary cases, and aggregation. Native acceptance checks fixture operation
and public MCP interaction on a lit desktop. Calibration and scored model
runs are separate from these checks.
