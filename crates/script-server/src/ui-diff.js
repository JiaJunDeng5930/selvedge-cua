// Align the ordered observations by their full displayed attributes. Native
// target IDs belong to a read and cannot serve as cross-read identities.
(decide => (before, after) => {
    function signature({target, actions, ...fields}) {
        if (actions) fields.actions = [...actions].sort();
        return JSON.stringify(fields);
    }
    const a = before.map(signature), b = after.map(signature);
    const width = b.length + 1;
    const lengths = new Uint16Array((a.length + 1) * width);
    for (let i = a.length - 1; i >= 0; i--) {
        for (let j = b.length - 1; j >= 0; j--) {
            const n = i * width + j;
            lengths[n] = a[i] === b[j] ? 1 + lengths[n + width + 1]
                : Math.max(lengths[n + width], lengths[n + 1]);
        }
    }
    const edits = [];
    let i = 0, j = 0;
    for (;;) {
        const step = decide(i < a.length, j < b.length, a[i] === b[j],
            lengths[(i + 1) * width + j] >= lengths[i * width + j + 1]);
        switch (step) {
        case "end": return edits;
        case "keep": i++; j++; break;
        case "before": edits.push([step, i++]); break;
        case "after": edits.push([step, j++]); break;
        }
    }
})
