// Position is sampled before native dispatch. The host owns time and button
// state during dispatch, so callbacks cannot interrupt or alter a drag.
((dispatch, offsets) => async function pointer(options) {
    const { windowId, position, durationMs = 0, intervalMs = 16, buttons = [], hold = false, operation } = options;
    if (options.path !== undefined) {
        const path = options.path;
        if (position !== undefined || options.intervalMs !== undefined)
            throw new TypeError("Use either an explicit path or a sampled position function");
        if (!Array.isArray(path) || path.length < 1 || path.length > 1024)
            throw new RangeError("path requires 1–1024 [x,y] vertices");
        const duration = options.durationMs ?? 16 * (path.length - 1);
        if (!Number.isFinite(duration) || duration < 0 || duration > 30000 || (path.length === 1 && duration !== 0))
            throw new RangeError("Invalid path duration; use two vertices for a timed stroke");
        const samples = path.map((point, index) => {
            if (!Array.isArray(point) || point.length !== 2 || !point.every(Number.isFinite))
                throw new TypeError("Each path vertex must be a finite [x,y] pair");
            return {atMs: path.length === 1 ? 0 : index * duration / (path.length - 1),
                x: point[0], y: point[1]};
        });
        return dispatch({windowId, samples, buttons, hold, operation});
    }
    if (position === undefined && durationMs !== 0) {
        throw new TypeError("pointer position is required when durationMs is positive");
    }
    if (position !== undefined && typeof position !== "function") {
        throw new TypeError("pointer position must be a function");
    }

    const samples = [];
    const sample = (atMs) => {
        const { x, y } = position(atMs);
        if (!Number.isFinite(x) || !Number.isFinite(y)) {
            throw new TypeError("pointer position must return finite x and y coordinates");
        }
        samples.push({ atMs, x, y });
    };
    if (position !== undefined) {
        for (const atMs of offsets(durationMs, intervalMs)) {
            sample(atMs);
        }
    }
    return dispatch({ windowId, samples, buttons, hold, operation });
})
