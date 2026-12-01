// Present the current document or sheet, and re-resolve named controls on every edit.
([readUI, readElement], windows, perform, makeWait, choose, readWindowText, makeFilePanel) => {
    const fields = [
        "role",
        "subrole",
        "title",
        "description",
        "value",
        "placeholder",
        "enabled",
        "actions",
    ];
    const fieldRoles = new Set(["AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"]);
    const proseRoles = new Set(["AXStaticText", "AXHeading", "AXLink", "AXCell", "AXRow", "AXImage"]);
    const checks = new Set(["AXCheckBox", "AXSwitch", "AXRadioButton"]);
    const chromeButtons = new Set([
        "AXCloseButton",
        "AXMinimizeButton",
        "AXZoomButton",
        "AXFullScreenButton",
    ]);
    const own = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
    function bounded(n, max, key) {
        if (!Number.isInteger(n) || n < 1 || n > max) throw Error("Invalid " + key);
        return n;
    }
    async function resolve(scope, many) {
        if (Number.isInteger(scope)) scope = { windowId: scope };
        if (
            !scope ||
            typeof scope !== "object" ||
            Object.keys(scope).some((k) => !["windowId", "pid", "bundleId", "title"].includes(k))
        )
            throw Error("Use a windowId or {pid|bundleId,title?}");
        if (own(scope, "windowId")) {
            if (
                Object.keys(scope).length !== 1 ||
                !Number.isInteger(scope.windowId) ||
                scope.windowId <= 0
            )
                throw Error("Invalid windowId scope");
            return [scope.windowId];
        }
        const { pid, bundleId, title } = scope;
        if (
            (pid === undefined) === (bundleId === undefined) ||
            (pid !== undefined && (!Number.isInteger(pid) || pid <= 0)) ||
            (bundleId !== undefined && (typeof bundleId !== "string" || !bundleId)) ||
            (title !== undefined && typeof title !== "string")
        )
            throw Error("Invalid window scope");
        const result = await windows(pid === undefined ? { bundleId } : { pid });
        const matches = result.windows.filter(
            (w) => w.onScreen && (title === undefined ? w.title : w.title === title),
        );
        if ((!many && matches.length !== 1) || matches.length > 16)
            throw Error(
                "Choose one window by title or ID: " +
                    JSON.stringify(matches.map((w) => [w.windowId, w.title])),
            );
        return matches.map((w) => w.windowId);
    }

    function view(source, windowId) {
        const title = source.window?.title;
        const page = { windowId, title, text: "", controls: [] };
        if (source.windowInput?.status !== "ready" || !source.window) {
            page.unavailable = source.windowInput?.status ?? "unavailable";
            if (source.windowDiagnostics?.reason) page.reason = source.windowDiagnostics.reason;
            return { page, controls: [], text: "", complete: false };
        }
        const sheets = [],
            documents = [];
        function regions(n) {
            if (n.role === "AXSheet" || n.subrole === "AXDialog" || n.role === "AXDialog")
                sheets.push(n);
            else if (n.role === "AXWebArea") documents.push(n);
            for (const child of n.children ?? []) regions(child);
        }
        regions(source.window);
        // Sheets take precedence over the document they cover. Multiple web
        // areas include embedded frames, so only narrow a single-region window.
        const root =
            sheets.length === 1
                ? sheets[0]
                : documents.length === 1 && !sheets.length
                  ? documents[0]
                  : source.window;
        if (sheets.length > 1) page.ambiguousSheets = true;
        const controls = [],
            lines = [];
        function visit(n, within) {
            if (chromeButtons.has(n.subrole)) return;
            const editable = fieldRoles.has(n.role);
            const action = n.actions ?? [];
            const label =
                n.title ||
                n.description ||
                n.placeholder ||
                (!editable && typeof n.value === "string" ? n.value : "");
            if (
                ["AXRadioGroup", "AXGroup", "AXForm", "AXRow"].includes(n.role) &&
                (n.title || n.description)
            )
                within = n.title || n.description;
            const secure = n.subrole === "AXSecureTextField";
            if (
                editable ||
                checks.has(n.role) ||
                action.includes("AXPress") ||
                action.includes("AXSetValue")
            ) {
                const info = { role: n.role, name: label };
                if (!secure && (editable || checks.has(n.role)) && n.value !== undefined)
                    info.value = n.value;
                if (within) info.within = within;
                if (secure) info.secure = true;
                if (n.enabled === false) info.disabled = true;
                controls.push({ info, n });
            } else if (proseRoles.has(n.role) && label && lines.at(-1) !== label) lines.push(label);
            for (const child of n.children ?? []) visit(child, within);
        }
        visit(root);
        const text = lines.join("\n");
        page.text = text.slice(0, 32000);
        if (text.length > page.text.length) page.textClipped = true;
        page.controls = controls.map((c) => c.info);
        if (source.truncated) page.truncated = true;
        const content = lines.some((line) => line !== title) || controls.some((c) => c.info.name);
        return {
            page,
            controls,
            text,
            complete: !source.truncated && sheets.length < 2,
            content,
            raise: source.window.actions?.includes("AXRaise") ? source.window.target : null,
        };
    }
    async function windowTree(options) {
        const full = await readUI(options);
        if (!full.truncated || full.windowInput?.status !== "ready") return full;
        // A busy document behind a sheet can exhaust the entire traversal budget.
        // See all immediate window children, then spend the budget inside the modal.
        const shallow = await readUI({
            windowId: options.windowId,
            maxDepth: 1,
            maxNodes: 500,
            fields: ["childCount", "title", "identifier", "subrole", "actions"],
        });
        const root = shallow.window;
        if (
            shallow.windowInput?.status !== "ready" ||
            !root ||
            !Array.isArray(root.children) ||
            root.childCount !== root.children.length
        )
            return full;
        const modals = root.children.filter(
            (n) => n.role === "AXSheet" || n.role === "AXDialog" || n.subrole === "AXDialog",
        );
        if (modals.length !== 1) return full;
        const scoped = await readElement({
            target: modals[0].target,
            maxDepth: options.maxDepth,
            maxNodes: options.maxNodes,
            fields: options.fields,
        });
        if (!scoped.root || scoped.root.role !== modals[0].role) return full;
        return { ...shallow, window: { ...root, children: [scoped.root] }, truncated: scoped.truncated };
    }
    async function snapshot(windowId) {
        return view(await windowTree({ windowId, maxDepth: 32, maxNodes: 500, fields }), windowId);
    }
    async function readyView(windowId) {
        const first = await snapshot(windowId);
        if (first.content) return first;
        const checked = await poll({ windowId, timeoutMs: 300, intervalMs: 60 }, (v) => !!v.content);
        return checked.ui;
    }
    async function document(windowId) {
        const observed = await readyView(windowId);
        if (observed.page.unavailable || observed.content) return observed.page;
        const page = observed.page;
        page.controlsUnavailable = true;
        try {
            const visual = await readWindowText({ windowId });
            page.text = visual.text.slice(0, 32000);
            page.source = "screenText";
            if (visual.text.length > page.text.length) page.textClipped = true;
        } catch (error) {
            page.visualError = String(error);
        }
        return page;
    }
    async function page(scope) {
        return document((await resolve(scope, false))[0]);
    }
    async function pages(scope) {
        const scopes = Array.isArray(scope) ? scope : [scope];
        if (!scopes.length || scopes.length > 16) throw Error("Use 1–16 window scopes");
        const ids = new Set();
        for (const selected of scopes) for (const id of await resolve(selected, true)) ids.add(id);
        if (ids.size > 16) throw Error("Select at most 16 windows");
        const out = [];
        for (const id of ids) out.push(await document(id));
        return out;
    }
    function steps(actions) {
        if (!Array.isArray(actions) || !actions.length || actions.length > 128)
            throw Error("Use 1–128 steps");
        const result = [];
        for (const step of actions) {
            if (!step || typeof step !== "object") throw Error("Invalid action step");
            if (own(step, "within") && (typeof step.within !== "string" || !step.within))
                throw Error("within requires an exact group name");
            const keys = Object.keys(step).filter((k) => k !== "within");
            if (
                keys.length === 1 &&
                own(step, "fill") &&
                step.fill &&
                typeof step.fill === "object" &&
                !Array.isArray(step.fill)
            ) {
                const entries = Object.entries(step.fill);
                if (!entries.length) throw Error("fill requires named fields");
                for (const [name, value] of entries) {
                    if (!name || typeof value !== "string")
                        throw Error("fill takes exact labels and strings");
                    result.push({ kind: "fill", name, value, within: step.within });
                }
            } else if (
                keys.length === 1 &&
                typeof (step.check ?? step.uncheck) === "string" &&
                (own(step, "check") || own(step, "uncheck"))
            ) {
                result.push({
                    kind: "toggle",
                    within: step.within,
                    name: step.check ?? step.uncheck,
                    value: own(step, "check"),
                });
            } else if (
                typeof step.press === "string" &&
                keys.every((k) => k === "press" || k === "expect")
            ) {
                const expected =
                    step.expect === undefined
                        ? []
                        : Array.isArray(step.expect)
                          ? step.expect
                          : [step.expect];
                if (
                    (step.expect !== undefined && !expected.length) ||
                    expected.length > 64 ||
                    expected.some((text) => typeof text !== "string" || !text.length)
                )
                    throw Error("expect requires 1–64 nonempty strings");
                result.push({
                    kind: "press",
                    name: step.press,
                    expect: expected.length ? expected : undefined,
                    within: step.within,
                });
            } else
                throw Error(
                    "Use {fill:{label:value}}, {check:label}, {uncheck:label}, or {press:label,expect?:text}",
                );
        }
        if (result.length > 128 || result.some((s) => !s.name))
            throw Error("Use at most 128 named actions");
        return result;
    }
    function matches(v, s) {
        return v.controls.filter(
            ({ info }) =>
                info.name === s.name &&
                (!s.within || info.within === s.within) &&
                (s.kind === "fill"
                    ? fieldRoles.has(info.role)
                    : s.kind === "toggle"
                      ? checks.has(info.role)
                      : true),
        );
    }
    function equals(info, s) {
        if (s.kind === "fill") return info.value === s.value;
        return s.value
            ? info.value === true || info.value === 1 || info.value === "1"
            : info.value === false || info.value === 0 || info.value === "0";
    }
    // Ignore transient disabled states and target epochs while waiting for navigation.
    function signature(v) {
        return JSON.stringify([
            v.text,
            v.controls.map(({ info }) => [info.role, info.name, info.value]),
        ]);
    }
    function contains(v, needle) {
        return v.text.includes(needle) || v.controls.some(({ info }) => info.name.includes(needle));
    }
    const poll = makeWait(async ({ windowId }) => snapshot(windowId));
    async function act(scope, actions, options = {}) {
        const list = steps(actions);
        if (Object.keys(options).some((k) => !["timeoutMs", "intervalMs", "reveal"].includes(k)))
            throw Error("Unknown ui.act option");
        const timeoutMs = bounded(options.timeoutMs ?? 1800, 30000, "timeoutMs");
        const intervalMs = bounded(options.intervalMs ?? 80, 1000, "intervalMs");
        if (intervalMs < 20) throw Error("intervalMs must be at least 20");
        if (options.reveal !== undefined && typeof options.reveal !== "boolean")
            throw Error("reveal must be boolean");
        const [windowId] = await resolve(scope, false);
        let current = await readyView(windowId),
            sent = 0;
        const dispatchErrors = [];
        const diagnostics = () => (dispatchErrors.length ? { dispatchErrors } : {});
        if (current.complete && !current.content && current.raise && options.reveal === true) {
            await perform({ target: current.raise, action: "AXRaise" });
            const revealed = await poll(
                { windowId, timeoutMs, intervalMs },
                (v) => !!v.content || !!v.page.unavailable,
            );
            current = revealed.ui;
        }
        if (!current.content && !current.page.unavailable) current.page.controlsUnavailable = true;
        for (let i = 0; i < list.length; i++) {
            const step = list[i],
                found = matches(current, step),
                control = found[0];
            const action = step.kind === "fill" ? "AXSetValue" : "AXPress";
            const decision = choose(
                current.complete,
                found.length,
                control?.info.disabled !== true,
                control?.info.secure !== true && control?.n.actions?.includes(action) === true,
                step.kind !== "press" && !!control && !control.info.secure && equals(control.info, step),
            );
            const stop = (reason) => ({
                status: "blocked",
                reason,
                step: i,
                sent,
                ...diagnostics(),
                page: current.page,
            });
            if (decision === "skip") continue;
            if (decision !== "send") return stop(decision);
            if (step.expect && step.expect.every((text) => contains(current, text)))
                return stop("expected text already present");
            const before = step.kind === "press" && !step.expect ? signature(current) : null;
            try {
                await perform(
                    step.kind === "fill"
                        ? { target: control.n.target, action, value: step.value }
                        : { target: control.n.target, action },
                );
            } catch (error) {
                dispatchErrors.push({ step: i, error: String(error) });
            }
            sent++;
            const observed = await poll({ windowId, timeoutMs, intervalMs }, (v) => {
                if (!v.complete) return false;
                if (step.kind === "press")
                    return step.expect
                        ? step.expect.every((text) => contains(v, text))
                        : signature(v) !== before;
                const live = matches(v, step);
                return live.length === 1 && equals(live[0].info, step);
            });
            current = observed.ui;
            if (observed.status !== "matched")
                return { status: "timedOut", step: i, sent, ...diagnostics(), page: current.page };
        }
        return { status: "done", sent, ...diagnostics(), page: current.page };
    }
    return {
        page,
        pages,
        act,
        chooseFile: makeFilePanel(windowTree, resolve, perform, makeWait, choose),
    };
};
