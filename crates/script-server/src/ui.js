// Compact AX observations. All native reads and mutations still pass through
// the invocation's ordinary bindings, including cancellation and Locked Use.
((readUI, readElement, makeWait, dispatchAllowed, perform, [remember, recall, compare, overviewLimit]) => {
    const fields = ["title", "description", "value", "placeholder", "actions", "enabled", "childCount"];
    const valid = new Set(["windowId", "pid", "target", "snapshot", "role", "name", "text", "within",
        "bounds", "offset", "limit", "maxText", "maxDepth", "maxNodes"]);
    function integer(value, min, max, name) {
        if (!Number.isInteger(value) || value < min || value > max)
            throw new RangeError(name + " must be an integer from " + min + " to " + max);
        return value;
    }
    function selector(query) {
        for (const key of ["role", "name", "text"])
            if (query[key] !== undefined && typeof query[key] !== "string")
                throw new TypeError(key + " must be a string");
        return (node, name) => (query.role === undefined || node.role === query.role)
            && (query.name === undefined || name === query.name)
            && (query.text === undefined || [node.title, node.description, node.value, node.placeholder]
                .some(v => v != null && String(v).includes(query.text)));
    }
    const label = node => node.title || node.description || node.placeholder ||
        (typeof node.value === "string" ? node.value : undefined);
    async function read(options = {}) {
        for (const key of Object.keys(options))
            if (!valid.has(key)) throw new TypeError("Unknown ui.read option: " + key);
        const {target, pid, windowId, snapshot, bounds = false, maxDepth = 24, maxNodes = 500} = options;
        if ([target, pid, windowId, snapshot].filter(v => v !== undefined).length !== 1)
            throw new TypeError("ui.read requires exactly one of windowId, pid, target or snapshot");
        if (windowId !== undefined) integer(windowId, 1, 0xffffffff, "windowId");
        if (pid !== undefined) integer(pid, 1, 0x7fffffff, "pid");
        for (const id of [target, snapshot])
            if (id !== undefined && (typeof id !== "string" || !id.length))
                throw new TypeError("target and snapshot must be nonempty handle strings");
        if (typeof bounds !== "boolean") throw new TypeError("bounds must be a boolean");
        if (snapshot !== undefined) {
            if (options.maxDepth !== undefined || options.maxNodes !== undefined)
                throw new TypeError("Set traversal limits when capturing a snapshot");
            return project(recall(snapshot).source, options);
        }
        const request = {maxDepth, maxNodes, fields: bounds ? [...fields, "position", "size"] : fields};
        const source = target !== undefined ? await readElement({...request, target})
            : await readUI({...request, windowId, pid});
        return project(source, options);
    }

    function project(source, options, fullText = false) {
        const {bounds = false, within} = options;
        if (within !== undefined && (!within || typeof within !== "object" ||
            !Object.keys(within).length || Object.keys(within).some(k => !["role", "name", "text"].includes(k))))
            throw new TypeError("within requires an AX role, name or text selector");
        const limit = integer(options.limit ?? 40, 1, 500, "limit");
        const offset = integer(options.offset ?? 0, 0, 500, "offset");
        const maxText = fullText ? Infinity : integer(options.maxText ?? 240, 1, 65536, "maxText");
        const match = selector(options);
        const scope = within && selector(within);
        function row(node, name, depth) {
            const item = {target: node.target, role: node.role, depth};
            function field(key, value) {
                if (typeof value === "string" && value.length > maxText) {
                    (item.clipped ??= []).push(key);
                    value = value.slice(0, maxText);
                }
                if (value !== undefined && value !== null && value !== "") item[key] = value;
            }
            field("name", name);
            if (node.childCount > 0) item.childCount = node.childCount;
            if (node.description !== name) field("description", node.description);
            if (node.value !== name) field("value", node.value);
            if (node.placeholder !== name) field("placeholder", node.placeholder);
            if (node.actions?.length) item.actions = node.actions;
            if (node.enabled === false) item.enabled = false;
            if (bounds && node.position && node.size)
                item.bounds = [node.position.x, node.position.y, node.size.width, node.size.height];
            return item;
        }
        const rows = [];
        let total = 0;
        function visit(node, inside, depth) {
            if (!node) return;
            const name = label(node);
            const inScope = inside || scope(node, name);
            if (inScope && match(node, name)) {
                if (total >= offset && rows.length < limit) rows.push(row(node, name, depth));
                total++;
            }
            for (const child of node.children ?? []) visit(child, inScope, depth + 1);
        }
        visit(source.window ?? source.root, !scope, 0);
        const result = {pid: source.pid, total, truncated: source.truncated, rows};
        if (source.windowInput) result.windowInput = source.windowInput;
        if (source.windowInput?.status !== "ready" && source.windowDiagnostics)
            result.windowDiagnostics = source.windowDiagnostics;
        if (source.focused) result.focused = row(source.focused, label(source.focused), undefined);
        if (offset + rows.length < total) result.nextOffset = offset + rows.length;
        return result;
    }

    async function* children({target, pageSize = 120, fields = ["title", "description", "value"]}) {
        integer(pageSize, 1, 500, "pageSize");
        let offset = 0, total;
        do {
            const page = await readElement({target, fields, page: {offset, limit: pageSize}});
            if (total !== undefined && total !== page.total)
                throw new Error("The direct child count changed between pages");
            total = page.total;
            for (const node of page.children) {
                node.name = label(node);
                yield node;
            }
            target = page.parent;
            offset = page.nextOffset;
        } while (offset !== null);
    }

    async function capture(options) {
        const {windowId, maxDepth = 24, maxNodes = 500} = options;
        if (!Number.isInteger(windowId) || windowId <= 0 ||
            Object.keys(options).some(k => !["windowId", "maxDepth", "maxNodes"].includes(k)))
            throw new TypeError("ui.capture requires windowId and optional maxDepth, maxNodes");
        const source = await readUI({windowId, maxDepth, maxNodes, fields: [...fields, "position", "size"]});
        const snapshot = source.windowInput?.status === "ready"
            ? remember(JSON.stringify({windowId, maxDepth, maxNodes, source})) : null;
        return {snapshot, pid: source.pid, atMs: source.atMs, windowInput: source.windowInput,
            truncated: source.truncated,
            windowDiagnostics: source.windowInput?.status !== "ready" ? source.windowDiagnostics : undefined};
    }
    async function inspect(options) {
        const observation = await capture(options);
        if (!observation.snapshot) return observation;
        const source = recall(observation.snapshot).source;
        const view = project(source, {limit: 500, maxText: 96});
        const groups = new Map();
        const sampleLimit = overviewLimit(view.total);
        for (const row of view.rows) {
            const role = row.role ?? "unknown";
            if (!groups.has(role)) groups.set(role, {role, count: 0, samples: []});
            const group = groups.get(role);
            group.count++;
            if (group.samples.length < sampleLimit) group.samples.push(row);
            else group.last = row;
        }
        return {...observation, nodes: view.total, groups: [...groups.values()], focused: view.focused};
    }
    function diff(before, after, options = {}) {
        for (const key of Object.keys(options))
            if (!["role", "name", "text", "within", "bounds", "maxText", "offset", "limit"].includes(key))
                throw new TypeError("Unknown ui.diff option: " + key);
        if (options.bounds !== undefined && typeof options.bounds !== "boolean")
            throw new TypeError("bounds must be a boolean");
        const a = recall(before), b = recall(after);
        if (a.windowId !== b.windowId || a.source.pid !== b.source.pid ||
            a.maxDepth !== b.maxDepth || a.maxNodes !== b.maxNodes)
            throw new Error("Compare snapshots of the same window and traversal limits");
        const offset = integer(options.offset ?? 0, 0, 1000, "offset");
        const limit = integer(options.limit ?? 40, 1, 1000, "limit");
        const query = {...options, offset: 0, limit: 500};
        const left = project(a.source, query, true), right = project(b.source, query, true);
        const edits = compare(left.rows, right.rows);
        const shown = edits.slice(offset, offset + limit);
        const oldRows = project(a.source, query).rows, newRows = project(b.source, query).rows;
        const result = {before, after, total: edits.length, truncated: left.truncated || right.truncated,
            changes: shown.map(([side, index]) => ({side, index,
                row: side === "before" ? oldRows[index] : newRows[index]}))};
        if (offset + shown.length < edits.length) result.nextOffset = offset + shown.length;
        return result;
    }

    const poll = makeWait(read);
    function wait(options, predicate) {
        if (options.target !== undefined || options.snapshot !== undefined)
            throw new TypeError("ui.wait requires a window or process; element references expire across reads");
        return poll(options, predicate);
    }
    async function flow(options, next) {
        const {maxSteps = 32, timeoutMs, intervalMs, ...query} = options;
        integer(maxSteps, 1, 256, "maxSteps");
        integer(timeoutMs ?? 2000, 1, 30000, "timeoutMs");
        integer(intervalMs ?? 100, 20, 1000, "intervalMs");
        if (!Number.isInteger(query.windowId) || query.windowId <= 0 || typeof next !== "function")
            throw new TypeError("ui.flow requires a windowId and a synchronous decision function");
        let view = await read(query);
        let sent = 0;
        while (true) {
            if (view.windowInput?.status !== "ready") return {status: "windowUnavailable", sent, view};
            const observed = new Map(view.rows.map(r => [r.target, {
                enabled: r.enabled !== false, actions: new Set(r.actions),
            }]));
            const step = next(view);
            if (!step || typeof step !== "object" || typeof step.then === "function")
                throw new TypeError("Return {done:value} or {target,action,until} from ui.flow");
            if (Object.hasOwn(step, "done")) return {status: "done", sent, result: step.done};
            if (sent >= maxSteps) return {status: "stepLimit", sent, view};
            const {target, action, value, until} = step;
            if (typeof until !== "function") throw new TypeError("A flow action requires an until predicate");
            const row = observed.get(target);
            if (!dispatchAllowed(view.windowInput?.status === "ready", !!row, row?.enabled === true,
                row?.actions.has(action) === true, sent, maxSteps))
                throw new Error("Choose an enabled target and advertised action from the current rows");
            // A condition already true before posting cannot witness progress.
            if (until(view) !== false) throw new Error("until must be false on the pre-action observation");
            await perform({target, action, value});
            sent++;
            const observation = await wait({...query, timeoutMs, intervalMs}, until);
            view = observation.ui;
            if (observation.status === "timedOut") return {status: "timedOut", sent, view};
        }
    }
    return {inspect, read, children, capture, diff, wait, flow};
})
