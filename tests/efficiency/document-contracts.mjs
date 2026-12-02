// Adversarial adapter observations for behaviors hard to schedule on a live desktop.
// Production uses the extracted admission rule. These cases exercise observation and dispatch at its boundary.
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
const source = (name) =>
    fs.readFileSync(new URL("../../crates/script-server/src/" + name, import.meta.url), "utf8");
const factory = (name) => vm.runInThisContext("(" + source(name).trim().replace(/;$/, "") + ")");
const buildWait = (read) => async (opts, predicate) => {
    let ui;
    for (let i = 0; i < 8; i++) {
        ui = await read(opts);
        if (predicate(ui)) return { status: "matched", ui };
    }
    return { status: "timedOut", ui };
};
const choose = (complete, count, enabled, supported, satisfied) =>
    !complete
        ? "incomplete"
        : count !== 1
          ? "missing or ambiguous"
          : satisfied
            ? "skip"
            : !enabled || !supported
              ? "unsupported"
              : "send";
const node = (role, extra = {}) => ({ role, children: [], ...extra });
const window = (children, truncated = false) => ({
    windowInput: { status: "ready" },
    window: node("AXWindow", { title: "Work", children }),
    truncated,
});
const field = (name, target, value) =>
    node("AXTextField", { title: name, target, actions: ["AXSetValue"], value });
const press = (name, target) => node("AXButton", { title: name, target, actions: ["AXPress"] });
const group = (title, ...children) => node("AXGroup", { title, children });
const readText = async () => ({ text: "Image-only receipt 419" });
function pages(read, perform, readElement = () => assert.fail("unexpected subtree read")) {
    return factory("page.js")(
        [read, readElement],
        async () => ({ windows: [{ windowId: 7, title: "Work", onScreen: true }] }),
        perform,
        buildWait,
        [choose, (clean, unique, anchored) => clean && unique && anchored],
        readText,
        factory("file-panel.js"),
    );
}
{
    const fields = [field("Email", "north", "a"), field("Email", "south", "b")];
    const dispatched = [];
    const api = pages(
        async () => window([group("North", fields[0]), group("South", fields[1])]),
        async (o) => {
            dispatched.push(o.target);
            fields.find((n) => n.target === o.target).value = o.value;
        },
    );
    assert.equal((await api.act(7, [{ fill: { Email: "x" } }])).status, "blocked");
    assert.equal((await api.act(7, [{ within: "South", fill: { Email: "x" } }])).status, "done");
    assert.deepEqual(dispatched, ["south"]);
    assert.equal(fields[0].value, "a");
}
{
    let applied = false,
        calls = 0;
    const api = pages(
        async () =>
            window(applied ? [node("AXStaticText", { value: "Saved 419" })] : [press("Save", "save")]),
        async () => {
            calls++;
            applied = true;
            throw Error("native dispatch reported failure");
        },
    );
    const r = await api.act(7, [{ press: "Save", expect: "Saved 419" }]);
    assert.equal(r.status, "done");
    assert.equal(r.dispatchErrors.length, 1);
    assert.equal(calls, 1);
}
{
    let calls = 0;
    const api = pages(
        async () => window([press("Save", "save")]),
        async () => {
            calls++;
            throw Error("unavailable");
        },
    );
    assert.equal((await api.act(7, [{ press: "Save", expect: "Saved 419" }])).status, "timedOut");
    assert.equal(calls, 1);
    const incomplete = pages(
        async () => window([press("Save", "save")], true),
        async () => calls++,
    );
    assert.equal((await incomplete.act(7, [{ press: "Save" }])).status, "blocked");
    assert.equal(calls, 1);
    const protectedField = pages(
        async () => window([field("PIN", "pin", "")].map((n) => ({ ...n, subrole: "AXSecureTextField" }))),
        async () => calls++,
    );
    assert.equal((await protectedField.act(7, [{ fill: { PIN: "" } }])).status, "blocked");
    assert.equal(calls, 1);
    const image = pages(
        async () => window([]),
        async () => calls++,
    );
    assert.equal((await image.page(7)).source, "screenText");
}
{
    const open = (entries, menu = false, name = "Inbox") =>
        window([
            node("AXSheet", {
                identifier: "open-panel",
                children: [
                    ...entries.map((p) =>
                        node("AXTextField", {
                            target: p,
                            filename: p.split("/").at(-1),
                            filePath: p,
                            actions: ["AXOpen"],
                        }),
                    ),
                    node("AXPopUpButton", {
                        identifier: "where popup",
                        value: name,
                        target: "where",
                        actions: ["AXPress"],
                        children: menu
                            ? [
                                  node("AXMenu", {
                                      children: [name, "Work"].map((title) =>
                                          node("AXMenuItem", {
                                              title,
                                              identifier: "retargetFromMenuItem:",
                                              target: title,
                                              actions: ["AXPress"],
                                          }),
                                      ),
                                  }),
                              ]
                            : [],
                    }),
                ],
            }),
        ]);
    const views = [
        open(["/Work/Inbox/brief"]),
        open(["/Work/Inbox/brief"], true),
        open(["/Work/Inbox", "/Work/Evidence"], false, "Work"),
        open(["/Work/Evidence/brief"], false, "Evidence"),
        window([]),
    ];
    let index = 0;
    const dispatched = [];
    const api = pages(
        async () => views[index],
        async (o) => {
            dispatched.push(o.target);
            index++;
            if (o.action === "AXOpen") {
                assert.equal(o.expectedFilePath, o.target);
                return { result: { nativeError: "AX error after effect" } };
            }
            throw Error("AX error after effect");
        },
    );
    const r = await api.chooseFile(7, "/Work/Evidence/brief");
    assert.equal(r.status, "chosen");
    assert.deepEqual(dispatched, ["where", "Work", "/Work/Evidence", "/Work/Evidence/brief"]);
    assert.equal(r.dispatchErrors.length, 4);
    // The title changes before the old directory's rows disappear. Decisions
    // made against that intermediate list would reopen Where or stop early.
    const delayedViews = [
        views[0],
        views[1],
        open(["/Work/Inbox/brief"], false, "Work"),
        views[2],
        open(["/Work/Evidence", "/Work/Inbox"], false, "Evidence"),
        views[3],
        views[4],
    ];
    const actual = [];
    const delayed = pages(
        async () => delayedViews.shift(),
        async (o) => actual.push(o.target),
    );
    assert.equal((await delayed.chooseFile(7, "/Work/Evidence/brief")).status, "chosen");
    assert.deepEqual(actual, ["where", "Work", "/Work/Evidence", "/Work/Evidence/brief"]);

    const nested = pages(
        async () =>
            window([
                node("AXSheet", {
                    identifier: "open-panel",
                    children: [node("AXSheet", { title: "Go to Folder" })],
                }),
            ]),
        async () => assert.fail("nested sheet received input"),
    );
    assert.equal((await nested.chooseFile(7, "/Work/Evidence/brief")).status, "blocked");
    const duplicate = pages(
        async () => open(["/Work/brief", "/Work/brief"]),
        async () => assert.fail("duplicate file received input"),
    );
    assert.equal((await duplicate.chooseFile(7, "/Work/brief")).status, "blocked");
}

{
    const sheet = node("AXSheet", {
        target: "sheet",
        identifier: "open-panel",
        children: [press("Use fixture", "use")],
    });
    const api = pages(
        async (options) => (options.maxDepth === 1 ? window([sheet]) : window([], true)),
        async () => {},
        async () => ({ root: sheet, truncated: false }),
    );
    // The shallow parent must positively account for all direct children.
    assert.equal((await api.page(7)).truncated, true);
    const scoped = pages(
        async (options) =>
            options.maxDepth === 1
                ? { ...window([sheet]), window: { ...window([sheet]).window, childCount: 1 } }
                : window([], true),
        async () => {},
        async () => ({ root: sheet, truncated: false }),
    );
    assert.equal((await scoped.page(7)).controls[0].name, "Use fixture");
}

{
    const api = pages(
        async () => window([press("Save", "save")]),
        async () => {},
    );
    const windows = await api.pages([7, { windowId: 7 }]);
    assert.equal(windows.length, 1);
}
{
    let count = 0;
    const api = pages(
        async () =>
            window(
                count
                    ? [node("AXStaticText", { value: "Review Robin" }), press("Confirm", "submit")]
                    : [press("Review", "review")],
            ),
        async () => {
            count++;
        },
    );
    const r = await api.act(7, [
        { press: "Review", expect: ["Review Robin", "Expected room"] },
        { press: "Confirm" },
    ]);
    assert.equal(r.status, "timedOut");
    assert.equal(count, 1);
}
{
    const picker = (title, target) =>
        node("AXPopUpButton", { title, target, actions: ["AXPress"], value: "Choose" });
    const item = (title, target) => node("AXMenuItem", { title, target, actions: ["AXPick"] });
    const north = picker("North", "north"),
        south = picker("South", "south");
    north.children = [node("AXMenu", { children: [item("Same", "north-option")] })];
    const dispatched = [];
    const api = pages(
        async () => window([north, south]),
        async (o) => {
            dispatched.push(o.target);
            if (o.target === "south")
                south.children = [
                    node("AXMenu", { children: [item("Same", "south-option"), item("Other", "other")] }),
                ];
            if (o.target === "south-option") {
                south.value = "Same";
                south.children = [];
            }
        },
    );
    assert.deepEqual(
        (await api.page(7)).controls.map((c) => c.name),
        ["North", "South"],
    );
    assert.deepEqual((await api.options(7, "South")).options, ["Same", "Other"]);
    assert.equal(
        (await api.act(7, [{ select: { South: "Same" } }, { select: { South: "Same" } }])).status,
        "done",
    );
    assert.deepEqual(dispatched, ["south", "south-option"]);
    north.children[0].children.push(item("Same", "other-id"));
    assert.equal((await api.act(7, [{ select: { North: "Same" } }])).status, "blocked");
    assert.deepEqual(dispatched, ["south", "south-option"]);
}
{
    const picker = node("AXPopUpButton", {
        title: "Category",
        target: "picker",
        value: "First",
        actions: ["AXPress"],
    });
    const log = [];
    const api = pages(
        async () => window([picker]),
        async (command) => {
            log.push(command.action);
            picker.children =
                command.action === "AXPress"
                    ? [
                          node("AXMenu", {
                              target: "attached",
                              actions: ["AXCancel"],
                              children: [
                                  node("AXMenuItem", { title: "First", actions: ["AXPress"] }),
                                  node("AXMenuItem", {
                                      title: "Second",
                                      actions: ["AXPress"],
                                      enabled: false,
                                  }),
                              ],
                          }),
                      ]
                    : [];
        },
    );
    const result = await api.options(7, "Category");
    assert.deepEqual(result, {
        status: "ready",
        options: ["First", { name: "Second", disabled: true }],
    });
    assert.deepEqual(log, ["AXPress", "AXCancel"]);
}
{
    const raised = [];
    const api = pages(
        async ({ windowId }) => {
            const readable = windowId === 7 || raised.includes(windowId);
            const tree = window(readable ? [node("AXStaticText", { value: "Notice " + windowId })] : []);
            Object.assign(tree.window, { target: windowId, actions: ["AXRaise"] });
            return tree;
        },
        async ({ target, action }) => {
            assert.equal(action, "AXRaise");
            raised.push(target);
            throw Error("AX error after raising");
        },
    );
    const background = await api.page(8);
    assert.equal(background.revealAvailable, true);
    assert.deepEqual(raised, []);
    await assert.rejects(api.page(8, { reveal: "yes" }));
    assert.deepEqual(
        (await api.pages([7, 8], { reveal: true })).map((p) => p.text),
        ["Notice 7", "Notice 8"],
    );
    const observed = await api.act(9, [], { reveal: true });
    assert.equal(observed.sent, 0);
    assert.equal(observed.page.text, "Notice 9");
    assert.deepEqual(raised, [8, 9]);
}
// WebKit exposes native menus as siblings of the web document. Only a menu
// newly opened over this field and showing its current selection may be used.
for (const scenario of ["anchored", "preexisting", "displaced", "two", "wrong selected"]) {
    const popup = node("AXPopUpButton", {
        title: "Delivery",
        value: "Standard",
        actions: ["AXPress"],
        position: { x: 40, y: 40 },
        size: { width: 80, height: 20 },
        target: "field",
    });
    const option = (title, y) =>
        node("AXMenuItem", {
            title,
            actions: ["AXPick"],
            target: title,
            position: { x: 40, y },
            size: { width: 120, height: 20 },
        });
    const menu = node("AXMenu", {
        target: "choices",
        actions: ["AXCancel"],
        children: [
            option(
                scenario === "wrong selected" ? "Other" : "Standard",
                scenario === "displaced" ? 70 : 40,
            ),
            option("Express", 60),
        ],
    });
    let visible = scenario === "preexisting";
    const log = [];
    const api = pages(
        async () =>
            window([
                node("AXWebArea", { children: [popup] }),
                ...(visible ? (scenario === "two" ? [menu, menu] : [menu]) : []),
            ]),
        async (cmd) => {
            log.push(cmd.target);
            if (cmd.target === "field") visible = true;
            if (cmd.target === "Express") {
                popup.value = "Express";
                visible = false;
            }
        },
    );
    const result = await api.act(7, [{ select: { Delivery: "Express" } }]);
    assert.equal(result.status, scenario === "anchored" ? "done" : "blocked", scenario);
    assert.deepEqual(
        log,
        scenario === "anchored" ? ["field", "Express"] : scenario === "preexisting" ? [] : ["field"],
        scenario,
    );
}
{
    let open = true;
    const path = "/Work/brief";
    const row = node("AXRow", {
        children: [
            node("AXTextField", { filename: "brief", filePath: path, target: "file", actions: ["AXOpen"] }),
        ],
    });
    const sheet = node("AXSheet", {
        identifier: "open-panel",
        children: [
            node("AXOutline", { children: [row] }),
            node("AXButton", { identifier: "OKButton", target: "confirm", actions: ["AXPress"] }),
        ],
    });
    const api = pages(
        async () => window(open ? [sheet] : []),
        async (cmd) => {
            assert.deepEqual(cmd, {
                target: "file",
                action: "AXOpen",
                expectedFilePath: path,
                openPanelButton: "confirm",
            });
            open = false;
            return { result: { nativeError: "error after closing" } };
        },
    );
    assert.equal((await api.chooseFile(7, path)).status, "chosen");
}
console.log("Document, group, OCR fallback, dispatch and file-panel contracts passed.");
