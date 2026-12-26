import SwiftUI
import SlexUi

struct Workflow: View {
    @Environment(Panel.self) var p
    @Binding var entry: Doc
    @ObservedObject var editor: EditorSession
    @Environment(\.slexMotion) private var motion
    @State private var selection: Int

    init(entry: Binding<Doc>, editor: EditorSession) {
        _entry = entry
        self.editor = editor
        // A pending ID can block navigation. Reopen its inspector with the draft.
        let pending = editor.rename.flatMap { rename in
            editor.draft["graph"]["nodes"].list.firstIndex { $0["id"].str == rename.source }
        }
        _selection = State(initialValue: pending ?? -1)
    }

    var graph: Binding<Doc> { $entry["graph"] }
    var nodes: [Doc] { entry["graph"]["nodes"].list }
    var multi: Bool { entry["graph"]["kind"].str == "multi" }

    // -1 shows workflow properties. Undo and variant changes may replace all steps.
    static func selectedStep(_ selection: Int, in nodes: [Doc]) -> Int {
        guard selection >= 0, !nodes.isEmpty else { return -1 }
        return nodes.indices.contains(selection) ? selection : 0
    }

    var current: Int { Self.selectedStep(selection, in: nodes) }
    var selected: Binding<Int> {
        Binding(get: { current }, set: { if editor.commitID() { selection = $0 } })
    }
    var node: Binding<Doc> {
        let index = current
        return Binding(get: { entry["graph"]["nodes"][index] },
                       set: { entry.updateStep(at: index, with: $0) })
    }

    var body: some View {
        HSplitView {
            VStack(spacing: 0) {
                inspectorHeader
                SlexDivider()
                Form {
                    if nodes.indices.contains(current) {
                        NodeFields(node: node, editor: editor)
                        Button(p.t("Remove step", "Удалить шаг"), systemImage: "trash", role: .destructive) {
                            if Self.removeStep(current, from: editor) { selection = -1 }
                        }.buttonStyle(SlexActionStyle(.destructive))
                    } else {
                        properties
                    }
                }
                .formStyle(.grouped)
                .scrollContentBackground(.hidden)
                .id(current)
                .modifier(LibraryArrival(selection: String(current)))
            }
            .frame(minWidth: 308, idealWidth: 338, maxWidth: 360)
            .background(.primary.opacity(0.022))
            VStack(spacing: 0) {
                canvasHeader
                SlexDivider()
                if multi {
                    WorkflowSet(editor: editor, members: graph["workflows"])
                } else {
                    GraphCanvas(editor: editor, current: selected)
                }
            }.frame(minWidth: 320, maxWidth: .infinity, maxHeight: .infinity)
        }
        .onChange(of: nodes.count) { selection = current }
    }

    private var inspectorHeader: some View {
        HStack(spacing: 10) {
            if multi {
                Label(p.t("Set settings", "Параметры набора"), systemImage: "slider.horizontal.3")
                    .font(SlexType.section)
                Spacer()
            } else {
                let title = p.t("Workflow settings", "Параметры сценария")
                Menu {
                    Picker(p.t("Inspector", "Параметры"), selection: selected) {
                        Text(title).tag(-1)
                        if !nodes.isEmpty { Divider() }
                        ForEach(nodes.indices, id: \.self) { i in
                            Text(nodes[i]["id"].str).tag(i)
                        }
                    }.pickerStyle(.inline)
                } label: {
                    HStack(spacing: 8) {
                        Image(systemName: current < 0 ? "slider.horizontal.3" : "square.dashed.inset.filled")
                            .contentTransition(motion.enabled ? .symbolEffect(.replace) : .identity)
                        Text(current < 0 ? title : nodes[current]["id"].str)
                            .lineLimit(1).truncationMode(.middle)
                        Image(systemName: "chevron.up.chevron.down").font(.caption2)
                            .foregroundStyle(SlexInk.secondary)
                    }
                    .font(SlexType.section)
                    .frame(minHeight: 32)
                    .padding(.horizontal, 6)
                }
                .menuStyle(.button).menuIndicator(.hidden)
                .buttonStyle(SlexActionStyle(.row))
                Spacer(minLength: 0)
                if current >= 0 {
                    Button(p.t("Workflow settings", "Параметры сценария"), systemImage: "slider.horizontal.3") {
                        selected.wrappedValue = -1
                    }.buttonStyle(SlexActionStyle(.icon))
                        .accessibilityLabel(p.t("Workflow settings", "Параметры сценария")).help(p.t("Workflow settings", "Параметры сценария"))
                }
            }
        }
        .padding(.horizontal, 14).frame(height: 52)
    }

    private var canvasHeader: some View {
        HStack(spacing: 8) {
            if multi {
                Text(p.t("Available workflows", "Доступные сценарии")).font(SlexType.section)
            } else {
                Text(p.t("Steps", "Шаги")).font(SlexType.section)
                CountText(nodes.count).font(SlexType.section).foregroundStyle(SlexInk.secondary)
            }
            Spacer(minLength: 0)
            ViewThatFits(in: .horizontal) {
                validate.buttonStyle(SlexActionStyle(.regular)).fixedSize()
                validate.buttonStyle(SlexActionStyle(.icon))
            }
            if !multi {
                Button(p.t("Add step", "Добавить шаг"), systemImage: "plus", action: addStep)
                    .buttonStyle(SlexActionStyle(.regular)).fixedSize()
                    .disabled(!editor.validID || nodes.count >= 100)
                    .accessibilityIdentifier("workflow.addStep")
            }
        }.padding(.horizontal, 14).frame(height: 52)
    }

    private var validate: some View {
        Button(p.t("Validate", "Проверить"), systemImage: "checkmark.circle") {
            if editor.commitID() { p.send("check", ["graph": editor.submission["graph"]]) }
        }.disabled(!editor.validID).accessibilityLabel(p.t("Validate", "Проверить")).help(p.t("Validate", "Проверить"))
    }

    static func removeStep(_ index: Int, from editor: EditorSession) -> Bool {
        guard !editor.busy, editor.draft["graph"]["nodes"].list.indices.contains(index) else { return false }
        editor.rename = nil
        var next = editor.draft
        next.updateStep(at: index, with: nil)
        editor.edit(next)
        return true
    }

    private func addStep() {
        if let index = Self.appendStep(to: editor) { selection = index }
    }

    static func appendStep(to editor: EditorSession) -> Int? {
        guard !editor.busy, editor.commitID() else { return nil }
        // Committing an ID can replace the draft before the view refreshes.
        var next = editor.draft
        let nodes = next["graph"]["nodes"].list
        guard nodes.count < 100 else { return nil }
        var n = nodes.count + 1
        while nodes.contains(where: { $0["id"].str == "step-\(n)" }) { n += 1 }
        let index = nodes.count
        let id = "step-\(n)"
        // Preserve the graph under the pointer when the new step adds a root.
        GraphCanvas.savePositions(GraphCanvas.points(in: next), in: &next)
        next["layout"][id] = GraphCanvas.nextPosition(in: next)
        next["graph"]["nodes"].list.append(.object([
            "id": .string(id), "phase": .string("investigate"), "independent": .bool(true)
        ]))
        editor.edit(next)
        return index
    }

    @ViewBuilder private var properties: some View {
        Section {
            TextField("ID", text: $editor.key)
            if !editor.key.isEmpty && !Doc.validStepID(editor.key) { InvalidIdentifier() }
            TextField(p.t("Name", "Название"), text: $entry["name"].text)
            WorkflowText(label: p.t("Description", "Описание"), value: graph["description"].text)
            Toggle(p.t("Install command", "Установить команду"), isOn: $entry["installed"].toggle)
            if !entry["conflict_name"].str.isEmpty && editor.original == editor.key {
                Text(p.t("Command", "Команда") + " · $" + entry["conflict_name"].str)
                    .font(SlexType.identifier).foregroundStyle(SlexInk.secondary)
            }
        }
        Section(p.t("Limits", "Ограничения")) { Limits(doc: graph) }
        if !entry["variants"].list.isEmpty {
            Section(p.t("Variants", "Варианты")) {
                ForEach(entry["variants"].list.indices, id: \.self) { i in
                    let variant = entry["variants"][i]
                    VStack(alignment: .leading, spacing: 7) {
                        Text(p.t("Variant", "Вариант") + " \(i + 1)").font(SlexType.section)
                        if !variant["description"].str.isEmpty {
                            Text(variant["description"].str).font(SlexType.detail)
                        }
                        HStack {
                            let isSet = variant["kind"].str == "multi"
                            Text((isSet ? p.t("Workflows", "Сценарии") : p.t("Steps", "Шаги"))
                                + " · \(variant[isSet ? "workflows" : "nodes"].list.count)")
                                .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                            Spacer(minLength: 0)
                            Button(p.t("View JSON", "Посмотреть JSON"), systemImage: "doc.text.magnifyingglass") {
                                p.report = variant.formatted
                            }.buttonStyle(SlexActionStyle(.icon)).accessibilityLabel(p.t("View JSON", "Посмотреть JSON")).help(p.t("View JSON", "Посмотреть JSON"))
                            Button(p.t("Choose", "Выбрать"), systemImage: "checkmark") {
                                var next = entry
                                next["graph"] = variant
                                next["variants"] = .array([])
                                entry = next
                            }.buttonStyle(SlexActionStyle())
                        }
                    }.padding(.vertical, 4)
                }
            }
        }
    }
}

struct WorkflowText: View {
    let label: String
    @Binding var value: String
    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(label).font(SlexType.detail).foregroundStyle(SlexInk.secondary)
            TextField(label, text: $value, axis: .vertical)
                .labelsHidden().textFieldStyle(.plain).multilineTextAlignment(.leading)
                .lineLimit(1...8).frame(maxWidth: .infinity, alignment: .leading)
        }.padding(.vertical, 3)
    }
}

// An AppKit mouse sequence stays with the original node even while SwiftUI
// repositions it. Window coordinates avoid adding the live offset twice.
final class NodeMouseView: NSView {
    override var intrinsicContentSize: NSSize { NSSize(width: 136, height: 56) }
    var began: (Bool) -> Bool = { _ in false }
    var changed: (CGSize) -> Void = { _ in }
    var ended: (CGSize?) -> Void = { _ in }
    private var start: NSPoint?

    static let extra: CGFloat = 12
    override var mouseDownCanMoveWindow: Bool { false }
    override var acceptsFirstResponder: Bool { true }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

    // Only the output port owns the extra strip below the card.
    var port: CGPoint { CGPoint(x: bounds.midX, y: Self.extra) }
    private func atPort(_ point: CGPoint) -> Bool {
        let radius = min(Self.extra, (bounds.height - Self.extra) / 3)
        return hypot(point.x - port.x, point.y - port.y) <= radius
    }
    override func hitTest(_ point: NSPoint) -> NSView? {
        let local = convert(point, from: superview)
        return local.y >= Self.extra || atPort(local) ? super.hitTest(point) : nil
    }
    override func mouseDown(with event: NSEvent) {
        let local = convert(event.locationInWindow, from: nil)
        let connecting = atPort(local)
        guard began(connecting) else { return }
        window?.makeFirstResponder(self)
        start = connecting ? convert(port, to: nil) : event.locationInWindow
    }
    override func mouseDragged(with event: NSEvent) {
        guard let start else { return }
        changed(Self.translation(from: start, to: event.locationInWindow))
    }
    override func mouseUp(with event: NSEvent) {
        guard let start else { return }
        self.start = nil
        let delta = Self.translation(from: start, to: event.locationInWindow)
        ended(abs(delta.width) < 3 && abs(delta.height) < 3 ? nil : delta)
    }
    static func translation(from: NSPoint, to: NSPoint) -> CGSize {
        CGSize(width: to.x - from.x, height: from.y - to.y)
    }
}

struct NodeMouseArea: NSViewRepresentable {
    let began: (Bool) -> Bool
    let changed: (CGSize) -> Void
    let ended: (CGSize?) -> Void
    func makeNSView(context: Context) -> NodeMouseView { NodeMouseView() }
    func sizeThatFits(_ proposal: ProposedViewSize, nsView: NodeMouseView, context: Context) -> CGSize? {
        proposal.replacingUnspecifiedDimensions()
    }
    func updateNSView(_ view: NodeMouseView, context: Context) {
        view.began = began
        view.changed = changed
        view.ended = ended
    }
}
