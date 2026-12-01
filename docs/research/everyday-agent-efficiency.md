# Where everyday computer-use tasks spend their time

In paired trials on real macOS windows, visiting four pages of gated reading went from 91 to 54 seconds, registering a visitor went from 280 to 54 seconds, and transferring a corrected booking between windows went from 188 to 57 seconds. All six runs delivered the right result. The form used 17 times fewer output tokens. The handoff needed two calls in place of 24. Total elapsed time improved by 1.69–5.16 times across those three pairs.

## What happened in the original chats

The starting inventory covered 16,354 local rollout files. This follow-up returned to the underlying calls, outputs, turn durations and usage records for the three relevant workflows. The first and third chats used both Selvedge and Codex's own computer-use tool. The form chat used both as well. File contents, form details, screenshots and conversation text stay out of the checked-in data. [Original inventory and trajectory study](agent-efficiency.md)

| Actual task and turn range | Active time | Inside recorded tool calls | Model responses | Input incl. cache | Uncached input | Output |
|---|---:|---:|---:|---:|---:|---:|
| Reading, 01a212fe, turns 1–3 | 5,648.4 s | 2,809.2 s (49.7%) | 438 | 91,365,447 | 396,487 | 91,422 |
| Application and file chooser, 01a1e42e, turns 1–4 | 1,727.9 s | 95.3 s (5.5%) | 100 | 9,084,524 | 209,132 | 58,804 |
| Registration to calendar, 01a1ea2f, turns 29–30 | 515.7 s | 170.4 s (33.0%) | 35 | 13,827,287 | 30,295 | 6,693 |

In the reading chat the agent learned to find the web area, wrote and reused a tree walker, and handled 52 pages. Time spent waiting was partly specified by the person doing the task, including longer minimums for certain passages. The union of explicit waits was 1,585.1 seconds. The 98 model responses grouped with waits or yields processed 24.15 million input tokens including cache hits, with 47,675 uncached. The model repeatedly received the growing chat even when there was little new text to judge. The initial tree limit and the need to put comprehension, actions and waiting in the right order were separate costs.

Matching each wait to its running host script explains those 98 responses. Nine called sleep directly. The other 89 waited for 70 distinct scripts that had yielded to the model. Of those scripts, 58 had requested an initial yield after five seconds, nine after six seconds and one after four seconds. Fourteen scripts needed at least two wait calls, accounting for 19 repeat waits beyond their first. The original minimums were one minute per article and five minutes for cloze submission. A caller that expects a long pause can wait for the running script for longer before returning to the model. That changes how often the model reads its context while preserving the person's requested reading time. The timings below are for tasks with no prescribed minimum.

In the application chat, 51 responses associated with Selvedge edits or mixed edit/read calls used 40,913 output tokens. Tool occupancy left 1,632.6 seconds elsewhere in the interaction. The agent repeatedly grounded controls, dispatched input and checked what had actually changed. Its file-selection sequence reached a path preview inside Go to Folder and treated that as progress toward attaching the file. Selecting the actual file and observing it in the owner are distinct outcomes. The historical application was interrupted. No submission was repeated against the original account.

In the calendar handoff, the source registration and two calendar entries with 90-minute reminders had to agree. Twenty-two model responses were grouped with Codex CUA calls, including 11 involving action or a mixture of action and observation. Six were grouped with Selvedge observations and helpers. The repeated work included rediscovering windows and reading trees before checking records in the destination. The two main facts an agent needs for this kind of work are the current source data and which destination actually stored it.

Each tool interval pairs a call and its reply by ID. Concurrent intervals contribute their union to elapsed time. Each distinct model response ID contributes usage once. A response is grouped with the tool calls emitted since the preceding usage record. Input includes the full context seen by that response. Output includes reported model output. Time outside recorded tools includes model service, host scheduling and other gaps. The application logs do not decompose that remainder. The JSON includes response counts and raw token totals by tool family, plus overlapping call durations explicitly labeled as such. [Reproduce the attribution](../../tests/efficiency/history_costs.py) · [Measurements](everyday-agent-results.json)

## What changed for the agent

A script can now read document prose, question groups and live control labels for several windows in one call. The agent can read a correction and its original notice together, decide which applies, then act only in the named destination. An accessible sheet takes precedence over the obscured document. A short reread gives background web content a chance to initialize. If a ready window still exposes only its frame, Apple Vision can return text from an isolated capture. The handoff's archive window used this fallback. Its two source documents and its destination exposed accessible content. A read does not raise a window. [Script API](../../crates/script-server/src/run-api.md) · [Apple Vision text recognition](https://developer.apple.com/documentation/vision/recognizing-text-in-images)

Named steps let the model say which values and choices it intends. The server resolves each name again within the chosen window, or within a named question when option labels repeat. It observes each value and each requested effect before continuing. A list of expected review strings can gate an authorized confirmation. This preserves the model decision where it matters, such as deciding whether a later notice supersedes the original or deciding which answer a passage supports.

In the native WebKit probe, macOS reported success for writes addressed to different fields while WebKit changed the currently focused editor. Setting and checking the target editor's local accessibility focus before dispatch fixed the four-field reproduction. In an AppKit open panel the opposite happened. Two calls returned an AX error even though the first entered a directory and the second selected the intended file. The fixture recorded the actual path. The helper now uses native file URLs, checks the live URL again immediately before AXOpen, and observes the panel after dispatch. A nested sheet or a missing visible child produces a reason. A chooser closing and the owner displaying the attachment are separate checks.

OSWorld-Human's recorded computer-use trajectories also place much of the latency in planning and reflection. Playwright documents the need to refresh references after a changed page. WorkArena provides an external comparison for end-to-end forms with state-based grading. Those designs informed where to move deterministic work and how to check the destination. Their performance numbers have separate workloads and denominators. [OSWorld-Human](https://arxiv.org/abs/2506.16042) · [Playwright snapshots](https://github.com/microsoft/playwright.dev/blob/main/mcp/snapshots.mdx) · [WorkArena](https://github.com/ServiceNow/WorkArena)

## Complete native trials

Each arm started a new Codex CLI and a new AppKit process. The five-minute limit, task brief, seed and starting application were the same within a pair. The model saw only the desk MCP tool and a PID. The evaluator read the app's own event stream. The baseline was the already-optimized long-list release at 83e2f9c. The candidate column below records the native build actually run during development. Reading used the first document interface, the form added the focus fix, and handoff also included background rereading and OCR. The JSON retains the intermediate handoff trial as well.

| Native task, seed 23 | Seconds, old → new | Calls | Input incl. cache | Uncached input | Output tokens |
|---|---:|---:|---:|---:|---:|
| Read four gated passages, choose four supported answers and report receipt | 91.46 → 54.15 | 11 → 5 | 368,616 → 171,727 | 45,544 → 37,839 | 774 → 269 |
| Register visitor, reveal conditional field, review, confirm exactly once | 279.96 → 54.29 | 33 → 4 | 1,084,084 → 133,973 | 55,092 → 19,797 | 5,048 → 295 |
| Resolve latest booking, save correct host, room and time, leave archive untouched | 188.40 → 56.80 | 24 → 2 | 836,031 → 88,988 | 66,879 → 9,884 | 2,988 → 249 |

The old reading agent mixed tree reads with screenshots, sometimes requesting a second screenshot after a press. The new one read the first passage and pressed one answer per subsequent call, obtaining the next passage with each answer. Each new passage required a semantic decision. In the form the old agent tried pointer, keyboard, window restoration, additional help and repeated reads to get the right values into the right fields. The new agent made one document read and three verified edit calls. The handoff became one multi-window read and one verified edit call. The native form and handoff were exploratory measurements on a shared desktop and their first baseline runs overlapped. Treat seconds as observed runs rather than a distribution of production wall times.

On a second native seed the old release completed sequential reading and the form. The old handoff reached the 300-second timeout, and an independent four-window reading packet finished only one of its four passages. At the subsequent routing probe, three binaries could enumerate a test window and none could get an AX window for it. macOS reported that the ordinary console was locked. There was no configured Locked Use helper in the plugin entry point. These failed runs are retained and excluded from paired speed ratios. The independent packet also has one successful native baseline on seed 23.

## The same model-facing interface on an isolated desktop workload

After macOS locked, fresh Codex sessions repeated the tasks in isolated headless Chromium processes. Each trial generated the same HTML as the AppKit/WebKit fixture. Chrome supplied the accessibility tree and applied the inputs to live DOM elements. The old and new Rust MCP servers ran their own stdio transport, QuickJS and published APIs. Both used the same test adapter. The two-app calendar trial used two browser processes, distinct PIDs and separate windows. The registration window disclosed the final times and rooms only after registration. The evaluator required one registration, two correct events, both 90-minute alerts and three receipts.

| Task and seed | Old → shipping seconds | Calls | Uncached input | Output | Application outcome |
|---|---:|---:|---:|---:|---|
| Sequential reading, 36 | 106.40 → 59.37 | 11 → 5 | 31,842 → 12,954 | 796 → 318 | All four decisions and receipt correct in both |
| Visitor registration, 36 | 86.58 → 50.44 | 8 → 4 | 22,675 → 19,625 | 570 → 354 | Correct reviewed fields, one submission in both |
| Booking handoff, 36 | 75.97 → 35.37 | 7 → 2 | 29,611 → 18,507 | 513 → 276 | Correct booking saved in Planning in both |
| Four independent reading windows, 36 | 79.08 → 35.24 | 7 → 2 | 29,303 → 13,124 | 658 → 346 | All four answers and receipts correct in both |
| Five questions on one passage, 36 | 63.31 → 35.45 | 6 → 2 | 25,520 → 10,546 | 526 → 274 | Old 5/5, shipping 4/5 |
| Registration plus two calendar events, 37 | 98.40 → 56.51 | 11 → 5 | 28,274 → 20,105 | 940 → 486 | Registration, both calendar entries and reminders correct in both |
| Ferry, explicit last sailing, 84 | 57.62 → 38.14 | 5 → 2 | 24,301 → 10,528 | 429 → 264 | 5/5 in both |
| Museum opening, new passage and answers, 85 | 63.74 → 35.36 | 6 → 2 | 14,937 → 24,601 | 433 → 257 | 5/5 in both |

For the 4/5 result the returned passage included the sentence about the pier reopening. The model selected No on the second question and the app recorded exactly that choice. The original question specified the end of the day, whereas the passage described reopening after the fog cleared. The agent reported the resulting 4/5 honestly. We kept the failure and the original fixture. We then added a passage explicitly covering the last sailing and another on museum admission, with different answers. Fresh agents scored 5/5 in both pairs. This gives separate evidence about reading the passage and registering the chosen answers. The shipping miss has no successful speedup ratio. Seed 85 also illustrates that uncached input can rise even when the total input, call count and output all fall.

### Selecting among named options

Across the 6,123 distinct Codex CUA calls, 255 used selectOption in ten chats. One settings chat alone contributed 157. In the reading chat, the agent looked up the choices for several blanks and selected them together. The calendar and registration chat also used this method. An input API covering only text fields, buttons and checkboxes would miss this path.

Selvedge can now read the choices offered by the named control, pick one exact option inside it and verify what the control shows afterward. It can open a menu that exposes its choices only on demand. A separate menu elsewhere in the window cannot supply the requested option. The cloze fixture uses real HTML select controls, repeated choices in two different blanks, alternating explanations in the passage and an app-side score for all four answers. WebKit itself models a popup's option children from the owning select's items. [WebKit popup implementation](https://github.com/WebKit/WebKit/blob/main/Source/WebCore/accessibility/AccessibilityMenuListPopup.cpp)

The seed-46 comparison after fixing the browser fixture's child pagination was 68.43 → 37.33 seconds and 7 → 2 tool calls. Input went from 229,487 to 97,641 including cache, from 29,423 to 12,393 uncached, and output from 473 to 212. Both submitted once and earned 4/4. Seed 47 also earned 4/4 in both arms, going from 61.96 to 33.20 seconds and from 6 calls to 2. An earlier baseline run encountered a missing child-page response in the test adapter. Its record is retained separately in the JSON.

Seven additional fresh Codex sessions repeated the complete browser tasks against the final document and dropdown implementation at fcc0f13. Every application recorded the required result. The sequential reader took 63.61 seconds and five calls. The form took 45.87 seconds and four. The handoff, four-window packet, museum questionnaire and cloze each took two calls and 33.44–37.37 seconds. Registering once and creating both calendar events with their reminders took 56.40 seconds and five calls. Across the full set of 52 trials, 39 of 40 Chromium runs and 10 of 12 ordinary macOS runs completed correctly. A separate fresh Codex session loaded all five new public functions from the installed, signed plugin.

### Time between decisions

For a timed five-question pair on seed 47, the baseline took 79.92 seconds. It spent 19.98 seconds inside completed MCP calls and 59.94 seconds elsewhere. The candidate took 37.98 seconds, with 7.24 seconds inside calls and 30.74 seconds elsewhere. In the candidate, 12.15 seconds elapsed before the first call and 14.52 seconds between the last return and process exit. All its browser adapter work combined took 0.016 seconds. In the form pair, adapter work took 0.028 seconds on the baseline and 0.040 seconds on the candidate, while total task time fell from 72.63 to 48.69 seconds. Adapter measurements here cover isolated browser operations. Native WebKit focus and macOS screen capture have different costs.

The 4/5 run also finished quickly. We count a faster wrong submission as a failed task. For the paired native successes there were 8,810 output tokens across the three baseline assignments and 813 across the three candidates, a 10.84× reduction. Their summed task durations fell from 559.82 to 165.24 seconds, or 3.39×. These paired observations do not establish 10× elapsed-time performance for everyday tasks. Sequential comprehension still paid for four separate decisions. Reading independent windows, resolving reusable fields and observing postconditions inside the script removed most of the avoidable calls in the other two cases.

### Codex CUA calls across the inventory

The 6,123 distinct CUA call IDs from the earlier inventory also have paired invocation and reply timestamps. Looking at called method names across these scripts, 956 explicitly observed the screen or accessibility state without a recognized action. Their median tool interval was 0.449 seconds. The 1,931 that combined a recognized action with an explicit observation had a median of 1.198 seconds and associated output of 561,556 tokens. The 678 with explicit field-edit methods had a median of 2.733 seconds and 360,225 associated output tokens. The 766 scoped to a window, app or tab or inspected the inventory without falling into the preceding classes had a median of 3.496 seconds. The remaining classes and full count are in the JSON. These are syntax-based groups. Output is attributed to unique model responses that emitted a single indexed call. An action in a saved helper can fall into the indirect class. The 146 chat IDs include shared histories, which are deduplicated by call and response IDs. [Inventory classifier](../../tests/efficiency/cua_inventory_costs.py)

## Reproduce

Build the plugin and run the regular protocol, Locked Use and native desktop checks from the repository guide. The complete-task runner accepts the binary, task name, an unused output directory, and a seed. It launches an empty agent workspace, records all calls and final usage, and checks the UI's independent record. Use a desktop with Accessibility and Screen Recording for native trials. A native attachment trial creates two different files with the same basename under temporary sibling directories, starts in the wrong directory and scores the exact POSIX path received by the owner. It never uploads anything.

```sh
python3 tests/efficiency/everyday_trial.py /path/to/packaged-executable form /tmp/visitor-trial --seed 36
python3 tests/efficiency/everyday_trial.py /path/to/packaged-executable attachment /tmp/attachment-trial --seed 36
cargo build --locked -p selvedge-script-server --example browser_fixture
python3 tests/efficiency/everyday_trial.py target/debug/examples/browser_fixture calendar /tmp/calendar-trial --seed 37 --headless-shell /path/to/chrome-headless-shell
node tests/efficiency/document-contracts.mjs
```

For the browser baseline, build the same browser_fixture example against git revision 83e2f9c and use that example as the executable. Both arms must use the same task fixture, seed and browser. The fixture adapter supports the operations used in these trials. It exercises actual web content, form validation and app scoring. OS-level focus routing, menu tracking, screenshots of other applications and file panels require the native adapter. The median or best trial from repeated runs is never substituted for a failed outcome. [Native and browser runner](../../tests/efficiency/everyday_trial.py) · [Application fixtures](../../tests/efficiency/Everyday.swift) · [Per-trial counts and durations](everyday-agent-results.json)
