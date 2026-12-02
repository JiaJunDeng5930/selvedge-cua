// Navigate an observed NSOpenPanel under its owning window. Only an item
// with an exact file URL can be the final selection.
(readUI, resolve, perform, makeWait, choose) => {
    function flatten(root) {
        const nodes = [];
        function visit(node) {
            nodes.push(node);
            for (const child of node.children ?? []) visit(child);
        }
        if (root) visit(root);
        return nodes;
    }
    async function observe({ windowId }) {
        const tree = await readUI({
            windowId,
            maxDepth: 28,
            maxNodes: 500,
            fields: ["identifier", "title", "value", "enabled", "actions", "filename", "filePath"],
        });
        if (tree.windowInput?.status !== "ready" || !tree.window || tree.truncated)
            return { status: "incomplete" };
        const sheets = flatten(tree.window).filter((n) => n.role === "AXSheet" || n.role === "AXDialog");
        if (!sheets.length) return { status: "closed" };
        if (sheets.length !== 1 || sheets[0].identifier !== "open-panel") return { status: "anotherSheet" };
        const controls = flatten(sheets[0]);
        const where = controls.filter((n) => n.role === "AXPopUpButton" && n.identifier === "where popup");
        const popup = where.length === 1 ? where[0] : undefined;
        const buttons = controls.filter((n) => n.role === "AXButton" && n.identifier === "OKButton");
        const selectable = new Set();
        for (const table of controls.filter((n) => n.role === "AXOutline" || n.role === "AXTable")) {
            for (const row of (table.children ?? []).filter((n) => n.role === "AXRow"))
                for (const item of flatten(row))
                    if (item.filePath && item.filename) selectable.add(item.target);
        }
        return {
            status: "open",
            selectable,
            button: buttons.length === 1 ? buttons[0].target : undefined,
            entries: controls.filter((n) => n.filename && n.filePath),
            popup,
            ancestors: flatten(popup).filter(
                (n) => n.role === "AXMenuItem" && n.identifier === "retargetFromMenuItem:",
            ),
        };
    }
    const wait = makeWait(observe);
    function location(panel) {
        return JSON.stringify([
            panel.status,
            panel.popup?.value,
            panel.entries?.map((n) => n.filePath).sort(),
            panel.ancestors?.map((n) => n.title),
        ]);
    }
    function parent(path) {
        return path.slice(0, path.lastIndexOf("/")) || "/";
    }
    function within(path, directory) {
        return directory === "/" || path.startsWith(directory + "/");
    }
    function normalize(path) {
        if (
            typeof path !== "string" ||
            !path.startsWith("/") ||
            path
                .split("/")
                .slice(1)
                .some((part) => !part || part === "." || part === ".." || part.includes("\0"))
        )
            throw Error("Pass an absolute file path without trailing slash, . or .. components");
        return path.replace(/^\/(tmp|var|etc)\//, "/private/$1/");
    }
    return async function chooseFile(scope, absolutePath) {
        const path = normalize(absolutePath);
        const [windowId] = await resolve(scope, false);
        const seen = new Set(),
            dispatchErrors = [];
        let state = await observe({ windowId }),
            attempted = 0;
        function result(status, reason) {
            return {
                status,
                ...(reason ? { reason } : {}),
                attempted,
                ...(dispatchErrors.length ? { dispatchErrors } : {}),
            };
        }
        while (state.status === "open" && attempted < 24) {
            const before = location(state);
            if (seen.has(before)) return result("blocked", "directory did not advance");
            seen.add(before);
            const exact = state.entries.filter((n) => n.filePath === path);
            const folders = state.entries.filter((n) => within(path, n.filePath));
            let candidates = exact.length ? exact : folders;
            let action = "AXOpen";
            if (!candidates.length) {
                // The native Where menu exposes current directory, then its
                // parents, in order. Do not select a recent place by its title.
                const directories = new Set(state.entries.map((n) => parent(n.filePath)));
                if ([...directories].some((dir) => within(path, dir)))
                    return result("blocked", "requested child is not visible");
                if (!state.popup) return result("blocked", "directory menu unavailable");
                action = "AXPress";
                if (!state.ancestors.length) candidates = [state.popup];
                else if (state.ancestors.length > 1 && state.ancestors[0].title === state.popup.value)
                    candidates = [state.ancestors[1]];
                else return result("blocked", "directory ancestry unavailable");
            }
            const control = candidates[0];
            const decision = choose(
                true,
                candidates.length,
                control?.enabled !== false,
                control?.actions?.includes(action) === true,
                false,
            );
            if (decision !== "send") return result("blocked", decision);
            attempted++;
            try {
                const receipt = await perform({
                    target: control.target,
                    action,
                    ...(action === "AXOpen" ? { expectedFilePath: control.filePath } : {}),
                    ...(action === "AXOpen" && state.button && state.selectable.has(control.target)
                        ? { openPanelButton: state.button }
                        : {}),
                });
                if (receipt?.result?.nativeError) dispatchErrors.push(receipt.result.nativeError);
            } catch (error) {
                if (action === "AXOpen") return result("blocked", String(error));
                dispatchErrors.push(String(error));
            }
            // AppKit can return an AX error after opening the item.
            // Only a new panel observation can authorize the next step.
            const showingAncestry = control === state.popup;
            const oldDirectories = new Set(state.entries.map((n) => parent(n.filePath)));
            const destination =
                action === "AXOpen"
                    ? control.filePath
                    : oldDirectories.size === 1
                      ? parent([...oldDirectories][0])
                      : undefined;
            const observed = await wait({ windowId, timeoutMs: 4500, intervalMs: 80 }, (next) => {
                if (exact.length) return next.status === "closed";
                if (next.status !== "open") return false;
                if (showingAncestry)
                    return next.ancestors.length > 1 && next.ancestors[0].title === state.popup.value;
                // AppKit can update the Where title, its attached menu and the
                // table in different turns. Wait for the destination rows.
                if (next.ancestors.length) return false;
                if (destination) return next.entries.some((n) => parent(n.filePath) === destination);
                return next.popup?.value === control.title && location(next) !== before;
            });
            state = observed.ui;
            if (observed.status !== "matched") return result("unconfirmed", "no observed change");
            if (exact.length) return result("chosen");
        }
        return result("blocked", state.status === "open" ? "directory traversal limit" : state.status);
    };
};
