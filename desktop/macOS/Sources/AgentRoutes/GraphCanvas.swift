import SwiftUI
import SlexUi

struct GraphCanvas: View {
    @Environment(Panel.self) var p
    @Environment(\.slexMotion) private var motion
    @Environment(\.isEnabled) private var enabled
    @ObservedObject var editor: EditorSession
    @Binding var current: Int
    @State private var drag: Drag?
    @State private var offset = CGSize.zero
    @State private var zoom: CGFloat?
    @State private var pinnedInset: CGSize?
    @State private var hover: Int?

    // Keep draft coordinates signed so the area above and left stays usable.
    static func position(_ origin: CGPoint, by translation: CGSize) -> CGPoint {
        CGPoint(x: origin.x + translation.width, y: origin.y + translation.height)
    }

    static func coordinates(_ origin: CGPoint, by translation: CGSize) -> Doc {
        let end = position(origin, by: translation)
        return .array([.number(Int(end.x.rounded()) - 68), .number(Int(end.y.rounded()) - 28)])
    }

    static func origin(_ i: Int, coords: Doc) -> CGPoint {
        coords.list.count == 2 ? CGPoint(x: coords[0].int + 68, y: coords[1].int + 28)
                               : CGPoint(x: 85, y: 40 + i * 86)
    }

    // Longest prerequisite path determines the row. Ordering within a row is
    // stable even for out-of-order imports, missing references and cycles.
    static func vertical(_ nodes: [Doc]) -> [CGPoint] {
        let ids = Set(nodes.map { $0["id"].str })
        let parents = nodes.map { Set($0["requires"].list.map(\.str)).intersection(ids) }
        if parents.allSatisfy(\.isEmpty) { return nodes.indices.map { origin($0, coords: .null) } }
        var pending = Array(nodes.indices)
        var placed = Set<String>()
        var levels: [[Int]] = []
        while !pending.isEmpty {
            let ready = pending.filter { parents[$0].isSubset(of: placed) }
            let row = ready.isEmpty ? [pending[0]] : ready
            levels.append(row)
            placed.formUnion(row.map { nodes[$0]["id"].str })
            let done = Set(row)
            pending.removeAll { done.contains($0) }
        }
        let width = levels.map(\.count).max() ?? 1
        var points = Array(repeating: CGPoint.zero, count: nodes.count)
        for (row, indices) in levels.enumerated() {
            for (column, index) in indices.enumerated() {
                points[index] = CGPoint(x: 85 + (width - indices.count) * 86 + column * 172, y: 40 + row * 104)
            }
        }
        return points
    }

    static func points(in entry: Doc) -> [CGPoint] {
        let nodes = entry["graph"]["nodes"].list
        let layout = entry["layout"]
        #if DEBUG
        if DemoFixtures.legacyLayout(entry) { return vertical(nodes) }
        #endif
        if nodes.allSatisfy({ layout[$0["id"].str].list.count == 2 }) {
            return nodes.indices.map { origin($0, coords: layout[nodes[$0]["id"].str]) }
        }
        var result = vertical(nodes)
        // Partial layouts from older editors reserve space for manually placed cards.
        var occupied = [CGPoint]()
        for i in nodes.indices where layout[nodes[i]["id"].str].list.count == 2 {
            result[i] = origin(i, coords: layout[nodes[i]["id"].str])
            occupied.append(result[i])
        }
        guard !occupied.isEmpty else { return result }
        for i in nodes.indices where layout[nodes[i]["id"].str].list.count != 2 {
            while !fits(result[i], among: occupied) { result[i].x += 172 }
            occupied.append(result[i])
        }
        return result
    }

    #if DEBUG
    // Keep an untouched demo's catalog byte-for-byte intact. When a gesture or
    // rename first changes its layout, retain the displayed positions of the
    // other cards instead of jumping back to the legacy horizontal layout.
    static func upgradedLayout(_ value: Doc, previous: Doc) -> Doc {
        let old = previous["graph"]["nodes"].list
        let points = vertical(old)
        var next = value
        for step in value["graph"]["nodes"].list {
            let id = step["id"].str
            let coords = value["layout"][id]
            guard coords != .null else { continue }
            let renamed = previous["layout"][id] == .null
            if let i = old.firstIndex(where: {
                let key = $0["id"].str
                return (id == key || (renamed && value["layout"][key] == .null)) && previous["layout"][key] == coords
            }) {
                next["layout"][id] = coordinates(points[i], by: .zero)
            }
        }
        return next
    }
    #endif

    // Imported layouts can place a step between grid cells. Check rectangles,
    // leaving room for connectors on each side of the new step.
    private static func fits(_ point: CGPoint, among occupied: [CGPoint]) -> Bool {
        !occupied.contains { abs($0.x - point.x) < 152 && abs($0.y - point.y) < 72 }
    }

    static func nextPosition(in entry: Doc) -> Doc {
        let occupied = points(in: entry)
        var index = 0
        while true {
            let point = origin(index, coords: .null)
            if fits(point, among: occupied) {
                return coordinates(point, by: .zero)
            }
            index += 1
        }
    }

    static func savePositions(_ points: [CGPoint], in entry: inout Doc) {
        let nodes = entry["graph"]["nodes"].list
        for i in nodes.indices {
            entry["layout"][nodes[i]["id"].str] = coordinates(points[i], by: .zero)
        }
    }

    // Linux scrolls from (0, 0). Translate the whole drawing on submission
    // so the relative positions, including any auto-placed cards, survive.
    static func makeLayoutPortable(_ entry: inout Doc) {
        guard entry["layout"].fields.values.contains(where: { $0[0].int < 0 || $0[1].int < 0 }) else { return }
        let centers = points(in: entry)
        let shift = CGSize(width: max(0, 68 - (centers.map(\.x).min() ?? 68)),
                           height: max(0, 28 - (centers.map(\.y).min() ?? 28)))
        guard shift != .zero else { return }
        savePositions(centers.map { position($0, by: shift) }, in: &entry)
    }

    @MainActor struct Drag {
        let index: Int
        let id: String
        let origin: CGPoint
        let surface: Surface?
        let connecting: Bool

        init?(_ editor: EditorSession, index: Int, surface: Surface? = nil, connecting: Bool = false) {
            guard !editor.busy, editor.draft["graph"]["nodes"].list.indices.contains(index),
                  editor.commitID() else { return nil }
            self.index = index
            self.surface = surface
            self.connecting = connecting
            id = editor.draft["graph"]["nodes"][index]["id"].str
            origin = GraphCanvas.points(in: editor.draft)[index]
        }

        func finish(_ editor: EditorSession, delta: CGSize?) -> Bool {
            guard !editor.busy, editor.rename == nil,
                  editor.draft["graph"]["nodes"][index]["id"] == .string(id) else { return false }
            if let delta {
                var next = editor.draft
                // Keep later dependency edits from moving other cards under this one.
                GraphCanvas.savePositions(GraphCanvas.points(in: next), in: &next)
                next["layout"][id] = GraphCanvas.coordinates(origin, by: delta)
                editor.edit(next)
            }
            return true
        }
    }

    @discardableResult
    static func setDependency(_ source: Int, on target: Int, included: Bool, editor: EditorSession) -> Bool {
        guard !editor.busy, editor.commitID() else { return false }
        var next = editor.draft
        let nodes = next["graph"]["nodes"].list
        guard nodes.indices.contains(source), nodes.indices.contains(target), source != target else { return false }
        var step = nodes[target]
        let links = WorkflowDependencies(step: step, nodes: nodes)
        guard links.set(nodes[source]["id"].str, included: included, on: &step) else { return false }
        next.updateStep(at: target, with: step)
        editor.edit(next)
        return true
    }

    // The AppKit hit area reports window points. Freeze the transform during
    // each drag and apply the same inverse to the preview and the saved value.
    struct Surface {
        static let margin: CGFloat = 20
        static let controls: CGFloat = 48
        let scale: CGFloat
        let extent: CGSize
        let fit: CGFloat
        let inset: CGSize

        init(_ points: [CGPoint], viewport: CGSize, scale requested: CGFloat? = nil,
             centered: Bool = false, pinned: CGSize? = nil) {
            let left = min(0, (points.map(\.x).min() ?? 68) - 68)
            let top = min(0, (points.map(\.y).min() ?? 28) - 28)
            let width = (points.map(\.x).max() ?? 0) + 68 - left
            let height = (points.map(\.y).max() ?? 0) + 28 - top
            let padding = 2 * Self.margin
            fit = max(0.25, min(2, (viewport.width - padding) / width,
                                (viewport.height - padding - Self.controls) / height))
            let automatic = points.count > 1 ? min(1.4, max(0.5, fit)) : 1
            scale = requested ?? automatic
            let widthNeeded = scale * width + padding
            let heightNeeded = scale * height + padding + Self.controls
            let x = centered ? max(0, (viewport.width - widthNeeded) / 2) : 0
            let y = centered ? max(0, (viewport.height - heightNeeded) / 2) : 0
            // A drop beyond the leading edges must remain reachable by scrolling.
            inset = CGSize(width: max(-left * scale, pinned?.width ?? x - left * scale),
                           height: max(-top * scale, pinned?.height ?? y - top * scale))
            extent = CGSize(width: max(viewport.width, inset.width + left * scale + widthNeeded),
                            height: max(viewport.height, inset.height + top * scale + heightNeeded))
        }

        func center(_ point: CGPoint) -> CGPoint {
            CGPoint(x: Self.margin + inset.width + point.x * scale, y: Self.margin + inset.height + point.y * scale)
        }

        func translation(_ delta: CGSize) -> CGSize {
            CGSize(width: delta.width / scale, height: delta.height / scale)
        }
    }

    var body: some View {
        let nodes = editor.draft["graph"]["nodes"].list
        let points = Self.points(in: editor.draft)
        GeometryReader { proxy in
            let surface = drag?.surface ?? Surface(points, viewport: proxy.size, scale: zoom,
                                                   centered: true, pinned: pinnedInset)
            let centers = points.indices.map { i in
                let center = surface.center(points[i])
                return drag?.index == i && drag?.connecting == false ? Self.position(center, by: offset) : center
            }
            let destination = dropTarget(centers, scale: surface.scale)
            let preview = previewLine(nodes, centers: centers, scale: surface.scale, target: destination)
            ScrollViewReader { reader in
                ScrollView([.horizontal, .vertical]) {
                    ZStack(alignment: .topLeading) {
                        Color.clear.contentShape(Rectangle()).onTapGesture { current = -1 }
                        connections(nodes, centers: centers, scale: surface.scale, preview: preview)
                        ForEach(nodes.indices, id: \.self) { i in
                            card(nodes[i], index: i, surface: surface, target: destination == i ? preview?.color : nil)
                                .id(i)
                                .position(centers[i])
                                .zIndex(drag?.index == i ? 2 : current == i ? 1 : 0)
                        }
                        if nodes.indices.contains(current), drag == nil {
                            deleteButton(nodes[current], index: current)
                                .position(x: centers[current].x + 68 * surface.scale - 5,
                                          y: centers[current].y - 28 * surface.scale + 5)
                                .zIndex(3)
                        }
                    }
                    .frame(width: surface.extent.width, height: surface.extent.height)
                }
                .onChange(of: proxy.size) { pinnedInset = nil }
                .onChange(of: nodes.count) { pinnedInset = nil }
                .onChange(of: current) {
                    if nodes.indices.contains(current) { reader.scrollTo(current) }
                }
            }
            .background { grid }
            .background { CanvasEvents { handle($0, surface: surface) } }
            .overlay {
                if nodes.isEmpty {
                    Label(p.t("Add a step to begin", "Добавьте шаг, чтобы начать"), systemImage: "plus.square.dashed")
                        .foregroundStyle(SlexInk.secondary)
                        .allowsHitTesting(false)
                }
            }
            .overlay(alignment: .bottomTrailing) {
                if !nodes.isEmpty { controls(surface).padding(14) }
            }
            .overlay(alignment: .top) {
                if let preview {
                    Text(preview.hint).font(SlexType.detail)
                        .padding(.horizontal, 12).padding(.vertical, 7)
                        .background { SlexGlass(in: Capsule()) }
                        .padding(8).allowsHitTesting(false)
                }
            }
        }
    }

    private var grid: some View {
        Canvas { context, size in
            var dots = Path()
            for y in stride(from: 10.0, to: size.height, by: 20) {
                for x in stride(from: 10.0, to: size.width, by: 20) {
                    dots.addEllipse(in: CGRect(x: x, y: y, width: 1.5, height: 1.5))
                }
            }
            context.fill(dots, with: .color(.secondary.opacity(0.18)))
        }.allowsHitTesting(false)
    }

    private func controls(_ surface: Surface) -> some View {
        GlassBar {
            control("minus", p.t("Zoom out", "Уменьшить")) { setZoom(surface.scale - 0.15) }
                .disabled(surface.scale <= 0.25)
            Button { setZoom(1) } label: {
                Text(Double(surface.scale), format: .percent.precision(.fractionLength(0)))
                    .monospacedDigit().frame(width: 46, height: 30)
            }.help(p.t("Actual size · zoom with the wheel, pinch or ⌘-scroll",
                       "Исходный размер · масштаб меняется щипком, колесом или ⌘ с прокруткой"))
            control("plus", p.t("Zoom in", "Увеличить")) { setZoom(surface.scale + 0.15) }
                .disabled(surface.scale >= 2)
            Divider().frame(height: 15)
            control("arrow.up.left.and.arrow.down.right", p.t("Fit workflow", "Вписать в окно")) {
                setZoom(surface.fit)
            }
            control("arrow.down.and.line.horizontal.and.arrow.up",
                    p.t("Arrange top to bottom", "Расположить сверху вниз")) {
                guard editor.commitID() else { return }
                var next = editor.draft
                let points = Self.vertical(next["graph"]["nodes"].list)
                Self.savePositions(points, in: &next)
                editor.edit(next)
                pinnedInset = nil
                zoom = nil
            }
            .disabled(!editor.validID)
            .accessibilityIdentifier("workflow.arrange")
        }
        .buttonStyle(ControlPressStyle())
        .labelStyle(.iconOnly)
        .disabled(drag != nil)
    }

    private func control(_ symbol: String, _ label: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Label(label, systemImage: symbol).frame(width: 30, height: 30)
        }.help(label)
    }

    private func setZoom(_ scale: CGFloat) {
        withAnimation(motion.settle) {
            pinnedInset = nil
            zoom = min(2, max(0.25, scale))
        }
    }

    private func handle(_ action: CanvasEvents.Action, surface: Surface) -> Bool {
        guard enabled, !editor.busy, drag == nil else { return false }
        switch action {
        case .zoom(let factor):
            pinnedInset = nil
            zoom = min(2, max(0.25, (zoom ?? surface.scale) * factor))
        case .delete:
            guard current >= 0 else { return false }
            remove(current)
        case .undo:
            guard !editor.undo.isEmpty || editor.rename != nil else { return false }
            editor.undoEdit()
        case .redo:
            guard !editor.redo.isEmpty else { return false }
            editor.redoEdit()
        case .deselect:
            guard current >= 0 else { return false }
            current = -1
        }
        return true
    }

    private func remove(_ index: Int) {
        if Workflow.removeStep(index, from: editor) { current = -1 }
    }

    private func card(_ node: Doc, index i: Int, surface: Surface, target: Color?) -> some View {
        let scale = surface.scale
        let selected = current == i || drag?.index == i
        let shape = RoundedRectangle(cornerRadius: 13 * scale, style: .continuous)
        let phase = p.label(node["phase"].str)
        let compact = scale < 0.82
        let labelScale = compact ? min(0.85, scale * 1.4) : scale
        let hint = [node["id"].str + " · " + phase, node["outcome"].str,
                    p.t("Drag + to a step that should follow this one.",
                        "Потяните + к шагу, который должен идти после этого.")]
            .filter { !$0.isEmpty }.joined(separator: "\n")
        return HStack(spacing: 7 * scale) {
            if !compact { WorkflowGlyph(phase: node["phase"].str, side: 24 * scale, active: selected) }
            VStack(alignment: compact ? .center : .leading, spacing: 3 * scale) {
                Text(node["id"].str).font(.system(size: 12 * labelScale, weight: .semibold))
                    .lineLimit(1).truncationMode(.middle).minimumScaleFactor(0.8)
                Text(phase).font(.system(size: 10.5 * labelScale)).foregroundStyle(SlexInk.secondary)
                    .lineLimit(1).minimumScaleFactor(0.85)
            }
        }
        .padding(.horizontal, 9 * scale)
        .frame(width: 136 * scale, height: 56 * scale, alignment: compact ? .center : .leading)
        .background {
            if selected || target != nil {
                SlexGlass(in: shape, tint: (target ?? SlexInk.accent).opacity(0.10))
            } else {
                shape.fill(Color(nsColor: .controlBackgroundColor))
                shape.fill(.primary.opacity(hover == i ? 0.065 : 0.015))
            }
        }
        .overlay {
            shape.strokeBorder(target ?? .primary.opacity(selected ? 0.7 : 0.18),
                               lineWidth: selected || target != nil ? 1.5 : 0.8)
        }
        .shadow(color: .black.opacity(selected ? 0.13 : 0.06), radius: selected ? 7 : 3, y: 2)
        .overlay(alignment: .bottom) {
            let diameter = min(20, max(12, 15 * scale))
            Image(systemName: "plus").font(.system(size: diameter * 0.55, weight: .bold))
                .foregroundStyle(selected || hover == i ? SlexInk.accent : .secondary)
                .frame(width: diameter, height: diameter)
                .background(Color(nsColor: .controlBackgroundColor), in: Circle())
                .overlay(Circle().strokeBorder(.primary.opacity(selected || hover == i ? 0.65 : 0.36)))
                .offset(y: diameter / 2)
                .accessibilityHidden(true)
        }
        .animation(motion.quick, value: selected)
        .onHover { inside in
            if inside { hover = i } else if hover == i { hover = nil }
        }
        .overlay {
            mouseArea(i, surface: surface)
                .padding(.bottom, -NodeMouseView.extra)
        }
        .help(hint)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(selected ? [.isButton, .isSelected] : .isButton)
        .accessibilityIdentifier("workflow.node." + node["id"].str)
        .accessibilityAction { current = current == i ? -1 : i }
    }

    private func deleteButton(_ node: Doc, index: Int) -> some View {
        let title = p.t("Delete step", "Удалить шаг") + " " + node["id"].str
        return Button { remove(index) } label: {
            Image(systemName: "trash").font(.system(size: 11, weight: .semibold))
                .foregroundStyle(SlexInk.critical)
                .frame(width: 24, height: 24)
                .background { SlexGlass(in: Circle()) }
                .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .help(title + " · ⌫")
        .accessibilityLabel(title)
        .accessibilityIdentifier("workflow.delete." + node["id"].str)
    }

    private func mouseArea(_ i: Int, surface: Surface) -> some View {
        NodeMouseArea(began: { connecting in
            guard enabled, let start = Drag(editor, index: i, surface: surface, connecting: connecting) else { return false }
            drag = start
            offset = .zero
            return true
        }, changed: { delta in
            offset = delta
        }, ended: { delta in
            defer { drag = nil; offset = .zero }
            guard let drag, drag.index == i, let fixed = drag.surface else { return }
            if drag.connecting {
                let nodes = editor.draft["graph"]["nodes"].list
                let centers = Self.points(in: editor.draft).map(fixed.center)
                guard let delta, drag.finish(editor, delta: nil), nodes.indices.contains(i),
                      let target = dropTarget(centers, scale: fixed.scale, delta: delta),
                      Self.setDependency(i, on: target, included: true, editor: editor) else { return }
                current = target
            } else if drag.finish(editor, delta: delta.map(fixed.translation)) {
                if delta != nil {
                    zoom = fixed.scale
                    pinnedInset = fixed.inset
                }
                current = delta == nil && current == i ? -1 : i
            }
        })
    }

    private func dropTarget(_ centers: [CGPoint], scale: CGFloat, delta: CGSize? = nil) -> Int? {
        guard let drag, drag.connecting, centers.indices.contains(drag.index) else { return nil }
        let point = Self.position(centers[drag.index], by: delta ?? offset)
        return centers.indices.reversed().first { i in
            i != drag.index && abs(centers[i].x - point.x) <= 68 * scale + 6
                && abs(centers[i].y - point.y - 28 * scale) <= 28 * scale + 10
        }
    }

    /// The last control point and the filled arrowhead share a normal to the
    /// receiving face. Fan the tips out when several branches converge.
    struct Link {
        let start: CGPoint
        let control1: CGPoint
        let control2: CGPoint
        let tip: CGPoint
        let angle: CGFloat
        let lane: CGFloat?

        init(from a: CGPoint, to b: CGPoint, scale: CGFloat, slot: CGFloat = 0, avoiding cards: [CGPoint] = []) {
            let dx = b.x - a.x, dy = b.y - a.y
            if abs(dx) >= 136 * scale && (abs(dx) >= 2 * abs(dy) || abs(dy) < 70 * scale) {
                let sign: CGFloat = dx < 0 ? -1 : 1
                let mid = (a.x + b.x) / 2
                start = CGPoint(x: a.x + sign * 68 * scale, y: a.y)
                tip = CGPoint(x: b.x - sign * 71 * scale, y: b.y + slot * 16 * scale)
                control1 = CGPoint(x: mid, y: start.y)
                control2 = CGPoint(x: mid, y: tip.y)
                angle = dx < 0 ? .pi : 0
                lane = nil
            } else {
                let sign: CGFloat = dy < 0 ? -1 : 1
                let mid = (a.y + b.y) / 2
                start = CGPoint(x: a.x, y: a.y + sign * 28 * scale)
                let gap: CGFloat = sign < 0 && slot == 0 ? 39 : 31
                tip = CGPoint(x: b.x + slot * 44 * scale, y: b.y - sign * gap * scale)
                control1 = CGPoint(x: start.x, y: mid)
                control2 = CGPoint(x: tip.x, y: mid)
                angle = sign * .pi / 2

                // A direct A → C dependency must not disappear behind B.
                // Route past intermediate rows only when the edge crosses them.
                let between = abs(dy) > 112 * scale ? cards.filter {
                    ($0.y - a.y) * sign > 56 * scale && (b.y - $0.y) * sign > 56 * scale
                } : []
                if between.contains(where: {
                    let progress = ($0.y - a.y) / dy
                    return abs($0.x - (a.x + progress * dx)) < 76 * scale
                }) {
                    let left = (between.map(\.x).min() ?? a.x) - 80 * scale
                    let right = (between.map(\.x).max() ?? a.x) + 80 * scale
                    let midX = (a.x + b.x) / 2
                    lane = abs(midX - left) < abs(midX - right) ? left : right
                } else {
                    lane = nil
                }
            }
        }

        init(port: CGPoint, pointer: CGPoint) {
            let reach = max(12, abs(port.y - pointer.y) * 0.5)
            start = port
            tip = pointer
            control1 = CGPoint(x: port.x, y: port.y + reach)
            control2 = CGPoint(x: pointer.x, y: pointer.y - reach)
            angle = .pi / 2
            lane = nil
        }

        var middle: CGPoint {
            CGPoint(x: lane ?? (start.x + 3 * control1.x + 3 * control2.x + tip.x) / 8,
                    y: (start.y + 3 * control1.y + 3 * control2.y + tip.y) / 8)
        }

        func draw(in context: inout GraphicsContext, scale: CGFloat, color: Color, active: Bool, dashed: Bool = false) {
            let length = min(11, max(5, 8 * scale))
            func point(_ depth: CGFloat, _ side: CGFloat) -> CGPoint {
                CGPoint(x: tip.x - length * (depth * cos(angle) + side * sin(angle)),
                        y: tip.y - length * (depth * sin(angle) - side * cos(angle)))
            }
            var line = Path()
            line.move(to: start)
            if let lane {
                let bend = min(abs(tip.y - start.y) / 3, 38 * scale) * sin(angle)
                let exit = CGPoint(x: start.x, y: start.y + 0.7 * bend)
                let entry = CGPoint(x: tip.x, y: tip.y - 0.8 * bend)
                line.addCurve(to: CGPoint(x: lane, y: start.y + bend), control1: exit,
                              control2: CGPoint(x: lane, y: start.y + 0.3 * bend))
                line.addLine(to: CGPoint(x: lane, y: tip.y - bend))
                line.addCurve(to: point(0.65, 0), control1: CGPoint(x: lane, y: tip.y - 0.3 * bend), control2: entry)
            } else {
                line.addCurve(to: point(0.65, 0), control1: control1, control2: control2)
            }
            context.stroke(line, with: .color(color),
                           style: StrokeStyle(lineWidth: active ? 2 : 1.4, lineCap: .round, dash: dashed ? [4, 4] : []))
            var head = Path()
            head.move(to: tip)
            head.addLine(to: point(1, 0.52))
            head.addQuadCurve(to: point(1, -0.52), control: point(0.68, 0))
            head.closeSubpath()
            context.fill(head, with: .color(color))
        }
    }

    private struct Preview {
        let link: Link
        let color: Color
        let hint: String
    }

    private func previewLine(_ nodes: [Doc], centers: [CGPoint], scale: CGFloat, target: Int?) -> Preview? {
        guard let drag, drag.connecting, centers.indices.contains(drag.index) else { return nil }
        let source = centers[drag.index]
        guard let target else {
            let port = CGPoint(x: source.x, y: source.y + 28 * scale)
            return Preview(link: Link(port: port, pointer: Self.position(port, by: offset)),
                           color: SlexInk.accent, hint: p.t("Drop on the next step", "Отпустите на следующем шаге"))
        }
        let links = WorkflowDependencies(step: nodes[target], nodes: nodes)
        let valid = links.canAdd(drag.id)
        let hint = links.included.contains(drag.id) ? p.t("Already connected", "Связь уже есть")
                                                    : p.t("Would create a cycle", "Возникнет цикл")
        return Preview(link: Link(from: source, to: centers[target], scale: scale),
                       color: valid ? SlexInk.teal : SlexInk.critical,
                       hint: valid ? drag.id + " → " + nodes[target]["id"].str : hint)
    }

    struct Edge: Identifiable {
        let parent: Int
        let child: Int
        let link: Link
        let active: Bool
        var id: String { "\(parent)-\(child)" }
    }

    static func edges(_ nodes: [Doc], centers: [CGPoint], scale: CGFloat, selection: Int) -> [Edge] {
        let ids = Dictionary(nodes.indices.map { (nodes[$0]["id"].str, $0) }, uniquingKeysWith: { first, _ in first })
        var edges = [Edge]()
        for i in nodes.indices {
            let parents = Set(nodes[i]["requires"].list.compactMap { ids[$0.str] }).subtracting([i])
                .sorted { centers[$0].x == centers[$1].x ? $0 < $1 : centers[$0].x < centers[$1].x }
            for (index, j) in parents.enumerated() {
                let slot = (2 * CGFloat(index) + 1) / CGFloat(parents.count) - 1
                let link = Link(from: centers[j], to: centers[i], scale: scale, slot: slot, avoiding: centers)
                edges.append(Edge(parent: j, child: i, link: link, active: i == selection || j == selection))
            }
        }
        return edges
    }

    private func connections(_ nodes: [Doc], centers: [CGPoint], scale: CGFloat, preview: Preview?) -> some View {
        let edges = Self.edges(nodes, centers: centers, scale: scale, selection: drag?.index ?? current)
        return ZStack(alignment: .topLeading) {
            Canvas { context, _ in
                for edge in edges {
                    edge.link.draw(in: &context, scale: scale, color: .primary.opacity(edge.active ? 0.84 : 0.46),
                                   active: edge.active)
                }
                if let preview {
                    preview.link.draw(in: &context, scale: scale, color: preview.color, active: true, dashed: true)
                }
            }.allowsHitTesting(false)
            if drag == nil {
                ForEach(edges.filter(\.active)) { edge in
                    let pair = nodes[edge.parent]["id"].str + " → " + nodes[edge.child]["id"].str
                    let label = p.t("Remove dependency", "Удалить зависимость") + " " + pair
                    Button {
                        Self.setDependency(edge.parent, on: edge.child, included: false, editor: editor)
                    } label: {
                        Image(systemName: "xmark").font(.system(size: 9, weight: .semibold))
                            .frame(width: 18, height: 18)
                            .background { SlexGlass(in: Circle()) }
                            .frame(width: 22, height: 22).contentShape(Circle())
                    }
                    .buttonStyle(.plain)
                    .help(label)
                    .accessibilityLabel(label)
                    .accessibilityIdentifier("workflow.unlink." + edge.id)
                    .position(edge.link.middle)
                }
            }
        }
    }
}

/// Keep two-finger scrolling available for panning. A wheel, ⌘-scroll or
/// a pinch over the canvas zooms, including when a card is under the pointer.
struct CanvasEvents: NSViewRepresentable {
    enum Action { case zoom(CGFloat), delete, undo, redo, deselect }
    let handle: (Action) -> Bool

    final class Receiver: NSView {
        var handle: (Action) -> Bool = { _ in false }
        var monitor: Any?
        override func hitTest(_ point: NSPoint) -> NSView? { nil }

        func consume(_ event: NSEvent) -> Bool {
            guard let window, event.window === window, !isHiddenOrHasHiddenAncestor,
                  !visibleRect.isEmpty, window.attachedSheet == nil else { return false }
            if event.type == .keyDown {
                guard !(window.firstResponder is NSTextView) else { return false }
                let flags = event.modifierFlags.intersection([.command, .shift, .control, .option])
                if event.charactersIgnoringModifiers?.lowercased() == "z" {
                    if flags == .command { return handle(.undo) }
                    if flags == [.command, .shift] { return handle(.redo) }
                }
                guard flags.isEmpty, window.firstResponder is NodeMouseView else { return false }
                if event.keyCode == 51 || event.keyCode == 117 { return handle(.delete) }
                if event.keyCode == 53 { return handle(.deselect) }
                return false
            }
            guard visibleRect.contains(convert(event.locationInWindow, from: nil)) else { return false }
            if event.type == .magnify { return handle(.zoom(1 + event.magnification)) }
            guard !event.hasPreciseScrollingDeltas || event.modifierFlags.contains(.command),
                  event.scrollingDeltaY != 0 else { return false }
            let rate: CGFloat = event.hasPreciseScrollingDeltas ? 0.009 : 0.10
            return handle(.zoom(exp(min(0.4, max(-0.4, event.scrollingDeltaY * rate)))))
        }
    }

    func makeNSView(context: Context) -> Receiver {
        let receiver = Receiver()
        receiver.monitor = NSEvent.addLocalMonitorForEvents(matching: [.scrollWheel, .magnify, .keyDown]) { [weak receiver] event in
            receiver?.consume(event) == true ? nil : event
        }
        return receiver
    }

    func updateNSView(_ view: Receiver, context: Context) { view.handle = handle }
    static func dismantleNSView(_ view: Receiver, coordinator: ()) {
        if let monitor = view.monitor { NSEvent.removeMonitor(monitor) }
    }
}
