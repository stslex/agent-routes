var cardWidth = 216
var cardHeight = 108
var stub = 16
var maxCoordinate = 32768 // process.MAX_LAYOUT_COORDINATE

// Only topology and saved coordinates cross the native bridge. In Qt, keep
// the port data in memory to update incident edges while dragging.
function layout(nodes, overrides, horizontal) {
    const edges = []
    for (const n of nodes) {
        for (const from of n.requires) edges.push({from, to: n.id})
    }
    return build(nodes, edges, overrides, horizontal)
}

function nativeLayout(nodes, overrides, horizontal) {
    const scene = layout(nodes, overrides, horizontal)
    const b = scene.bounds
    return JSON.stringify({ positions: scene.positions, links: scene.links,
        card: [cardWidth, cardHeight], maxCoordinate, bounds: [[b.x, b.y], [b.width, b.height]] })
}

// Collapse strongly connected components so a draft cycle occupies one level.
function levels(nodes, outgoing, incoming) {
    const discovery = Object.create(null), low = Object.create(null)
    const component = Object.create(null), onStack = Object.create(null)
    const stack = [], groups = []
    let next = 0

    function visit(key) {
        discovery[key] = low[key] = next++
        stack.push(key)
        onStack[key] = true
        for (const to of outgoing[key]) {
            if (discovery[to] === undefined) {
                visit(to)
                low[key] = Math.min(low[key], low[to])
            } else if (onStack[to]) {
                low[key] = Math.min(low[key], discovery[to])
            }
        }
        if (low[key] !== discovery[key]) return
        const group = []
        let member
        do {
            member = stack.pop()
            onStack[member] = false
            component[member] = groups.length
            group.push(member)
        } while (member !== key)
        groups.push(group)
    }

    for (const node of nodes) {
        if (discovery[node.id] === undefined) visit(node.id)
    }

    // Tarjan emits components in reverse topological order.
    const depths = []
    for (let i = groups.length - 1; i >= 0; --i) {
        let depth = 0
        for (const key of groups[i]) {
            for (const from of incoming[key]) {
                const prior = component[from]
                if (prior !== i) depth = Math.max(depth, depths[prior] + 1)
            }
        }
        depths[i] = depth
    }

    const rows = [], byId = Object.create(null)
    for (const node of nodes) {
        const depth = depths[component[node.id]]
        if (!rows[depth]) rows[depth] = []
        rows[depth].push(node.id)
        byId[node.id] = depth
    }
    // Order siblings by their parents' center. Equal scores keep document
    // order. Ignore back edges within a cyclic draft.
    const offsets = Object.create(null)
    for (const row of rows) {
        const scores = Object.create(null)
        for (const key of row) {
            const parents = incoming[key].filter(id => byId[id] < byId[key])
            scores[key] = parents.reduce((sum, id) => sum + offsets[id], 0) / Math.max(1, parents.length)
        }
        row.sort((a, b) => scores[a] - scores[b])
        row.forEach((key, i) => offsets[key] = i - (row.length - 1) / 2)
    }
    return { rows, byId }
}

// Editing dependencies can move an automatic slot on top of a pinned card.
// Find the closest free slot on this level first, leaving room for the ports.
function freeSlot(auto, occupied, crossSize, depthSize) {
    const spacing = [crossSize + stub * 2, depthSize + stub * 2]
    for (const axis of [0, 1]) {
        const other = 1 - axis, gap = spacing[axis]
        const neighbors = occupied.filter(p => Math.abs(auto[other] - p[other]) < spacing[other])
            .map(p => p[axis]).sort((a, b) => a - b)
        const start = auto[axis]
        let low = start, high = start
        for (const value of neighbors) {
            if (Math.abs(high - value) < gap) high = value + gap
        }
        for (let i = neighbors.length - 1; i >= 0; --i) {
            if (Math.abs(low - neighbors[i]) < gap) low = neighbors[i] - gap
        }
        if (low < 0 && high > maxCoordinate) continue
        const point = auto.slice()
        point[axis] = low >= 0 && (high > maxCoordinate || start - low < high - start) ? low : high
        return point
    }
    return auto
}

// Work in cross-axis/depth coordinates, then transpose for horizontal flow.
function build(nodes, edges, overrides, horizontal) {
    const outgoing = Object.create(null), incoming = Object.create(null)
    const slots = Object.create(null), positions = Object.create(null)
    const ports = Object.create(null), links = []
    let obstacles = []
    const crossSize = horizontal ? cardHeight : cardWidth
    const depthSize = horizontal ? cardWidth : cardHeight
    const crossGap = horizontal ? 52 : 56
    const depthGap = horizontal ? 56 : 52

    for (const node of nodes) {
        outgoing[node.id] = []
        incoming[node.id] = []
    }
    for (const edge of edges) {
        if (!outgoing[edge.from] || !incoming[edge.to]) continue
        outgoing[edge.from].push(edge.to)
        incoming[edge.to].push(edge.from)
        links.push({ from: edge.from, to: edge.to })
    }

    const ranked = levels(nodes, outgoing, incoming)
    const stride = crossSize + crossGap
    const columns = ranked.rows.reduce((max, row) => Math.max(max, row.length), 0)
    let left = Infinity, right = -Infinity, top = Infinity, bottom = -Infinity
    const pinned = Object.create(null), occupied = []
    for (const node of nodes) {
        const saved = overrides[node.id]
        if (Array.isArray(saved) && saved.length === 2 && saved.every(Number.isFinite)) {
            pinned[node.id] = horizontal ? [saved[1], saved[0]] : saved
            occupied.push(pinned[node.id])
        }
    }
    const hasOverrides = occupied.length > 0
    for (let i = 0; i < ranked.rows.length; ++i) {
        const row = ranked.rows[i]
        const start = 32 + (columns - row.length) * stride / 2
        for (let j = 0; j < row.length; ++j) {
            const key = row[j]
            const auto = [start + j * stride, 32 + i * (depthSize + depthGap)]
            const point = pinned[key] || (hasOverrides ? freeSlot(auto, occupied, crossSize, depthSize) : auto)
            if (hasOverrides && !pinned[key]) occupied.push(point)
            positions[key] = horizontal ? [point[1], point[0]] : point
            slots[key] = point[0] + crossSize / 2
            ports[key] = { x: point[0] + crossSize / 2, input: point[1],
                output: point[1] + depthSize, enter: stub, leave: stub }
            left = Math.min(left, point[0])
            right = Math.max(right, point[0] + crossSize)
            top = Math.min(top, point[1])
            bottom = Math.max(bottom, point[1] + depthSize)
            obstacles.push({ key, left: point[0] - 3, right: point[0] + crossSize + 3,
                top: point[1] - 3, bottom: point[1] + depthSize + 3 })
        }
    }

    if (!nodes.length) {
        return { positions, links, ports, obstacles, horizontal, crossSize, depthSize,
            left: 0, right: 0, bounds: { x: 0, y: 0, width: 0, height: 0 } }
    }

    let exact = obstacles
    if (hasOverrides) {
        // A card can be dragged close enough to leave less room than a normal port stub.
        exact = obstacles.map(r => ({ key: r.key, left: r.left + 3, right: r.right - 3,
            top: r.top + 3, bottom: r.bottom - 3 }))
        let compact = false
        for (const [key, p] of Object.entries(ports)) {
            for (const r of exact) {
                if (r.key === key || p.x <= r.left || p.x >= r.right) continue
                if (r.top >= p.output) p.leave = Math.min(p.leave, (r.top - p.output) / 2)
                if (r.bottom <= p.input) p.enter = Math.min(p.enter, (p.input - r.bottom) / 2)
            }
            compact = compact || p.leave < stub || p.enter < stub
        }
        if (compact) obstacles = exact
    }

    // Reuse a lane when its interval is clear. Long and back edges use exterior lanes
    // and enter/leave through the same inter-level gaps as adjacent edges.
    const gaps = Object.create(null), sides = [[], []]
    function gapTrack(gap, start, end) {
        if (!gaps[gap]) gaps[gap] = []
        return { gap, lane: takeLane(gaps[gap], start, end) }
    }
    function trackDepth(track) {
        return 32 + track.gap * (depthSize + depthGap) + depthSize + stub
            + (depthGap - 2 * stub) * (track.lane + 1) / (gaps[track.gap].length + 1)
    }

    const center = 32 + (columns * stride - crossGap) / 2
    for (const link of links) {
        const from = ranked.byId[link.from], to = ranked.byId[link.to]
        const a = slots[link.from], b = slots[link.to]
        link.adjacent = to === from + 1
        if (link.adjacent) {
            link.exit = gapTrack(from, a, b)
        } else {
            const side = a + b <= 2 * center ? 0 : 1
            const lane = takeLane(sides[side], from, to - 1)
            link.side = side === 0 ? left - 18 - 8 * lane : right + 18 + 8 * lane
            link.exit = gapTrack(from, a, link.side)
            link.entry = gapTrack(to - 1, b, link.side)
        }
    }

    let minCross = left, maxCross = right, minDepth = top, maxDepth = bottom
    let grid, exactGrid
    for (const link of links) {
        const from = ports[link.from], to = ports[link.to]
        const a = [from.x, from.output + from.leave], b = [to.x, to.input - to.enter]
        const exit = trackDepth(link.exit)
        let middle = link.adjacent ? [a, [a[0], exit], [b[0], exit], b]
            : [a, [a[0], exit], [link.side, exit],
               [link.side, trackDepth(link.entry)], [b[0], trackDepth(link.entry)], b]
        if (hasOverrides && !clearPath(middle, obstacles, "")) {
            middle = simpleRoute(a, b, left, right, obstacles, "")
            if (!middle) {
                if (!grid) grid = routingGrid(obstacles, ports)
                middle = gridRoute(grid, a, b)
            }
            // Padding can close a narrow gap around a port. Retry without it
            // before treating the endpoint as covered by a manual overlap.
            if (!middle && obstacles !== exact) {
                middle = simpleRoute(a, b, left, right, exact, "")
                if (!middle) {
                    if (!exactGrid) exactGrid = routingGrid(exact, ports)
                    middle = gridRoute(exactGrid, a, b)
                }
            }
            if (!middle) {
                // A manual overlap can bury a port. Avoid every other card.
                const covers = (r, p) => r.left < p[0] && p[0] < r.right && r.top < p[1] && p[1] < r.bottom
                const free = exact.filter(r => !covers(r, a) && !covers(r, b))
                middle = gridRoute(routingGrid(free, ports), a, b)
                if (!middle) {
                    // There is no open corridor. Do not draw a false connection through a card.
                    link.shape = { points: [], curve: [], arrow: [] }
                    continue
                }
            }
        }
        const points = [[from.x, from.output]].concat(middle, [[to.x, to.input]])
        for (const p of points) {
            minCross = Math.min(minCross, p[0])
            maxCross = Math.max(maxCross, p[0])
            minDepth = Math.min(minDepth, p[1])
            maxDepth = Math.max(maxDepth, p[1])
        }
        link.shape = shape(points, horizontal, to.enter, obstacles)
        delete link.exit
        delete link.entry
    }

    const margin = 20
    const bounds = horizontal
        ? { x: minDepth - margin, y: minCross - margin,
            width: maxDepth - minDepth + 2 * margin, height: maxCross - minCross + 2 * margin }
        : { x: minCross - margin, y: minDepth - margin,
            width: maxCross - minCross + 2 * margin, height: maxDepth - minDepth + 2 * margin }
    return { positions, links, ports, obstacles, horizontal, crossSize, depthSize, left, right, bounds }
}

function takeLane(lanes, start, end) {
    const low = Math.min(start, end), high = Math.max(start, end)
    let i = 0
    while (i < lanes.length && lanes[i].some(span => low <= span[1] && high >= span[0])) ++i
    if (!lanes[i]) lanes[i] = []
    lanes[i].push([low, high])
    return i
}

function clearPath(points, obstacles, ignored) {
    for (let i = 1; i < points.length; ++i) {
        const a = points[i - 1], b = points[i]
        for (const r of obstacles) {
            if (r.key === ignored) continue
            if (a[0] === b[0]) {
                if (a[0] > r.left && a[0] < r.right
                        && Math.min(a[1], b[1]) < r.bottom && Math.max(a[1], b[1]) > r.top)
                    return false
            } else if (a[1] > r.top && a[1] < r.bottom
                    && Math.min(a[0], b[0]) < r.right && Math.max(a[0], b[0]) > r.left) {
                return false
            }
        }
    }
    return true
}

function exteriorRoute(a, b, left, right) {
    const side = a[0] + b[0] <= left + right ? left - 18 : right + 18
    return [a, [side, a[1]], [side, b[1]], b]
}

function simpleRoute(a, b, left, right, obstacles, ignored) {
    if (b[1] >= a[1]) {
        const y = (a[1] + b[1]) / 2
        const direct = [a, [a[0], y], [b[0], y], b]
        if (clearPath(direct, obstacles, ignored)) return direct
    }
    const outer = exteriorRoute(a, b, left, right)
    if (clearPath(outer, obstacles, ignored)) return outer
    const side = outer[1][0] < left ? right + 18 : left - 18
    const other = [a, [side, a[1]], [side, b[1]], b]
    return clearPath(other, obstacles, ignored) ? other : null
}

// Manual cards can block both exterior corridors. Build a shared rectilinear
// search grid from clearance boundaries and port stubs only when needed.
function routingGrid(obstacles, ports) {
    const xs = new Set(), ys = new Set()
    for (const r of obstacles) {
        xs.add(r.left)
        xs.add(r.right)
        ys.add(r.top)
        ys.add(r.bottom)
    }
    for (const p of Object.values(ports)) {
        xs.add(p.x)
        ys.add(p.input - p.enter)
        ys.add(p.output + p.leave)
    }
    const x = Array.from(xs).sort((a, b) => a - b)
    const y = Array.from(ys).sort((a, b) => a - b)
    const ix = new Map(x.map((v, i) => [v, i]))
    const iy = new Map(y.map((v, i) => [v, i]))
    const cols = x.length, size = cols * y.length
    const blocked = new Uint8Array(size)
    for (const r of obstacles) {
        const l = ix.get(r.left), h = ix.get(r.right)
        const t = iy.get(r.top), b = iy.get(r.bottom)
        for (let row = t; row <= b; ++row) {
            for (let col = l; col <= h; ++col) {
                if (col < h && row > t && row < b) blocked[row * cols + col] |= 1
                if (col > l && col < h && row < b) blocked[row * cols + col] |= 2
            }
        }
    }
    return { x, y, ix, iy, cols, size, blocked,
        previous: new Int32Array(size), queue: new Int32Array(size) }
}

function gridRoute(grid, a, b) {
    const { x, y, ix, iy, cols, size, blocked, previous, queue } = grid
    const start = iy.get(a[1]) * cols + ix.get(a[0])
    const goal = iy.get(b[1]) * cols + ix.get(b[0])
    previous.fill(-1)
    previous[start] = start
    queue[0] = start
    let read = 0, write = 1
    function enqueue(next, prior) {
        if (previous[next] !== -1) return
        previous[next] = prior
        queue[write++] = next
    }
    while (read < write && previous[goal] === -1) {
        const at = queue[read++], column = at % cols
        if (column > 0 && !(blocked[at - 1] & 1)) enqueue(at - 1, at)
        if (column + 1 < cols && !(blocked[at] & 1)) enqueue(at + 1, at)
        if (at >= cols && !(blocked[at - cols] & 2)) enqueue(at - cols, at)
        if (at + cols < size && !(blocked[at] & 2)) enqueue(at + cols, at)
    }
    if (previous[goal] === -1) return null
    const result = []
    for (let at = goal; at !== start; at = previous[at])
        result.push([x[at % cols], y[Math.floor(at / cols)]])
    result.push(a)
    return result.reverse()
}

// Both renderers consume the same sampled quadratic bends. Keep the original
// waypoints for routing and never cut across a card inside a tight corner.
function rounded(points, obstacles, ignored, entry) {
    if (points.length < 3) return points
    const path = [points[0]]
    for (let i = 1; i < points.length - 1; ++i) {
        const [x, y] = points[i]
        const dx = points[i-1][0] - x, dy = points[i-1][1] - y
        const ex = points[i+1][0] - x, ey = points[i+1][1] - y
        // Spread the bend along wide branches while keeping the final
        // approach straight under the arrowhead. Interior bends share a span.
        const span = Math.min(72, Math.abs(dx || ex) / 2)
        const depth = Math.abs(dy || ey)
        const atInput = i === points.length - 2 && ey
        const rise = Math.min(24, atInput ? Math.max(0, depth - entry * .9375)
            : i === 1 && dy ? Math.max(depth / 2, depth - 9) : depth / 2)
        if (!span || !rise) {
            path.push(points[i])
            continue
        }
        let scale = 1
        for (const r of obstacles) {
            if (r.key === ignored) continue
            const left = dx + ex > 0 ? r.left - x : x - r.right
            const top = dy + ey > 0 ? r.top - y : y - r.bottom
            if (left + r.right - r.left <= 0 || top + r.bottom - r.top <= 0) continue
            // The curve lies inside the triangle between the two tangent points.
            scale = Math.min(scale, Math.max(0, left) / span + Math.max(0, top) / rise)
        }
        if (!scale) {
            path.push(points[i])
            continue
        }
        for (let j = 0; j <= 16; ++j) {
            const t = j / 16, a = scale * (1-t) * (1-t), b = scale * t * t
            path.push([x + span * (a * Math.sign(dx) + b * Math.sign(ex)),
                       y + rise * (a * Math.sign(dy) + b * Math.sign(ey))])
        }
    }
    path.push(points[points.length - 1])
    return path
}

function shape(points, horizontal, entry, obstacles, ignored) {
    const simplified = []
    for (const p of points) {
        const last = simplified[simplified.length - 1]
        if (last && last[0] === p[0] && last[1] === p[1]) continue
        const prior = simplified[simplified.length - 2]
        if (prior && ((prior[0] === last[0] && last[0] === p[0]
                && (last[1] - prior[1]) * (p[1] - last[1]) > 0)
            || (prior[1] === last[1] && last[1] === p[1]
                && (last[0] - prior[0]) * (p[0] - last[0]) > 0))) {
            simplified[simplified.length - 1] = p
        } else {
            simplified.push(p)
        }
    }
    const dest = points[points.length - 1]
    const width = Math.min(4.5, entry * .28), base = dest[1] - entry * .9375
    const arrow = width > 0 ? [[dest[0] - width, base], [dest[0], dest[1] - entry / 2],
        [dest[0] + width, base]] : []
    function project(p) {
        const x = horizontal ? p[1] : p[0], y = horizontal ? p[0] : p[1]
        return typeof Qt === "undefined" ? [x, y] : Qt.point(x, y)
    }
    return { points: simplified.map(project), curve: rounded(simplified, obstacles, ignored, entry).map(project),
        arrow: arrow.map(project) }
}

function movingShape(link, scene, key, position) {
    const cross = scene.horizontal ? position.y : position.x
    const depth = scene.horizontal ? position.x : position.y
    const moved = { x: cross + scene.crossSize / 2, input: depth, output: depth + scene.depthSize,
        enter: stub, leave: stub }
    const from = link.from === key ? moved : scene.ports[link.from]
    const to = link.to === key ? moved : scene.ports[link.to]
    const a = [from.x, from.output + from.leave], b = [to.x, to.input - to.enter]
    const left = Math.min(scene.left, cross), right = Math.max(scene.right, cross + scene.crossSize)
    const middle = simpleRoute(a, b, left, right, scene.obstacles, key)
        || exteriorRoute(a, b, left, right)
    return shape([[from.x, from.output]].concat(middle, [[to.x, to.input]]), scene.horizontal, to.enter, scene.obstacles, key)
}
