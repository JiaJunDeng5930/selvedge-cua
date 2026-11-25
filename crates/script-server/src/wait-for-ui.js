((readUI, now, delay, decide) => async function waitForUI(options, predicate) {
    const { timeoutMs = 2000, intervalMs = 100, ...readOptions } = options;
    if (typeof predicate !== "function") {
        throw new TypeError("waitForUI requires a synchronous predicate");
    }
    if (!Number.isInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > 30000) {
        throw new RangeError("waitForUI timeoutMs must be an integer from 1 to 30000");
    }
    if (!Number.isInteger(intervalMs) || intervalMs < 20 || intervalMs > 1000) {
        throw new RangeError("waitForUI intervalMs must be an integer from 20 to 1000");
    }

    const deadline = now() + timeoutMs;
    let ui = await readUI(readOptions);
    while (true) {
        let status = decide(false, now() >= deadline);
        if (status) return { status, ui };

        const matched = predicate(ui);
        if (typeof matched !== "boolean") {
            throw new TypeError("waitForUI predicate must return a boolean");
        }
        status = decide(matched, now() >= deadline);
        if (status) return { status, ui };

        await delay(Math.max(0, Math.min(intervalMs, deadline - now())));
        status = decide(false, now() >= deadline);
        if (status) return { status, ui };
        ui = await readUI(readOptions);
    }
})
