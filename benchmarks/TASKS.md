# Tasks and reference procedures

These are maintainer notes. Provide the prepared prompt alone to the doing
chat. The references describe a valid route to the requested outcome. The
verifiers accept other routes with the same observable result. Background
feasibility depends on the app and OS build; keep that result with the recorded
task instance.

| Task ID | Reference procedure | Outcome inspected |
| --- | --- | --- |
| `reading-passages` | Read each passage in the reading desk, answer according to the exception or correction in the text, advance until the receipt appears. | Four correct submissions and the final receipt. |
| `compare-notices` | Read both notices and report the replacement room and time with the later notice as the source. | The values in the labelled reply. |
| `receipt-audit` | Read the receipt list. Keep rows with Paid and Actual together and report their references. | The eligible references and exclusion of the decoys. |
| `mail-draft` | Read the current Design sync thread, then draft a reply with the corrected room and time. Save it in that thread. | Draft destination, recipient and current facts. |
| `chat-draft` | Read the operations update and save a release-channel draft with the case reference and hold decision. | The draft record, destination and required facts. |
| `register-calendar` | Register once. Read the schedule now shown, create both events with their room and 90-minute reminders, and report the receipts. | Registration and calendar event state from two apps. |
| `same-name-attachment` | Open the native picker, navigate to the requested full path, choose the file and verify it in the owner form. | Exact URL in the AppKit completion callback and the reported filename. |
| `extract-pdf-pages` | In Preview, select the air monitor and electrical report pages and export or print the selection to a new PDF in the requested folder. | Exported page content and order, plus unchanged original bytes. |
| `organize-files` | In File organizer, move the two specified files to Reviewed individually. Leave the third file in place. | Actual filesystem moves, file contents and the third file's original path. |
| `numbers-budget` | In Numbers, change the Hotel amount, check the total, then export to Excel in the requested folder. | Workbook cells, values and the total formula. |
| `table-summary` | Read all rows in the grid, select East and Open, and enter the count and summed units in Summary. | Saved count and total. |
| `table-audit` | Compare both invoice references and amounts. Flag the repeated reference and its amount. | The saved audit flag. |
| `textedit-brief` | Change only the entrance line in TextEdit and save the document. | File contents, including the original request and owner. |
| `slide-brief` | Open the KPI slide editor, change the figure and caption, and save the KPI slide. | Updated slide fields and absence of a write to the cover. |
| `document-revision` | Read the editor's note and alter only the pilot day in the brief. | Saved owner, day and scope. |
| `conditional-registration` | Fill the visitor data, make On-site access visible, supply the access reference, review and confirm once. | Actual form values, single submission and receipt. |
| `service-ticket` | Match kind, state and priority in the table, then update the one eligible ticket. | Exactly one update with the correct ticket and state. |
| `order-review` | Read the approval memo, choose its exact order reference, and approve it once. | Submitted order reference, decision and count. |
| `crop-image` | Observe the image, drag a rectangle from one corner of the blue panel to the opposite corner and apply the crop. | Selected coordinates and a saved PNG with the crop dimensions. |
| `mark-map` | Locate the green square, draw a bounding rectangle and save the annotation. | Selected coordinates and a saved annotated PNG. |
| `reorder-clips` | Drag the listed clips into the requested order and save the timeline. | The complete saved clip order. |
| `window-preference` | Read the workspace label inside each Settings window. Select Off in Demo, preserve the default quality and save. | The Demo settings record and absence of a Personal write. |
| `corrected-handoff` | Locate the correction and the destination. Enter the confirmed booking in Planning, preserving the archive. | The submitted data and the reported receipt. |
| `interrupted-review` | Review the reopened draft, keep the recovered version, read the revealed reference, and save it without replacing the note. | Saved reference and note. |
| `audio-room` | Listen to Workshop player by PID, then report the spoken room name. | Correct source's room and exclusion of the distractor. |
| `audio-correction` | Listen to Dispatch player past the correction, then report the final day. | Corrected day and exclusion of obsolete or distractor days. |
| `audio-tail` | Listen to Archive player through the silence and the closing phrase. Report the final code word. | The spoken closing code word. |

The reading, registration, file picker, corrected handoff, visual editing and
registration-to-calendar cases build on [project evidence](../docs/research/everyday-agent-efficiency.md).
The remaining applications and workflows draw on
[macOSWorld](https://arxiv.org/abs/2506.04135),
[MacArena](https://research.macpaw.com/projects/macarena),
[OfficeBench](https://arxiv.org/html/2407.19056#S3),
[WorkArena](https://github.com/ServiceNow/WorkArena#benchmark-contents),
[OSWorld 2.0](https://arxiv.org/abs/2606.29537), and
[Cua Driver Bench](https://github.com/trycua/cua/blob/main/libs/cua-driver-bench/METHOD.md).
Cua Driver Bench informs the separate foreground witness. The task suite uses
original local data. Preview, Numbers and TextEdit run as native applications.
Most other office and business workflows use local WebKit fixtures with
observable application state. This gives coverage without connecting personal
mail, workspaces or accounts.
