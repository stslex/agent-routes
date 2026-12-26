.pragma library

// Paths and group names in the catalog are literal. Track new input per
// field so that undo, reordering and choosing a variant keep untouched
// values byte-for-byte, even if another field has exactly the same text.
function text(value) {
    return value?.input ?? value ?? "";
}

function edit(previous, input) {
    const original = typeof previous === "string" ? previous : previous?.original ?? null;
    return input === original ? original : {original, input};
}

function paths(values) {
    return values.filter(p => typeof p === "string" || p.input.trim())
                 .map(p => typeof p === "string" ? p : p.input.trim());
}

function participants(people) {
    return people.map(p => p.group?.input === undefined ? p
        : Object.assign({}, p, {group: p.group.input.trim() || null}));
}

// Mirror the catalog's reference update in open editors. Change only typed
// references, never a step ID, path or free text that happens to match.
function retarget(entry, group, oldKey, newKey) {
    function updateRow(row) {
        if (group === "targets" && row.participants?.some(p => p.integration === oldKey))
            return Object.assign({}, row, {participants: row.participants.map(p =>
                p.integration === oldKey ? Object.assign({}, p, {integration: newKey}) : p)});
        if (group === "routes" && row.routes?.includes(oldKey))
            return Object.assign({}, row, {routes: row.routes.map(k => k === oldKey ? newKey : k)});
        return row;
    }
    function updateGraph(graph) {
        return graph.nodes ? Object.assign({}, graph, {nodes: graph.nodes.map(updateRow)}) : graph;
    }
    if (!entry.graph)
        return updateRow(entry);
    const updated = Object.assign({}, entry, {graph: updateGraph(entry.graph)});
    if (entry.variants)
        updated.variants = entry.variants.map(updateGraph);
    return updated;
}
