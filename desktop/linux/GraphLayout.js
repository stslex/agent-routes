.pragma library

// Coordinates in the catalog are unscaled top-lefts of 136 × 56 cards.
// Preserve manual positions and reserve their space in partially saved graphs.
function fits(point, occupied) {
    return !occupied.some(p => Math.abs(point[0] - p[0]) < 152 && Math.abs(point[1] - p[1]) < 72);
}

function vertical(nodes) {
    const ids = new Set(nodes.map(n => n.id));
    const parents = nodes.map(n => (n.requires || []).filter(k => ids.has(k)));
    if (parents.every(row => !row.length))
        return nodes.map((_, i) => [17, 12 + i * 86]);

    let pending = nodes.map((_, i) => i);
    const levels = [], placed = new Set();
    while (pending.length) {
        const ready = pending.filter(i => parents[i].every(k => placed.has(k)));
        // A cyclic draft must still open so its links can be repaired.
        if (!ready.length) ready.push(pending[0]);
        levels.push(ready);
        ready.forEach(i => placed.add(nodes[i].id));
        pending = pending.filter(i => !ready.includes(i));
    }
    const width = Math.max(...levels.map(row => row.length));
    const result = [];
    levels.forEach((row, y) => row.forEach((i, x) => {
        result[i] = [17 + (width - row.length) * 86 + x * 172, 12 + y * 104];
    }));
    return result;
}

function positions(nodes, layout) {
    // A duplicated ID in an unfinished draft cannot own the same saved
    // position twice. Auto-place later occurrences so both can be edited.
    const seen = new Set();
    const savedPoints = nodes.map(n => {
        if (seen.has(n.id)) return null;
        seen.add(n.id);
        return layout[n.id];
    });
    const used = savedPoints.filter(p => p?.length === 2);
    if (used.length === nodes.length)
        return used;
    return vertical(nodes).map((p, i) => {
        const saved = savedPoints[i];
        if (saved?.length === 2)
            return saved;
        while (!fits(p, used)) p[0] += 172;
        used.push(p);
        return p;
    });
}

function serialize(nodes, positions) {
    const layout = {};
    nodes.forEach((n,i) => { if (!Object.prototype.hasOwnProperty.call(layout, n.id)) layout[n.id] = positions[i]; });
    return layout;
}

// An edge stores only an ID. Never guess which of two cards it belongs to.
function uniqueIndices(nodes) {
    const indices = new Map();
    const seen = new Set();
    nodes.forEach((n, i) => {
        if (n.id && !seen.has(n.id))
            indices.set(n.id, i);
        else
            indices.delete(n.id);
        seen.add(n.id);
    });
    return indices;
}

// Work in a local coordinate system where the main axis always points along
// the connection. The painter and the removal button use the same path.
function connections(nodes, points, indices) {
    const edges = [];
    nodes.forEach((node, to) => {
        const parents = [...new Set((node.requires || []).map(k => indices.get(k)))]
            .filter(i => i !== undefined && i !== to)
            .sort((a, b) => points[a][0] - points[b][0] || a - b);
        parents.forEach((from, i) => {
            const slot = (2 * i + 1) / parents.length - 1;
            const a = points[from], b = points[to];
            const dx = Math.abs(b[0] - a[0]), dy = Math.abs(b[1] - a[1]);
            const horizontal = dx >= 136 && (dx >= 2 * dy || dy < 70);
            const main = horizontal ? 0 : 1, cross = 1 - main;
            const length = horizontal ? 136 : 56, breadth = horizontal ? 56 : 136;
            const sign = a[main] <= b[main] ? 1 : -1;
            const start = a[main] + (sign > 0 ? length : 0);
            const end = b[main] + (sign < 0 ? length : 0) - sign * (!horizontal && sign < 0 ? 11 : 3);
            const x = a[cross] + breadth / 2;
            const tip = b[cross] + breadth / 2 + slot * (horizontal ? 16 : 44);
            const mid = (start + end) / 2;
            const between = points.filter(p => (p[main] - a[main]) * sign > length
                && (b[main] - p[main]) * sign > length);
            let lane = null;
            if (between.some(p => {
                const t = (p[main] - a[main]) / (b[main] - a[main]);
                return Math.abs(p[cross] - a[cross] - t * (b[cross] - a[cross])) < breadth / 2 + 8;
            })) {
                const left = Math.min(...between.map(p => p[cross])) - 24;
                const right = Math.max(...between.map(p => p[cross])) + breadth + 24;
                lane = Math.abs(x + tip - 2 * left) < Math.abs(x + tip - 2 * right) ? left : right;
            }
            const center = lane ?? (x + tip) / 2;
            edges.push({from, to, horizontal, sign, x, start, tip, end, mid, lane,
                        handle: horizontal ? [mid, center] : [center, mid]});
        });
    });
    return edges;
}

function portableLayout(nodes, layout, points) {
    const dx = -Math.min(0, ...points.map(p => p[0]));
    const dy = -Math.min(0, ...points.map(p => p[1]));
    if (!dx && !dy) return layout;
    return serialize(nodes, points.map(p => [p[0] + dx, p[1] + dy]));
}

function descendants(nodes, target) {
    const children = new Map();
    for (const node of nodes) {
        for (const parent of node.requires || []) {
            if (!children.has(parent)) children.set(parent, []);
            children.get(parent).push(node.id);
        }
    }
    const pending = [target], seen = new Set();
    while (pending.length) {
        const id = pending.pop();
        if (seen.has(id)) continue;
        seen.add(id);
        pending.push(...(children.get(id) || []));
    }
    return seen;
}

function drawEdges(c, edges, selection, accent, ink, factor, dx, dy) {
    for (const edge of edges) {
        c.save();
        if (edge.horizontal)
            c.setTransform(0, factor, factor, 0, dx, dy);
        const active = edge.from === selection || edge.to === selection;
        c.strokeStyle = active ? accent : Qt.alpha(ink, 0.8);
        c.lineWidth = (active ? 2 : 1.4) / Math.max(0.35, factor);
        c.beginPath();
        c.moveTo(edge.x, edge.start);
        if (edge.lane === null) {
            c.bezierCurveTo(edge.x, edge.mid, edge.tip, edge.mid, edge.tip, edge.end);
        } else {
            const bend = edge.sign * Math.min(38, Math.abs(edge.end - edge.start) / 3);
            c.bezierCurveTo(edge.x, edge.start + bend * 0.7, edge.lane, edge.start + bend * 0.3,
                            edge.lane, edge.start + bend);
            c.lineTo(edge.lane, edge.end - bend);
            c.bezierCurveTo(edge.lane, edge.end - bend * 0.3, edge.tip, edge.end - bend * 0.7,
                            edge.tip, edge.end);
        }
        const size = Math.max(5 / Math.max(0.35, factor), 6);
        c.moveTo(edge.tip - size * 0.6, edge.end - size * edge.sign);
        c.lineTo(edge.tip, edge.end);
        c.lineTo(edge.tip + size * 0.6, edge.end - size * edge.sign);
        c.stroke();
        c.restore();
    }
}
