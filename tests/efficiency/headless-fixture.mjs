// Run only generated Everyday.swift pages in a fresh Chrome Headless Shell.
// Expose their real browser accessibility trees to the test MCP adapter.
import { spawn } from "node:child_process";
import { createServer } from "node:net";
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const [binary, assets, socket, stateFile, seed, mode] = process.argv.slice(2);
const processes = [];
const sessionTransports = new Map(),
    sessions = new Map(),
    targets = new Map();
let targetSerial = 0;
const state = {
    pids: [],
    windows: {},
    ready: [],
    events: [],
    receipt: "R-" + seed + "-" + (700 + (Number(seed) % 47)),
};
function save() {
    fs.writeFileSync(stateFile + ".tmp", JSON.stringify(state));
    fs.renameSync(stateFile + ".tmp", stateFile);
}
function browser(profile) {
    const child = spawn(
        binary,
        [
            "--remote-debugging-pipe",
            "--disable-background-networking",
            "--user-data-dir=" + path.join(assets, profile),
            "--window-size=740,590",
            "about:blank",
        ],
        { stdio: ["ignore", "ignore", "inherit", "pipe", "pipe"] },
    );
    processes.push(child);
    state.pids.push(child.pid);
    const pending = new Map();
    let seq = 0,
        partial = "";
    function request(method, params = {}, sessionId) {
        const id = ++seq;
        return new Promise((resolve, reject) => {
            pending.set(id, { resolve, reject });
            child.stdio[3].write(JSON.stringify({ id, method, params, sessionId }) + "\0");
        });
    }
    child.stdio[4].setEncoding("utf8").on("data", (chunk) => {
        const messages = (partial + chunk).split("\0");
        partial = messages.pop();
        for (const raw of messages) {
            const m = JSON.parse(raw),
                p = pending.get(m.id);
            if (p) {
                pending.delete(m.id);
                if (m.error) p.reject(Error(m.error.message));
                else p.resolve(m.result);
            }
            if (m.method === "Runtime.bindingCalled" && m.params.name === "reportFixture") {
                const e = JSON.parse(m.params.payload);
                if (e.ready) state.ready.push(e.ready);
                else state.events.push(e);
                save();
            }
        }
    });
    child.on("exit", (code) => {
        for (const peer of processes) if (peer !== child) peer.kill();
        process.exit(code ?? 1);
    });
    return { pid: child.pid, request };
}
process.on("SIGTERM", () => processes.forEach((p) => p.kill()));
const primary = browser("primary-profile");
state.pid = primary.pid;
const calendar = mode === "calendar" ? browser("calendar-profile") : primary;
function send(method, params, id) {
    return sessionTransports.get(id).request(method, params, id);
}
for (const file of fs
    .readdirSync(assets)
    .filter((n) => n.endsWith(".html"))
    .sort()) {
    const title = file.slice(0, -5);
    const transport = title === "Calendar" ? calendar : primary;
    const { targetId } = await transport.request("Target.createTarget", { url: "about:blank" });
    const { sessionId } = await transport.request("Target.attachToTarget", { targetId, flatten: true });
    sessionTransports.set(sessionId, transport);
    const id = sessions.size + 1;
    sessions.set(id, { id, title, pid: transport.pid, sessionId, refs: new Map() });
    state.windows[title] = id;
    await send("Runtime.enable", {}, sessionId);
    await send("Page.enable", {}, sessionId);
    await send("Accessibility.enable", {}, sessionId);
    await send("Runtime.addBinding", { name: "reportFixture" }, sessionId);
    await send(
        "Page.addScriptToEvaluateOnNewDocument",
        {
            source: "window.webkit={messageHandlers:{record:{postMessage:x=>reportFixture(JSON.stringify(x))}}}",
        },
        sessionId,
    );
    await send("Page.navigate", { url: pathToFileURL(path.join(assets, file)).href }, sessionId);
}

const roles = {
    RootWebArea: "AXWebArea",
    StaticText: "AXStaticText",
    heading: "AXHeading",
    button: "AXButton",
    textbox: "AXTextField",
    combobox: "AXPopUpButton",
    MenuListPopup: "AXMenu",
    option: "AXMenuItem",
    checkbox: "AXCheckBox",
    radio: "AXRadioButton",
    link: "AXLink",
    paragraph: "AXGroup",
    navigation: "AXNavigation",
    main: "AXGroup",
    article: "AXGroup",
    LabelText: "AXGroup",
    form: "AXForm",
};
function ref(w, backend) {
    if (!w.refs.has(backend)) {
        const key = "ax-" + ++targetSerial;
        w.refs.set(backend, key);
        targets.set(key, { w, backend });
    }
    return w.refs.get(backend);
}
async function tree(w, o) {
    const { nodes } = await send("Accessibility.getFullAXTree", {}, w.sessionId);
    const byId = new Map(nodes.map((n) => [n.nodeId, n]));
    const selected = o.fields && new Set(["role", ...o.fields]);
    let truncated = false,
        budget = o.maxNodes ?? 500;
    function visibleChildren(node) {
        return (node?.childIds ?? []).flatMap((id) => {
            const child = byId.get(id);
            if (!child || child.role.value === "InlineTextBox") return [];
            return child.ignored ? visibleChildren(child) : [child];
        });
    }
    function convert(n, d) {
        if (!n || n.role.value === "InlineTextBox") return [];
        const children = visibleChildren(n);
        if (n.ignored) return children.flatMap((child) => convert(child, d));
        if (budget <= 0 || d > (o.maxDepth ?? 6)) {
            truncated = true;
            return [];
        }
        budget--;
        const role = roles[n.role.value] ?? "AXGroup";
        const attrs = Object.fromEntries((n.properties ?? []).map((p) => [p.name, p.value.value]));
        const actions =
            role === "AXTextField"
                ? ["AXSetValue"]
                : role === "AXMenuItem"
                  ? ["AXPress", "AXPick"]
                  : ["AXButton", "AXRadioButton", "AXCheckBox", "AXLink", "AXPopUpButton"].includes(role)
                    ? ["AXPress"]
                    : [];
        const row = {
            role,
            target: ref(w, n.backendDOMNodeId ?? 0),
            title: n.name?.value ?? "",
            actions,
            enabled: attrs.disabled !== true,
            childCount: children.length,
        };
        if (n.value) row.value = n.value.value;
        if (role === "AXCheckBox" || role === "AXRadioButton")
            row.value = attrs.checked === "true" ? 1 : 0;
        if (role === "AXTextField") row.settable = true;
        for (const k of Object.keys(row))
            if (selected && !["role", "target"].includes(k) && !selected.has(k)) delete row[k];
        row.children = children.flatMap((child) => convert(child, d + 1));
        return [row];
    }
    const root = o.target
        ? nodes.find((n) => n.backendDOMNodeId === targets.get(o.target)?.backend)
        : nodes[0];
    if (o.target && o.page) {
        if (!root && targets.get(o.target)?.backend !== -1) throw Error("The element no longer exists");
        const items = root ? visibleChildren(root) : [nodes[0]];
        const { offset, limit } = o.page;
        if (offset > items.length) throw Error("Child offset exceeds the current list size");
        const end = Math.min(offset + limit, items.length);
        const children = items
            .slice(offset, end)
            .flatMap((child) => convert(child, 0))
            .map(({ children, ...row }) => row);
        return {
            pid: w.pid,
            parent: o.target,
            children,
            total: items.length,
            nextOffset: end < items.length ? end : null,
        };
    }
    const elements = convert(root, o.target ? 0 : 1);
    if (o.target) return { pid: w.pid, root: elements[0], truncated };
    return {
        pid: w.pid,
        windowInput: { status: "ready", windowId: w.id },
        truncated,
        focused: null,
        window: {
            role: "AXWindow",
            title: w.title,
            target: ref(w, -1),
            actions: ["AXRaise"],
            children: elements,
        },
    };
}
async function operate(op, o) {
    if (op === "ListWindows")
        return {
            value: {
                windows: [...sessions.values()]
                    .filter((w) => !o.pid || w.pid === o.pid)
                    .map((w) => ({
                        windowId: w.id,
                        pid: w.pid,
                        title: w.title,
                        bounds: [0, 0, 740, 590],
                        onScreen: true,
                    })),
            },
        };
    const entry = targets.get(o.target),
        w =
            entry?.w ??
            sessions.get(o.windowId ?? o.target?.windowId) ??
            [...sessions.values()].find((window) => !o.pid || window.pid === o.pid);
    if (op === "ReadUi" || op === "ReadElement") return { value: await tree(w, o) };
    if (op === "PerformUiAction") {
        if (!entry) throw Error("Unknown fixture target");
        if (o.action !== "AXRaise") {
            const { object } = await send(
                "DOM.resolveNode",
                { backendNodeId: entry.backend },
                w.sessionId,
            );
            const fn =
                o.action === "AXPress" || o.action === "AXPick"
                    ? "function(){if(this instanceof HTMLOptionElement){const select=this.closest('select');select.selectedIndex=this.index;select.dispatchEvent(new Event('input',{bubbles:true}));select.dispatchEvent(new Event('change',{bubbles:true}))}else if(this instanceof HTMLSelectElement){this.showPicker()}else this.click()}"
                    : o.action === "AXSetValue"
                      ? "function(value){this.focus();this.value=value;this.dispatchEvent(new Event('input',{bubbles:true}));this.dispatchEvent(new Event('change',{bubbles:true}))}"
                      : null;
            if (!fn) throw Error("Unsupported fixture action " + o.action);
            const r = await send(
                "Runtime.callFunctionOn",
                {
                    objectId: object.objectId,
                    functionDeclaration: fn,
                    userGesture: true,
                    arguments: [{ value: o.value ?? null }],
                },
                w.sessionId,
            );
            if (r.exceptionDetails) throw Error("Browser action failed");
        }
        return {
            value: {
                result: { action: o.action, pid: w.pid, target: o.target },
                sentAtMs: performance.now(),
            },
        };
    }
    if (op === "ObserveScreen") {
        const { data } = await send("Page.captureScreenshot", { format: "png" }, w.sessionId);
        return { value: { images: [{ index: 0 }], target: { windowId: w.id } }, image: data };
    }
    throw Error("Unsupported isolated fixture operation " + op);
}
const costs = {};
const server = createServer((conn) => {
    let buffer = "";
    conn.setEncoding("utf8").on("data", async (chunk) => {
        buffer += chunk;
        if (!buffer.includes("\n")) return;
        const { op, options } = JSON.parse(buffer);
        const begin = performance.now();
        try {
            conn.end(JSON.stringify(await operate(op, options)) + "\n");
        } catch (err) {
            conn.end(JSON.stringify({ error: err.message }) + "\n");
        } finally {
            const cost = (costs[op] ??= { calls: 0, milliseconds: 0 });
            cost.calls++;
            cost.milliseconds += performance.now() - begin;
            fs.writeFileSync(path.join(path.dirname(stateFile), "adapter.json"), JSON.stringify(costs));
        }
    });
});
server.listen(socket, () => save());
