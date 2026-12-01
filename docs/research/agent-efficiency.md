# What made Selvedge cheaper for an agent to use

On the held-out 4,800-item inventory, two fresh Codex sessions both reported the correct 230,821 units. The old plugin took 411.9 seconds and the shipping plugin took 30.2 seconds. Input including cache hits fell 31.8×, uncached input 5.64× and output 29.7×.

The preceding inventory of 3,072 items originally took 21 tool calls. The client could see the first 496 items in the Accessibility tree. It scrolled the window, read the remaining quantities from screenshots, added them up, and reported the correct total. With native child pagination the agent made two calls, checked all 3,072 rows, and returned the same result. The change saved 231.6 seconds and 1.44 million input tokens including cache hits in that pair. A 16-item review offers much less room. Agents already knew how to submit the entire review in one script after inspecting the form.

## Historical evidence

The local inventory on December 2, 2026 covered 16,354 active and archived Codex rollout files, including compressed JSONL. The ongoing research chat was excluded. Mentions in prompts, instructions, summaries and shell searches were excluded from usage counts. The analysis paired recorded tool calls with their outputs and read representative sessions through the final user-visible outcome. The following counts describe overlapping mechanisms and different units.

| Surface | What the archive yielded |
| --- | --- |
| Selvedge | 327 identifiable host execution records in 14 chats, including development work. JavaScript syntax identified 243 direct call sites and 84 invocations through a previously stored helper. Arbitrary dynamic helper composition can hide further calls. These are source records. A loop at one site can perform many native actions. |
| Current Codex CUA | 7,420 namespace records across 146 chat IDs, 6,123 distinct call IDs after shared history was deduplicated. Of those calls, 2,154 contained `getAXState`, 1,331 contained `getByRole`, 747 contained `domSnapshot`, and 589 contained `disableDiffing`. Operations can coexist in one call. Recorded text output had a median of 618 characters and a 99th percentile of 55,280, excluding image bytes. |
| Earlier Codex desktop automation | An additional search for Sky and its Node REPL bootstrap found 381 distinct candidate records in 16 rollout files. Examined Emacs/terminal tasks confirmed real use of this earlier interface. Its bootstrap conventions differ from current CUA. |

**The long reading session** (November 25, chat prefix `01a212fe`). The initial window reads filled the output budget. A request for a 1,450-node tree hit the 500-node limit. The agent then restricted itself to the web area's contents, wrote a walker, reused it, and processed 52 pages. A count of 119 direct Selvedge sites in this one chat includes repeated exploration and readings. Both CUA implementations appeared. Much of the elapsed time came from the task's reading-time requirements and a handoff to the user. The whole chat's roughly 91.5 million reported tokens, including cache hits, cover all these activities. The implementation addresses repeated rediscovery, reading only the relevant branch, and lists whose native children extend beyond the first traversal.

**Forms and settings** (chat prefixes `01a1e42e`, `01a1ea2f`, `01a1ca92`). The traces included a wrong-target concern around a file chooser, windows that could not be driven, fresh reads after clicks, and calls to suppress or override output diffing. A successful input receipt alone left the application's new state ambiguous. This motivated window-scoped reads, preservation of failure diagnostics, and an action loop that checks a caller-selected change before another dispatch. The caller can stop and return the current observation when the evidence is insufficient.

**Drawing** (chat prefixes `01a1da1a`, `01a1da1f`, `01a1da42`). In paired plaster-sphere tasks both agents produced a finished drawing. Selvedge had 11 identifiable source sites and the Codex CUA chat had 27 CUA records. Earlier Selvedge already accepted executable motion and a model could save a drawing helper in its host. The original measurements were 16.9 versus 229.7 seconds summed inside CUA calls, and 274.5 versus 428.8 seconds through completion. The new work preserves full visual inspection while allowing one local detail or a series of exact vertices to be supplied directly. The historical drawings remain available for a visual comparison. [Original artifacts and measurements](../../README.md#plaster-sphere-sketch-comparison)

The 14 identified Selvedge chats break down as follows. The short IDs locate the local evidence while keeping account data, page text and screenshots out of this report.

| Work in the chat | Chat prefixes and identifiable executions |
| --- | --- |
| Reading and a retrospective on the tool | `01a212fe` (119), `01a21301` (1) |
| Applications and event registration, with other tools also involved | `01a1e42e` (73), `01a1ea2f` (38) |
| Sphere, watercolor and portrait | `01a1da1a` (11), `01a1da42` (19), `01a1da52` (17). The portrait was paused during sketching. Watercolor feedback concerned composition and values as well as control of the brush. |
| CUA engineering, competitive comparison, packaging, benchmark selection | `01a1d548` (5), `01a1d93b` (12), `01a1df0f` (11), `01a1def4` (5) |
| Receiver setup, opening a Codex chat and investigating a briefly appearing Dock icon | `01a20c1f` (9), `01a1f894` (5), `01a23034` (2) |

Across the deduplicated Codex CUA corpus, a direct-looking call to `getAXState(...)` appeared in 77 chats, DOM/locator calls in 46, and screenshot/image emission in 52. These counts overlap. Nested helpers and method aliases limit syntax-based classification. In the UI review chat `01a1ca92`, 383 of its 818 distinct CUA calls contained a JavaScript slice and 384 contained a join. The final review addressed what a person actually saw when opening a slow conversation. In `01a0eb50` 360 of 630 calls contained an AX read, while the browser-based responsive-layout check in `01a1c96f` used role locators in 45 of 135 calls. In a monitoring chat (`01a0a5ec`), 70 of 104 calls listed browsers. Scoping the first observation, using a known window directly, and keeping presentation work out of subsequent turns address three different costs. Browser DOM semantics remain richer for web pages than macOS AX in some applications.

## What transferred from other agents

Browser accessibility trees can give a short-lived reference to the exact control that was read. Microsoft's Playwright MCP and CLI use browser snapshots, and Vercel's agent-browser explicitly refreshes references after a page changes. Selvedge can use the same approach for native AX controls. It also needs to preserve the distinction between evidence retained from a previous observation and an element that can still receive an action. The new API keeps an immutable snapshot for reading and obtains a fresh observation for acting. [Playwright MCP](https://github.com/microsoft/playwright-mcp) · [Playwright CLI](https://github.com/microsoft/playwright-cli) · [agent-browser](https://github.com/vercel-labs/agent-browser)

Anthropic's code-execution architecture keeps intermediate data in the execution environment and loads reference material on demand. Agent S reuses experience at the task and action levels. Local Selvedge histories independently showed agents saving successful routines. Selvedge now retains explicitly named successful JavaScript on a connection, accepts fresh JSON arguments and exposes reference chapters through `help()`. Visual systems still need high-resolution evidence for tasks such as drawing. Window-local cropping preserves the original detail and returns its position in the desktop coordinate system. [Code execution with MCP](https://www.anthropic.com/research/code-execution-with-mcp) · [Agent S paper](https://arxiv.org/abs/2410.08164) · [Claude computer use](https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool) · [UI-TARS](https://github.com/bytedance/UI-TARS)

In OSWorld 2.0's purchasing trajectory (035), the agent encountered an approval requirement and later declared five orders complete. In the CAD trajectory (103), it inspected the drawing early and accepted the exported file by its existence and size at step 251. The evaluator found the model's geometry was wrong. These are examples where a shorter trajectory could still deliver the wrong outcome. AndroidWorld uses app-state rewards and task variations. We used separate application-side answers, changed the seeds between trials, and compared the agent's final output with what actually happened in the window. [OSWorld 2.0 trajectories](https://osworld-v2.xlang.ai/) · [AndroidWorld](https://google-research.github.io/android_world/)

## Independent agent trials

Each trial started a fresh ephemeral Codex CLI with a fresh background AppKit window, the same user prompt in each pair and one named desktop tool. The prompt supplied the window and PID, so unrelated window discovery could not decide the result. No completion script or solution was supplied. Stock decisions had to be applied to the app. Audit answers were compared row by row with the app's 24 independently recorded edits. Inventory count, sum, first and last quantities and unchanged revision were checked against the app. Each reported trial used only the specified tool for desktop work.

The baseline is the locally installed pre-change bundle at the start of this work. The source checkout for the prior public API was `73c483c`. Both arms used the same client routing and a 600-second trial deadline. The CLI did not identify its resolved model in the event stream. Provider cache state and service latency varied, as did model-written scripts. Wall time runs from starting the agent to the final event. Incoming tokens below include cache hits unless labeled uncached. The counters include the whole Codex session and the reported output includes reasoning.

| Case, seed | Version | Calls | Seconds | Input | Uncached input | Output |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 16 decisions, 11 | Old | 3 | 55.1 | 134,147 | 31,107 | 862 |
| | Shipping | 3 | 43.3 | 112,525 | 20,493 | 735 |
| 16 decisions, 37 | Old | 3 | 45.6 | 122,822 | 24,902 | 944 |
| | Shipping | 2 | 32.6 | 89,964 | 11,372 | 472 |
| 8 revisions × 120 items, 17 | Old | 2 | 50.3 | 136,562 | 18,162 | 1,191 |
| | Shipping | 3 | 48.5 | 113,594 | 21,562 | 1,120 |
| 8 revisions × 120 items, 43 | Old | 2 | 46.4 | 109,527 | 17,367 | 1,120 |
| | Shipping | 3 | 51.7 | 123,876 | 13,668 | 1,087 |
| 1,360 irregular quantities, 83 | Old | 12 | 177.4 | 458,739 | 72,179 | 3,060 |
| | First paged build | 4 | 43.3 | 136,286 | 21,342 | 773 |
| 3,072 irregular quantities, 91 | Old | 21 | 261.2 | 1,526,590 | 38,974 | 5,401 |
| | Paged build with consistent row names | 2 | 29.6 | 88,819 | 19,699 | 379 |
| 4,800 irregular quantities, 107 | Old | 32 | 411.9 | 2,825,274 | 58,554 | 11,859 |
| | Shipping | 2 | 30.2 | 88,724 | 10,388 | 399 |

The first stock prototype increased uncached input from 31,107 to 35,635 and needed four calls. The first large-list pilot also exposed a measurement error. Its predictable quantities allowed the old agent to extrapolate from the first 496 items, spot-check two viewports and return the correct sum. The irregular trials instead use a seeded pseudorandom quantity per SKU. On the 1,360-item pair the old agent scrolled and transcribed the remainder. The new agent initially tried to read a child label from the wrong field and reused an expired target. Giving paged rows the same name convention as the outline removed that mismatch. On 3,072 items the old trace recorded 198 screen observations. The new trace used no screenshots. Both answered 148,911, first SKU 31000 with 21 units, last SKU 34071 with 81.

On a new seed and 4,800 items, the old agent again chose screen reading after exhausting the tree. Both agents verified the boundary entries (31000 with 11, 35799 with 69), the count and the total, and left the revision unchanged. The old agent spent 32 calls on the complete job. The shipping agent needed two. The old agent used its existing ability to batch scrolls and screenshots in one call.

On the four short tasks, the shipping version saved 26.7% of uncached input in aggregate (91,538 to 67,095) and 10.8% of wall time (197.4 to 176.1 seconds). Calls went from ten to eleven. In the two stock trials all 32 decisions and both receipts matched. In the two audit trials both agents reported all 48 changes accurately, and combined wall time rose from 96.7 to 100.2 seconds. Baseline agents already wrote their own eight-revision comparison loops. The agent still has to discover the data format, choose a change predicate and deliver 24 rows. These trials put a concrete limit on the gain for already compact tasks.

A pre-pagination combined build saved 30% of uncached input in the same four short cases. The little form still needed a second observation to see labels omitted by role sampling. The shipping outline includes every observed row in windows of up to 24 nodes. In the held-out 16-item form, this eliminated a round trip, and the agent completed the task in two calls. A large list keeps a per-role sample and exposes the native child count. The per-trial figures, application-side checks and executable hashes are preserved in the [machine-readable results](agent-efficiency-results.json).

## What each optimization buys

| Observed cost | Mechanism and measured unit |
| --- | --- |
| Reading the entire API to discover what to call | The public MCP tool description fell from 2,817 to 256 tokens measured with `o200k_base` on actual `tools/list` replies, an 11.0× reduction. Full reference chapters remain callable on demand. |
| Returning nested AX JSON to make a local decision | Seven parseable historical trees from six chats had raw sizes of 539–4,205 tokens. On the shipping projection their outlines were 329–911 tokens. Button-only queries returned 20–467 tokens for 0–13 observed buttons. This replay normalized window routing, used a representative handle length, and measured serialized JSON. The interactive query answers a narrower question than the raw tree. |
| Rereading an unchanged list across model turns | For 32 independently specified lookups on 120 items, a native read per question took 0.540 s. Retaining the first observation and answering the next 32 requests from it took 0.127 s. Both returned 32 correct answers. A client that deliberately fetched and cached all 120 labels once took 0.022 s. This control matters because previous agents already used host-side caching. |
| Sending a whole Retina window for one label | The full window was 1,220 × 964 pixels. A 56 × 24 point region produced 112 × 48 pixels, 218.8× less area. All 5,376 RGBA pixels matched the corresponding full-resolution region, including 180 distinct colors. This measures preserved visual detail and attachment area. Vision-token accounting depends on the client. |
| Resending routines or guessing whether a dispatch worked | Successful script source can be kept on one connection. Each call still starts a fresh JS context. Verified actions require a current window, an observed enabled control, an advertised action and an observed postcondition. Timeout returns the last observation without a second dispatch. Existing host-side routines remain effective. |

Native AX pagination covers immediate children actually exposed by the app. It renews the parent reference throughout an iteration and detects a changing count or a short page. The quantitative native check reads 1,360 distinct SKUs in pages of 80, past the ordinary eight-read reference lifetime. Same-count reordering and virtualized lists that publish only visible children require application-specific evidence. A snapshot of a capped traversal advertises truncation. A diff describes changes in its observed rows. Visual inspection still matters for drawings, controls with no AX identity and any success criterion defined by appearance.

## Delivery checks

The shipping bundle was built using the repository's macOS packaging script, signature-verified and installed at the path in the local Codex plugin manifest. A fresh MCP connection there advertised the short guide, the paged iterator and snapshot comparison. A connection established before the update continued to expose the old API. An additional stock review through the published reproduction script and installed executable, seed 61, made two calls, chose all 16 decisions correctly and returned receipt `SR-61-16-5`.

Formatting, workspace Clippy with warnings denied, workspace tests, debug and release builds, Rocq proof-assumption checks, stdio protocol tests and the Locked Use mock authorization suite passed. The real desktop test exercised two clients capturing the same window, full and cropped observations, a continuous stroke, undo, text, AX actions and scroll, and checked the foreground app and hardware cursor. One run overlapping other desktop activity detected a change during the paste check. That run did not preserve which desktop-state field changed. Both subsequent isolated runs passed the same checks, first on the release bundle and then at the installed path. Audio transcription and a real protected session were outside the exercised paths.

## Reproducing the comparisons

On an authorized macOS desktop, build the two signed app bundles in different locations. The fixtures create their own background windows. `measure.py` uses ImageMagick to compare the exact exported pixels. A stock trial, an audit trial and a long-list trial illustrate the independent-agent protocol.

```sh
python3 tests/efficiency/measure.py "$OLD_MCP" "$NEW_MCP"
python3 tests/efficiency/agent_trial.py "$OLD_MCP" stock /tmp/stock-old --seed 37
python3 tests/efficiency/agent_trial.py "$NEW_MCP" stock /tmp/stock-new --seed 37
python3 tests/efficiency/agent_trial.py "$NEW_MCP" audit /tmp/audit-new --seed 43
python3 tests/efficiency/agent_trial.py "$NEW_MCP" large /tmp/list-new --seed 107 --items 4800
```

Use a new output directory per arm. The runner keeps Codex events, stderr and independent application state. Its summary includes the agent's final answer for inspection when the wording or output format differs. A matching cost comparison requires the same seed, size, task, model routing and completion condition. The [script reference](../../crates/script-server/src/run-api.md) describes the callable API.
