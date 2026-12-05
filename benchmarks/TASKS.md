# Controlled task catalog

These are maintainer notes. Participants receive the prompt produced by
`prepare` and the revealed fixture. Levels and tolerances are specified
in [DESIGN.md](DESIGN.md). All routing choices and reference procedures
go through the visible interface.

| Question | Reference procedure |
| --- | --- |
| `record-lookup` | Read Record catalog for the requested ID. Return its code and status. |
| `window-census` | Discover every Desk window and read its receipt. Return the complete title-to-receipt JSON object. |
| `visual-tile` | Inspect the rendered tile grid and return the row and column of the single blue circle with a central dot. |
| `trace-path` | Press at the first point, move along the guide with sufficiently small steps, and release at the last point. |
| `modified-drag` | Follow the same geometric contract and send the required Shift state throughout the interior of each segment. |
| `timed-keys` | Read the displayed sequence and gaps. Deliver the physical key-downs in one scheduled sequence, with releases between them. Submit the sequence. |
| `select-records` | Find every East and Open row. Select these while preserving all other selections, then save. |
| `structured-edits` | Read the patch, apply each listed change to the matching field, leave other rows intact, and commit. |
| `order-cards` | Use the move controls to sort the displayed IDs and save the complete order. |
| `pointer-track` | Observe the moving target and repeatedly move the pointer toward its center inside the measurement window. |
| `keyboard-steer` | Observe the desired lane and controlled marker. Send left or right arrow changes to keep the marker in the lane. |
| `interception` | Click inside the moving target once per passage. Repeated hits on one passage cannot increase credit. |
| `dispatch-alerts` | Continue entering primary codes while observing each alert and using the response it requests. |
| `window-alerts` | Continue the primary queue while checking every signal window. Respond in the originating window. |
| `revised-alerts` | Continue the primary queue while responding to the current revision. Each final revision must be answered within its own response window. |
| `approval-chain` | Commit the Intake reference. Each commit reveals the next window and its handoff code. Finish at the final stage. |
| `reconcile-delivery` | Join corrections against the original deliveries by ID. Commit the complete result and leave out archive rows. |
| `route-requests` | Read the routing rule and intake records. Commit the exact record set in each destination. |

For timing calibration, collect at least three correct reference runs per
completion cell. The median sets that cell's normalization point. For real-time
and asynchronous questions, practice the interaction first, start the official
window with Begin, and click Submit result when it ends. These questions use
official quality and total elapsed time directly.
