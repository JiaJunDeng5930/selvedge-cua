// Present the current document or sheet, and re-resolve named controls on every edit.
(
    [readUI, readElement],
    windows,
    perform,
    makeWait,
    [choose, detachedMenuFor, requiresObservation],
    readWindowText,
    makeFilePanel,
) => {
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
    const pickers = new Set(["AXPopUpButton", "AXComboBox"]);
    const optionRoles = new Set(["AXMenuItem", "AXListBoxOption", "AXMenuListOption"]);
    function optionName(n) {
        return n.title || n.description || (typeof n.value === "string" ? n.value : "");
    }
    function optionSummary(n) {
        const name = optionName(n);
        return n.enabled === false ? { name, disabled: true } : name;
    }
    function menuItems(control) {
        const items = [];
        function visit(n) {
            if (pickers.has(n.role)) return;
            if (optionRoles.has(n.role)) {
                if (optionName(n)) items.push(n);
                return;
            }
            for (const c of n.children ?? []) visit(c);
        }
        for (const c of control.children ?? []) visit(c);
        return items;
    }
    function advertised(n, actions) {
        return actions.find((a) => n?.actions?.includes(a));
    }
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
            if (Object.keys(scope).length !== 1 || !Number.isInteger(scope.windowId) || scope.windowId <= 0)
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
            (w) => (w.onScreen || w.background === true) && (title === undefined ? w.title : w.title === title),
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
            documents = [],
            detachedMenus = [];
        function regions(n, insidePicker = false) {
            if (n.role === "AXSheet" || n.subrole === "AXDialog" || n.role === "AXDialog") sheets.push(n);
            else if (n.role === "AXWebArea") documents.push(n);
            else if (!insidePicker && n.role === "AXMenu") detachedMenus.push(n);
            for (const child of n.children ?? []) regions(child, insidePicker || pickers.has(n.role));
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
        function visit(n, within, insidePicker = false) {
            if (chromeButtons.has(n.subrole) || (insidePicker && optionRoles.has(n.role))) return;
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
                pickers.has(n.role) ||
                checks.has(n.role) ||
                action.includes("AXPress") ||
                action.includes("AXSetValue")
            ) {
                const info = { role: n.role, name: label };
                if (
                    !secure &&
                    (editable || pickers.has(n.role) || checks.has(n.role)) &&
                    n.value !== undefined
                )
                    info.value = n.value;
                if (pickers.has(n.role)) {
                    const options = menuItems(n);
                    if (options.length) {
                        info.options = options.slice(0, 24).map(optionSummary);
                        if (options.length > 24) info.optionCount = options.length;
                    }
                }
                if (within) info.within = within;
                if (secure) info.secure = true;
                if (n.enabled === false) info.disabled = true;
                controls.push({ info, n });
            } else if (proseRoles.has(n.role) && label && lines.at(-1) !== label) lines.push(label);
            for (const child of n.children ?? []) visit(child, within, insidePicker || pickers.has(n.role));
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
            detachedMenus,
            text,
            complete: !source.truncated && sheets.length < 2,
            content,
            raise: source.window.actions?.includes("AXRaise") ? source.window.target : null,
        };
    }
    async function windowTree(options) {
        const full = await readUI(options);
        if (!full.truncated || !full.window?.target || full.windowInput?.status !== "ready") return full;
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
    async function snapshot(windowId, geometry = false) {
        return view(
            await windowTree({
                windowId,
                maxDepth: 32,
                maxNodes: 500,
                fields: geometry ? [...fields, "position", "size"] : fields,
            }),
            windowId,
        );
    }
    async function readyView(windowId, { reveal = false, timeoutMs = 2000, intervalMs = 80 } = {}) {
        const first = await snapshot(windowId);
        if (first.content) return first;
        const checked = await poll({ windowId, timeoutMs: 300, intervalMs: 60 }, (v) => !!v.content);
        const current = checked.ui;
        if (!reveal || !current.complete || current.content || !current.raise) return current;
        let error;
        try {
            await perform({ target: current.raise, action: "AXRaise" });
        } catch (e) {
            error = String(e);
        }
        const revealed = await poll(
            { windowId, timeoutMs, intervalMs },
            (v) => !!v.content || !!v.page.unavailable,
        );
        if (!revealed.ui.content && error) revealed.ui.page.revealError = error;
        return revealed.ui;
    }
    function documentOptions(options) {
        if (
            !options ||
            typeof options !== "object" ||
            Array.isArray(options) ||
            Object.keys(options).some((k) => k !== "reveal") ||
            (options.reveal !== undefined && typeof options.reveal !== "boolean")
        )
            throw Error("Use {reveal:true} to allow raising a window that only exposes its frame");
        return options;
    }
    async function document(windowId, options, includeTargets = false) {
        const observed = await readyView(windowId, options);
        const page = observed.page;
        if (page.unavailable) return page;
        if (observed.content) {
            if (includeTargets) {
                page.controls = observed.controls.map(({ info, n }) =>
                    !info.disabled && !info.secure && n.actions?.length
                        ? { ...info, target: n.target }
                        : info,
                );
            }
            return page;
        }
        page.controlsUnavailable = true;
        if (observed.complete && observed.raise && !options?.reveal) page.revealAvailable = true;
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
    async function page(scope, options = {}) {
        const settings = documentOptions(options);
        return document((await resolve(scope, false))[0], settings, true);
    }
    async function pages(scope, options = {}) {
        const settings = documentOptions(options);
        const scopes = Array.isArray(scope) ? scope : [scope];
        if (!scopes.length || scopes.length > 16) throw Error("Use 1–16 window scopes");
        const ids = new Set();
        for (const selected of scopes) for (const id of await resolve(selected, true)) ids.add(id);
        if (ids.size > 16) throw Error("Select at most 16 windows");
        const out = [];
        for (const id of ids) out.push(await document(id, settings));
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
            const mapping = own(step, "select") ? "select" : "fill";
            if (
                keys.length === 1 &&
                own(step, mapping) &&
                step[mapping] &&
                typeof step[mapping] === "object" &&
                !Array.isArray(step[mapping])
            ) {
                const entries = Object.entries(step[mapping]);
                if (!entries.length) throw Error(mapping + " requires named fields");
                for (const [name, value] of entries) {
                    if (!name || typeof value !== "string" || (mapping === "select" && !value))
                        throw Error(mapping + " takes exact labels and strings");
                    result.push({ kind: mapping, name, value, within: step.within });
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
                    "Use {fill:{label:value}}, {select:{label:option}}, {check:label}, {uncheck:label}, or {press:label,expect?:text}",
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
                (s.kind === "select"
                    ? pickers.has(info.role)
                    : s.kind === "fill"
                      ? fieldRoles.has(info.role)
                      : s.kind === "toggle"
                        ? checks.has(info.role)
                        : true),
        );
    }
    function equals(info, s) {
        if (s.kind === "fill" || s.kind === "select") return info.value === s.value;
        return s.value
            ? info.value === true || info.value === 1 || info.value === "1"
            : info.value === false || info.value === 0 || info.value === "0";
    }
    function contains(v, needle) {
        return v.text.includes(needle) || v.controls.some(({ info }) => info.name.includes(needle));
    }
    const poll = makeWait(async ({ windowId }) => snapshot(windowId));
    const menuPoll = makeWait(({ windowId }) => snapshot(windowId, true));
    async function exposeMenu(current, step, timing, send) {
        const found = matches(current, step),
            n = found[0]?.n;
        const open = advertised(n, ["AXPress", "AXShowMenu"]);
        const existing = n ? menuItems(n) : [];
        const decision = choose(
            current.complete,
            found.length,
            n?.enabled !== false,
            !!open,
            existing.length > 0,
        );
        if (decision === "skip") return { current, items: existing };
        if (decision !== "send") return { current, reason: decision };
        if (current.detachedMenus.length) return { current, reason: "another menu is already open" };
        await send({ target: n.target, action: open });
        // WebKit puts the AppKit menu beside the web view. Its selected item
        // covers the popup field, even though the field has no AX children.
        let items, menu;
        const opened = await menuPoll(timing, (v) => {
            const controls = matches(v, step);
            if (!v.complete || controls.length !== 1) return false;
            const owner = controls[0].n;
            items = menuItems(owner);
            if (items.length) {
                menu = (owner.children ?? []).find((c) => c.role === "AXMenu");
                return true;
            }
            const candidate = v.detachedMenus[0];
            if (!candidate) return false;
            items = menuItems(candidate);
            const x = owner.position?.x + owner.size?.width / 2;
            const y = owner.position?.y + owner.size?.height / 2;
            const anchored = items.some(
                (i) =>
                    optionName(i) === owner.value &&
                    x >= i.position?.x &&
                    x < i.position?.x + i.size?.width &&
                    y >= i.position?.y &&
                    y < i.position?.y + i.size?.height,
            );
            if (!detachedMenuFor(!current.detachedMenus.length, v.detachedMenus.length === 1, anchored))
                return false;
            menu = candidate;
            return true;
        });
        current = opened.ui;
        if (opened.status !== "matched")
            return { current, reason: "no options observed for the named control" };
        return { current, items, menu, opened: true };
    }
    async function closeOpenedMenu(menu, step, timing, send) {
        if (!menu.opened) return {};
        if (!advertised(menu.menu, ["AXCancel"])) return { opened: true };
        await send({ target: menu.menu.target, action: "AXCancel" });
        const closed = await poll(timing, (v) => {
            const controls = matches(v, step);
            return (
                v.complete &&
                !v.detachedMenus.length &&
                controls.length === 1 &&
                !menuItems(controls[0].n).length
            );
        });
        return closed.status === "matched" ? {} : { closeUnconfirmed: true };
    }
    async function options(scope, name, within) {
        if (
            typeof name !== "string" ||
            !name ||
            (within !== undefined && (typeof within !== "string" || !within))
        )
            throw Error("Pass a control label and an optional group name");
        const [windowId] = await resolve(scope, false);
        const errors = [];
        const timing = { windowId, timeoutMs: 1800, intervalMs: 80 };
        const step = { kind: "select", name, within };
        const send = async (command) => {
            try {
                await perform(command);
            } catch (error) {
                errors.push(String(error));
            }
        };
        const menu = await exposeMenu(await readyView(windowId), step, timing, send);
        const diagnostics = () => (errors.length ? { dispatchErrors: errors } : {});
        if (menu.reason)
            return { status: "blocked", reason: menu.reason, page: menu.current.page, ...diagnostics() };
        const result = { status: "ready", options: menu.items.map(optionSummary) };
        Object.assign(result, await closeOpenedMenu(menu, step, timing, send));
        return { ...result, ...diagnostics() };
    }
    async function act(scope, actions, options = {}) {
        const readOnly = Array.isArray(actions) && actions.length === 0 && options.reveal === true;
        const list = readOnly ? [] : steps(actions);
        if (Object.keys(options).some((k) => !["timeoutMs", "intervalMs", "reveal"].includes(k)))
            throw Error("Unknown ui.act option");
        const timeoutMs = bounded(options.timeoutMs ?? 1800, 30000, "timeoutMs");
        const intervalMs = bounded(options.intervalMs ?? 80, 1000, "intervalMs");
        if (intervalMs < 20) throw Error("intervalMs must be at least 20");
        if (options.reveal !== undefined && typeof options.reveal !== "boolean")
            throw Error("reveal must be boolean");
        const [windowId] = await resolve(scope, false);
        const timing = { reveal: options.reveal, timeoutMs, intervalMs };
        if (readOnly) {
            const page = await document(windowId, timing, true);
            return { status: page.unavailable ? "blocked" : "done", sent: 0, page };
        }
        let current = await readyView(windowId, timing),
            sent = 0;
        const dispatchErrors = [];
        const diagnostics = () => (dispatchErrors.length ? { dispatchErrors } : {});
        if (!current.content && !current.page.unavailable) current.page.controlsUnavailable = true;
        for (let i = 0; i < list.length; i++) {
            const step = list[i],
                found = matches(current, step),
                control = found[0];
            const action = step.kind === "fill" ? "AXSetValue" : "AXPress";
            const supported =
                step.kind === "select"
                    ? control &&
                      (!!advertised(control.n, ["AXPress", "AXShowMenu"]) ||
                          menuItems(control.n).length > 0)
                    : control?.n.actions?.includes(action);
            const decision = choose(
                current.complete,
                found.length,
                control?.info.disabled !== true,
                control?.info.secure !== true && !!supported,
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
            const send = async (command) => {
                sent++;
                try {
                    await perform(command);
                    return true;
                } catch (error) {
                    dispatchErrors.push({ step: i, error: String(error) });
                    return false;
                }
            };
            if (step.kind === "select") {
                const menu = await exposeMenu(current, step, { windowId, timeoutMs, intervalMs }, send);
                current = menu.current;
                if (menu.reason) return stop(menu.reason);
                const options = menu.items.filter((n) => optionName(n) === step.value),
                    item = options[0];
                const pick = advertised(item, ["AXPick", "AXPress"]);
                const eligible = choose(
                    current.complete,
                    options.length,
                    item?.enabled !== false,
                    !!pick,
                    false,
                );
                if (eligible !== "send") {
                    const closed = await closeOpenedMenu(
                        menu,
                        step,
                        { windowId, timeoutMs, intervalMs },
                        send,
                    );
                    return {
                        ...stop(eligible),
                        options: menu.items.slice(0, 24).map(optionSummary),
                        ...closed,
                    };
                }
                await send({ target: item.target, action: pick });
            } else {
                const dispatched = await send(
                    step.kind === "fill"
                        ? { target: control.n.target, action, value: step.value }
                        : { target: control.n.target, action },
                );
                if (!requiresObservation(step.kind === "press", step.expect !== undefined)) {
                    return {
                        status: dispatched ? "dispatched" : "dispatchError",
                        step: i,
                        sent,
                        ...diagnostics(),
                    };
                }
            }
            const observed = await poll({ windowId, timeoutMs, intervalMs }, (v) => {
                if (!v.complete) return false;
                if (step.kind === "press") return step.expect.every((text) => contains(v, text));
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
        options,
        chooseFile: makeFilePanel(windowTree, resolve, perform, makeWait, choose),
    };
};
