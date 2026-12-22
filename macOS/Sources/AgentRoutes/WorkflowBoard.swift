import AppKit
import SwiftUI

@MainActor struct WorkflowBoard: View {
    @Binding var document: WorkflowHistory
    @Binding var selected: String
    @Binding var rename: String
    @Binding var source: String
    @Binding var replacing: String?
    @Binding var section: Int
    let opened: Int
    @Bindable var controls: BoardControls
    @State private var arrange = 0

    private var nodes: [WorkflowStep] { document.value.graph.nodes }
    private func cancel() { source = ""; replacing = nil }

    private func select(_ id: String) {
        cancel()
        selected = id
        rename = id
    }

    private func add() {
        var i = nodes.count + 1
        while nodes.contains(where: { $0.id == "task-\(i)" }) { i += 1 }
        let node = WorkflowStep(id: "task-\(i)", outcome: "", acceptance: "")
        document.edit { $0.graph.nodes.append(node) }
        select(node.id)
        section = 0
    }

    private func history(redo: Bool) {
        let index = nodes.firstIndex { $0.id == selected } ?? 0
        if redo { document.redo() } else { document.undo() }
        select(nodes.contains { $0.id == selected } ? selected : nodes.indices.contains(index)
               ? nodes[index].id : nodes.first?.id ?? "")
    }

    private func connect(_ id: String) {
        guard !source.isEmpty, source != id else { return }
        if replacing != id, nodes.contains(where: { $0.id == source }) {
            document.edit { $0.link(source, to: id, replacing: replacing) }
        }
        cancel()
    }

    private func move(_ id: String, _ p: CGPoint) {
        document.edit { $0.layout[id] = [Int(p.x.rounded()), Int(p.y.rounded())] }
    }

    private func tool(_ title: String, _ symbol: String, _ action: @escaping () -> Void) -> some View {
        Button(action: action) { Image(systemName: symbol).frame(width: 14) }
            .help(ui(title)).accessibilityLabel(ui(title))
    }

    private var toolbar: some View {
        HStack(spacing: 5) {
            Button(ui("+ Node"), action: add).buttonStyle(.borderedProminent)
            tool("Undo", "arrow.uturn.backward") { history(redo: false) }.disabled(document.past.isEmpty)
            tool("Redo", "arrow.uturn.forward") { history(redo: true) }.disabled(document.future.isEmpty)
            Picker(ui("Layout direction"), selection: $controls.horizontal) {
                Text(ui("Vertical")).tag(false)
                Text(ui("Horizontal")).tag(true)
            }.labelsHidden().fixedSize()
            Button(ui("Arrange")) {
                document.edit { $0.layout = [:] }
                arrange += 1
            }.help(ui("Lay out dependencies and clear manual positions"))
            Spacer(minLength: 2)
            tool("Zoom out", "minus") { controls.view?.zoom(1 / 1.2) }
            Text("\(controls.percent)%").monospacedDigit().foregroundStyle(.secondary).frame(width: 42)
            tool("Zoom in", "plus") { controls.view?.zoom(1.2) }
            Button(ui("Fit")) { controls.fit() }
        }.controlSize(.small)
    }

    var body: some View {
        let settings = InterfaceSettings.shared
        VStack(spacing: 8) {
            toolbar
            BoardSurface(controls: controls, value: document.value, selected: selected, source: source,
                         replacing: replacing, opened: opened, arrange: arrange, horizontal: controls.horizontal,
                         language: settings.language, colors: settings.assigned.merging(settings.colors) { _, manual in manual }, select: select,
                         begin: { id in
                             if source != id { replacing = nil }
                             source = id
                         }, connect: connect, move: move, cancel: cancel)
                .clipShape(RoundedRectangle(cornerRadius: 10))
                .overlay(RoundedRectangle(cornerRadius: 10).stroke(.quaternary).allowsHitTesting(false))
                .accessibilityRepresentation {
                    ForEach(nodes) { node in
                        Button { select(node.id) } label: {
                            Text([node.id, node.outcome, uiLabel(node.phase), node.owners.map(uiLabel).joined(separator: ", "),
                                  node.optional ? ui("Optional") : "", node.alternatives.joined(separator: ", ")]
                                .filter { !$0.isEmpty }.joined(separator: " · "))
                        }.accessibilityAddTraits(node.id == selected ? .isSelected : [])
                    }
                }
            HStack {
                Text(source.isEmpty ? ui("Drag the background to pan · Pinch to zoom · Drag between ports to connect")
                     : ui("Choose an input for") + " " + source)
                    .font(.callout).foregroundStyle(.secondary).lineLimit(2)
                Spacer(minLength: 0)
                if !source.isEmpty {
                    Menu(ui("Choose destination")) {
                        ForEach(nodes.filter { $0.id != source && $0.id != replacing }) { node in
                            Button(node.id) { connect(node.id) }
                        }
                    }.fixedSize().controlSize(.small)
                    Button(ui("Cancel"), action: cancel).controlSize(.small)
                }
            }.frame(minHeight: 21)
        }
    }
}

@Observable @MainActor final class BoardControls {
    @ObservationIgnored fileprivate weak var view: WorkflowCanvas?
    @ObservationIgnored fileprivate var saved: (opened: Int, camera: WorkflowCamera)?
    var percent = 100
    var horizontal = false
    func fit() { view?.fit() }
}

private struct BoardSurface: NSViewRepresentable {
    let controls: BoardControls
    let value: WorkflowDocument
    let selected, source: String
    let replacing: String?
    let opened, arrange: Int
    let horizontal: Bool
    let language: String
    let colors: [String: Int]
    let select, begin, connect: (String) -> Void
    let move: (String, CGPoint) -> Void
    let cancel: () -> Void

    func makeNSView(context: Context) -> WorkflowCanvas {
        let view = WorkflowCanvas()
        view.identifier = NSUserInterfaceItemIdentifier("workflow-canvas")
        controls.view = view
        return view
    }

    func updateNSView(_ view: WorkflowCanvas, context: Context) {
        view.update(self, enabled: context.environment.isEnabled)
    }

    static func dismantleNSView(_ view: WorkflowCanvas, coordinator: ()) {
        view.rememberCamera()
    }
}

// Dragging, scrolling and magnification stay inside AppKit. Only a completed
// move or connection enters document history. Rendering culls offscreen cards.
private final class WorkflowCanvas: NSView {
    override var isFlipped: Bool { true }
    override var acceptsFirstResponder: Bool { true }
    private var editor: BoardSurface?
    private var topology: WorkflowGeometry.Topology?
    private var scene: WorkflowGeometry?
    private struct Wire {
        let link: WorkflowGeometry.Link
        let path: NSBezierPath
        let bounds: CGRect
    }
    private var wires: [Wire] = []

    func rememberCamera() {
        guard let editor else { return }
        editor.controls.saved = (editor.opened, camera)
    }
    private var camera = WorkflowCamera()
    private enum Framing { case selection, overview, manual }
    private var framing = Framing.selection
    private var measured = CGSize.zero
    private var enabled = true
    private var down = CGPoint.zero
    private var initial = CGPoint.zero
    private var moving: String?
    private var position: CGPoint?
    private var pointer: CGPoint?
    private var panning = false
    private var horizontal: Bool { topology?.horizontal == true }

    func update(_ next: BoardSurface, enabled: Bool) {
        let old = editor
        editor = next
        self.enabled = enabled
        let key = WorkflowGeometry.Topology(next.value, horizontal: next.horizontal)
        if key != topology {
            topology = key
            scene = WorkflowGeometry.build(key)
            wires = (scene?.links ?? []).map { link in
                let path = NSBezierPath()
                path.lineJoinStyle = .round
                path.lineCapStyle = .round
                for points in [link.shape.curve, link.shape.arrow] {
                    guard let first = points.first else { continue }
                    path.move(to: first)
                    for point in points.dropFirst() { path.line(to: point) }
                }
                return Wire(link: link, path: path, bounds: path.bounds.insetBy(dx: -2, dy: -2))
            }
        }
        if old == nil, let saved = next.controls.saved, saved.opened == next.opened {
            camera = saved.camera
            framing = .manual
        } else if old?.opened != next.opened || old?.horizontal != next.horizontal ||
            old?.arrange != next.arrange || old?.value.graph.nodes.count != next.value.graph.nodes.count {
            fit(focus: old?.arrange == next.arrange || old == nil)
        } else if old?.selected != next.selected, let r = frame(for: next.selected), !visible.intersects(r) {
            framing = .manual
            camera.offset = CGPoint(x: bounds.midX - r.midX * camera.scale, y: bounds.midY - r.midY * camera.scale)
        }
        if !enabled || next.source.isEmpty { pointer = nil }
        needsDisplay = true
    }

    override func layout() {
        super.layout()
        if bounds.size != measured, framing != .manual { fit(focus: framing == .selection) }
    }

    private func refreshScale() {
        needsDisplay = true
        // A fit can happen during SwiftUI layout.
        DispatchQueue.main.async { [weak self] in
            guard let self, let controls = editor?.controls else { return }
            let value = Int((camera.scale * 100).rounded())
            if value != controls.percent { controls.percent = value }
        }
    }

    func fit(focus: Bool = false) {
        framing = focus ? .selection : .overview
        guard !bounds.isEmpty, let scene else { return }
        measured = bounds.size
        camera.fit(scene.bounds, in: bounds.size, focus: focus ? frame(for: editor?.selected ?? "") : nil)
        refreshScale()
    }

    func zoom(_ factor: CGFloat, around location: CGPoint? = nil) {
        framing = .manual
        camera.zoom(factor, around: location ?? CGPoint(x: bounds.midX, y: bounds.midY))
        refreshScale()
    }

    private var visible: CGRect {
        CGRect(origin: camera.world(.zero), size: CGSize(width: bounds.width / camera.scale,
                                                        height: bounds.height / camera.scale))
    }

    private func frame(for id: String) -> CGRect? {
        guard let scene, let origin = scene.positions[id] else { return nil }
        return CGRect(origin: moving == id ? position ?? origin : origin, size: scene.card)
    }

    private func port(_ frame: CGRect, output: Bool) -> CGPoint {
        horizontal ? CGPoint(x: output ? frame.maxX : frame.minX, y: frame.midY)
                   : CGPoint(x: frame.midX, y: output ? frame.maxY : frame.minY)
    }

    private func local(_ event: NSEvent) -> CGPoint { convert(event.locationInWindow, from: nil) }

    override func scrollWheel(with event: NSEvent) {
        guard enabled else { return }
        let unit: CGFloat = event.hasPreciseScrollingDeltas ? 1 : 12
        if !event.modifierFlags.intersection([.command, .control]).isEmpty {
            zoom(pow(1.0025, event.scrollingDeltaY * unit), around: local(event))
        } else {
            framing = .manual
            camera.offset.x += event.scrollingDeltaX * unit
            camera.offset.y += event.scrollingDeltaY * unit
            needsDisplay = true
        }
    }

    override func magnify(with event: NSEvent) {
        if enabled { zoom(1 + event.magnification, around: local(event)) }
    }

    override func cancelOperation(_ sender: Any?) {
        moving = nil; position = nil; pointer = nil; panning = false
        editor?.cancel()
        needsDisplay = true
    }

    // Selected cards are painted last, above cards later in document order.
    private func hitOrder(_ editor: BoardSurface) -> [WorkflowStep] {
        let nodes = editor.value.graph.nodes
        return nodes.filter { $0.id == editor.selected } + nodes.reversed().filter { $0.id != editor.selected }
    }

    // At overview scale several ports can share the same screen-space hit
    // radius. Prefer the closest one, breaking ties in drawing order.
    private func closestPort(at point: CGPoint, in nodes: [WorkflowStep], inputsOnly: Bool) -> (id: String, output: Bool)? {
        let radius = max(12, 8 / camera.scale)
        var best = CGFloat.infinity
        var hit: (String, Bool)?
        for node in nodes {
            guard let rect = frame(for: node.id) else { continue }
            for output in [false, true] where !inputsOnly || !output {
                let center = port(rect, output: output)
                let distance = hypot(point.x - center.x, point.y - center.y)
                if distance <= radius && distance < best {
                    best = distance
                    hit = (node.id, output)
                }
            }
            if rect.contains(point) {
                // At small scales the expanded target can cover a whole card.
                // Keep its body available for selection and dragging.
                if !inputsOnly && best > 12 { return nil }
                break
            }
        }
        return hit
    }

    override func mouseDown(with event: NSEvent) {
        guard enabled, let editor else { return }
        window?.makeFirstResponder(self)
        down = local(event)
        let point = camera.world(down)
        let nodes = hitOrder(editor)
        if let hit = closestPort(at: point, in: nodes, inputsOnly: false) {
            if hit.output {
                editor.begin(hit.id)
                pointer = point
            } else if !editor.source.isEmpty {
                editor.connect(hit.id)
            } else {
                editor.select(hit.id)
            }
            return
        }
        for node in nodes {
            if let rect = frame(for: node.id), rect.contains(point) {
                editor.select(node.id)
                moving = node.id
                initial = rect.origin
                return
            }
        }
        panning = true
        initial = camera.offset
    }

    override func mouseDragged(with event: NSEvent) {
        guard enabled else { return }
        let point = local(event)
        let dx = point.x - down.x, dy = point.y - down.y
        if panning {
            framing = .manual
            camera.offset = CGPoint(x: initial.x + dx, y: initial.y + dy)
        } else if pointer != nil {
            pointer = camera.world(point)
        } else if moving != nil, let scene, hypot(dx, dy) >= 3 || position != nil {
            position = CGPoint(x: min(scene.maxCoordinate, max(0, initial.x + dx / camera.scale)),
                               y: min(scene.maxCoordinate, max(0, initial.y + dy / camera.scale)))
        }
        needsDisplay = true
    }

    override func mouseUp(with event: NSEvent) {
        defer { moving = nil; position = nil; pointer = nil; panning = false; needsDisplay = true }
        guard enabled, let editor else { return }
        if let moving, let position,
           position.x.rounded() != initial.x || position.y.rounded() != initial.y {
            editor.move(moving, position)
        } else if pointer != nil {
            let release = local(event)
            guard hypot(release.x - down.x, release.y - down.y) >= 4 else { return }
            let point = camera.world(release)
            if let hit = closestPort(at: point, in: hitOrder(editor), inputsOnly: true) {
                editor.connect(hit.id)
            }
        }
    }
}

private extension WorkflowCanvas {
    func stroke(_ points: [CGPoint], _ color: NSColor, width: CGFloat, dashed: Bool = false) {
        guard let first = points.first else { return }
        let path = NSBezierPath()
        path.move(to: first)
        for point in points.dropFirst() { path.line(to: point) }
        path.lineWidth = width
        path.lineJoinStyle = .round
        path.lineCapStyle = .round
        if dashed { path.setLineDash([5, 4], count: 2, phase: 0) }
        color.setStroke()
        path.stroke()
    }

    private func drawLink(_ wire: Wire, color: NSColor, highlighted: Bool, replacing: Bool) {
        let link = wire.link
        let width: CGFloat = highlighted ? 2.5 : 1.5
        if let moving, position != nil, link.touches(moving),
           let from = frame(for: link.from), let to = frame(for: link.to) {
            // Preview the affected edges only. The final route avoids obstacles on drop.
            let a = port(from, output: true), b = port(to, output: false)
            let mid = CGPoint(x: (a.x + b.x) / 2, y: (a.y + b.y) / 2)
            let c = CGPoint(x: mid.x, y: a.y), d = CGPoint(x: mid.x, y: b.y)
            let e = CGPoint(x: a.x, y: mid.y), f = CGPoint(x: b.x, y: mid.y)
            let path = NSBezierPath()
            path.move(to: a)
            path.curve(to: b, controlPoint1: horizontal ? c : e, controlPoint2: horizontal ? d : f)
            path.lineWidth = width
            color.setStroke()
            path.stroke()
        } else {
            wire.path.lineWidth = width
            color.setStroke()
            if replacing { wire.path.setLineDash([5, 4], count: 2, phase: 0) }
            wire.path.stroke()
            if replacing { wire.path.setLineDash([], count: 0, phase: 0) }
        }
    }

    func text(_ string: String, in rect: CGRect, size: CGFloat, color: NSColor = .labelColor,
              weight: NSFont.Weight = .regular, wrap: Bool = false, right: Bool = false) {
        guard !string.isEmpty, rect.width > 0 else { return }
        let style = NSMutableParagraphStyle()
        style.lineBreakMode = wrap ? .byWordWrapping : .byTruncatingTail
        if right { style.alignment = .right }
        let attributes: [NSAttributedString.Key: Any] = [
            .font: NSFont.systemFont(ofSize: size, weight: weight),
            .foregroundColor: color, .paragraphStyle: style
        ]
        (string as NSString).draw(with: rect, options: [.usesLineFragmentOrigin, .truncatesLastVisibleLine],
                                  attributes: attributes)
    }

    func agentLabel(_ n: WorkflowStep) -> String {
        let count = n.alternatives.count + (n.owners.contains("native") ? 1 : 0)
        guard count > 0 || n.owners.contains("route") else { return "" }
        let review = n.phase == "review" && n.owners.contains("route")
        var noun = review ? ui(count == 1 ? "candidate" : "candidates") : ui(count == 1 ? "agent" : "agents")
        if editor?.language == "ru" && !(11...14).contains(count % 100) {
            if count % 10 == 1 { noun = review ? "кандидат" : "агент" }
            if (2...4).contains(count % 10) { noun = review ? "кандидата" : "агента" }
        }
        return "\(count) " + noun
    }

    func drawCard(_ node: WorkflowStep, in rect: CGRect, selected: Bool, source: String) {
        let path = NSBezierPath(roundedRect: rect, xRadius: 10, yRadius: 10)
        NSColor.controlBackgroundColor.setFill()
        path.fill()
        path.lineWidth = selected ? 2 : 1
        if node.optional { path.setLineDash([5, 4], count: 2, phase: 0) }
        let outline = NSColor.labelColor.withAlphaComponent(node.optional ? 0.52 : 0.23)
        (selected ? NSColor.controlAccentColor : outline).setStroke()
        path.stroke()
        func field(_ y: CGFloat, _ height: CGFloat, _ inset: CGFloat = 0) -> CGRect {
            CGRect(x: rect.minX + 13, y: rect.minY + y, width: rect.width - 26 - inset, height: height)
        }
        text(node.id, in: field(8, 19, node.optional ? 87 : 0), size: 15, weight: .semibold)
        if node.optional {
            text(ui("Optional"), in: field(11, 14), size: 10, color: .secondaryLabelColor, right: true)
        }
        text(node.outcome.isEmpty ? ui("Describe the result") : node.outcome,
             in: field(28, 30), size: 12, color: node.outcome.isEmpty ? .secondaryLabelColor : .labelColor, wrap: true)
        text(uiLabel(node.phase), in: field(60, 15, 98), size: 11, color: .secondaryLabelColor)
        text(agentLabel(node), in: field(60, 15), size: 11, color: .secondaryLabelColor, right: true)

        let pins = node.alternatives.compactMap { node.models?[$0] }.joined(separator: " / ")
        let settings = InterfaceSettings.shared
        var line = field(pins.isEmpty ? 80 : 76, 15)
        for key in node.owners {
            let name = uiLabel(key)
            text(name, in: line, size: 11, color: NSColor(settings.tint(key)), weight: .semibold)
            let w = (name as NSString).size(withAttributes: [.font: NSFont.systemFont(ofSize: 11, weight: .semibold)]).width
            line.origin.x += ceil(w) + 7
            line.size.width -= ceil(w) + 7
        }
        for key in node.alternatives where line.width >= 7 {
            NSColor(settings.tint("target:" + key)).setFill()
            NSBezierPath(ovalIn: CGRect(x: line.minX, y: line.minY + 3, width: 7, height: 7)).fill()
            line.origin.x += 11
            line.size.width -= 11
        }
        if node.alternatives.count == 1 && line.width >= 30 {
            text(node.alternatives[0], in: line, size: 11, color: .secondaryLabelColor)
        }
        if !pins.isEmpty {
            text(ui("Pinned") + " · " + pins, in: field(91, 13), size: 10, color: .secondaryLabelColor)
        }
        for output in [false, true] {
            let p = port(rect, output: output)
            let armed = output ? source == node.id : !source.isEmpty && source != node.id
            let circle = NSBezierPath(ovalIn: CGRect(x: p.x - 6, y: p.y - 6, width: 12, height: 12))
            (output ? NSColor.controlAccentColor : NSColor.controlBackgroundColor).setFill()
            circle.fill()
            (armed || output ? NSColor.controlAccentColor : NSColor.secondaryLabelColor).setStroke()
            circle.lineWidth = armed ? 2.5 : 1
            circle.stroke()
            (output ? NSColor.controlBackgroundColor : NSColor.controlAccentColor).setFill()
            NSBezierPath(ovalIn: CGRect(x: p.x - 2, y: p.y - 2, width: 4, height: 4)).fill()
        }
    }

    override func draw(_ dirtyRect: NSRect) {
        NSColor.underPageBackgroundColor.setFill()
        bounds.fill()
        guard let editor else { return }
        guard scene != nil, !editor.value.graph.nodes.isEmpty else {
            let key = scene == nil ? "Workflow layout unavailable" : "Add a node to start the workflow"
            let attrs: [NSAttributedString.Key: Any] = [.foregroundColor: NSColor.secondaryLabelColor, .font: NSFont.systemFont(ofSize: 14)]
            let label = NSAttributedString(string: ui(key), attributes: attrs)
            label.draw(at: CGPoint(x: bounds.midX - label.size().width / 2, y: bounds.midY - 9))
            return
        }
        NSGraphicsContext.saveGraphicsState()
        defer { NSGraphicsContext.restoreGraphicsState() }
        var transform = AffineTransform(translationByX: camera.offset.x, byY: camera.offset.y)
        transform.scale(camera.scale)
        (transform as NSAffineTransform).concat()
        let viewport = visible.insetBy(dx: -8, dy: -8)
        let nodes = editor.value.graph.nodes
        let neutral = NSColor.underPageBackgroundColor.blended(withFraction: 0.52, of: .labelColor) ?? .secondaryLabelColor
        for highlight in [false, true] {
            for wire in wires where wire.link.touches(editor.selected) == highlight {
                let link = wire.link
                guard wire.bounds.intersects(viewport) || (position != nil && link.touches(moving ?? "")) else { continue }
                drawLink(wire, color: highlight ? .controlAccentColor : neutral, highlighted: highlight,
                         replacing: link.from == editor.source && link.to == editor.replacing)
            }
        }
        if let pointer, let rect = frame(for: editor.source) {
            stroke([port(rect, output: true), pointer], .controlAccentColor, width: 2, dashed: true)
        }
        for selected in [false, true] {
            for node in nodes where (node.id == editor.selected) == selected {
                guard let rect = frame(for: node.id), rect.intersects(viewport) else { continue }
                drawCard(node, in: rect, selected: selected, source: editor.source)
            }
        }
    }
}
