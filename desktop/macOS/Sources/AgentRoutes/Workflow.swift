import SwiftUI
import RyokuDesign

struct Workflow: View {
    @EnvironmentObject var p: Panel
    @Binding var entry: Doc
    @ObservedObject var editor: EditorSession
    @State private var selection = 0
    var graph: Binding<Doc> { $entry["graph"] }
    var nodes: [Doc] { entry["graph"]["nodes"].list }
    // Undo, redo and variant selection can replace the graph under the inspector.
    static func selectedStep(_ selection: Int, in nodes: [Doc]) -> Int {
        nodes.indices.contains(selection) ? selection : 0
    }
    var current: Int { Self.selectedStep(selection, in: nodes) }
    var node: Binding<Doc> {
        let index = current
        return Binding(get: { entry["graph"]["nodes"][index] },
                       set: { entry.updateStep(at: index, with: $0) })
    }
    var multi: Bool { entry["graph"]["kind"].str == "multi" }
    var body: some View {
        Section {
            Picker(p.t("Type","Тип"),selection:graph["kind"].text) {
                Text(p.t("Workflow","Сценарий")).tag("workflow")
                Text(p.t("Multi-workflow","Набор сценариев")).tag("multi")
            }.disabled(!nodes.isEmpty || !entry["graph"]["workflows"].list.isEmpty)
            TextField(p.t("Description","Описание"),text:graph["description"].text,axis:.vertical)
            Toggle(p.t("Install command","Установить команду"),isOn:$entry["installed"].toggle)
            Limits(doc:graph)
            Button(p.t("Validate","Проверить")) {
                if editor.commitID() { p.send("check",["graph":editor.draft.normalizedPaths["graph"]]) }
            }.disabled(!editor.validID)
            ForEach(entry["variants"].list.indices,id:\.self) { i in
                HStack {
                    Button(p.t("Variant","Вариант")+" \(i+1)") { p.report = entry["variants"][i].formatted }
                    Button(p.t("Keep this one","Оставить этот")) {
                        editor.rename = nil
                        var next = entry
                        next["graph"] = entry["variants"][i]
                        next["variants"] = .array([])
                        entry = next
                    }
                }
            }
        }
        if multi {
            Section(p.t("Allowed workflows","Доступные сценарии")) {
                ForEach(editor.allowedWorkflows(in: p.catalog["workflows"]), id: \.self) { id in
                    Toggle("$"+id,isOn:graph["workflows"].includes(id))
                }
                ForEach(editor.unavailableWorkflows(in: p.catalog["workflows"]), id: \.self) { id in
                    Toggle("$" + id + p.t(" · unavailable", " · недоступен"),isOn:graph["workflows"].includes(id))
                }
            }
        } else {
            Section {
                HStack {
                    Button(p.t("Add step","Добавить шаг")) {
                        guard editor.commitID() else { return }
                        var n = nodes.count+1
                        while nodes.contains(where:{ $0["id"].str == "step-\(n)" }) { n += 1 }
                        entry["graph"]["nodes"].list.append(.object(["id":.string("step-\(n)"),"phase":.string("investigate"),"independent":.bool(true)]))
                        selection = nodes.count - 1
                    }
                    Button(p.t("Remove step","Удалить шаг")) {
                        editor.rename = nil
                        entry.updateStep(at: current, with: nil)
                        selection = 0
                    }.disabled(!nodes.indices.contains(current))
                }
                let selected = Binding(get: { current }, set: { if editor.commitID() { selection = $0 } })
                if !nodes.isEmpty {
                    Picker(p.t("Step", "Шаг"), selection: selected) {
                        ForEach(nodes.indices, id: \.self) { i in Text(nodes[i]["id"].str).tag(i) }
                    }
                }
                GraphCanvas(editor: editor, current: selected)
            }
            if nodes.indices.contains(current) {
                NodeFields(node:node, editor:editor, others:nodes.map { $0["id"].str }.filter { $0 != nodes[current]["id"].str })
                    .id(current)
            }
        }
    }
}

struct NodeFields: View {
    @EnvironmentObject var p: Panel
    @Binding var node: Doc
    @ObservedObject var editor: EditorSession
    @FocusState private var editingID: Bool
    let others: [String]
    var body: some View {
        Section {
            if node["legacy_native"].yes && !node["lead"].yes && node["routes"].list.isEmpty && node["participants"].list.isEmpty {
                Text(p.t("Legacy native step · assign an executor","Старый шаг native · назначьте исполнителя")).foregroundStyle(RyokuInk.caution)
            }
            let source = node["id"].str
            TextField("ID", text: Binding(
                get: { editor.rename?.source == source ? editor.rename?.text ?? source : source },
                set: { editor.stageID($0, for: source) }
            ))
            .focused($editingID)
            .onSubmit { editor.commitID() }
            .onChange(of: editingID) { if !editingID && editor.rename?.source == source { editor.commitID() } }
            if !editor.validID {
                Text(p.t("Use a unique ID starting with a–z, then a–z, 0–9 or -, up to 40 characters.",
                         "Укажите уникальный ID до 40 символов. Начните с a–z, далее допустимы a–z, 0–9 и дефис."))
                    .foregroundStyle(RyokuInk.caution)
            }
            Picker(p.t("Phase","Этап"),selection:$node["phase"].text) {
                ForEach(["investigate","implement","review"],id:\.self) { Text(p.label($0)).tag($0) }
            }
            TextField(p.t("Outcome","Результат"),text:$node["outcome"].text,axis:.vertical)
            TextField(p.t("Acceptance criteria","Критерии приёмки"),text:$node["acceptance"].text,axis:.vertical)
            Toggle(p.t("Lead in chat","Ведущий в чате"),isOn:$node["lead"].toggle)
            if node["phase"].str == "review" {
                Toggle(p.t("Independent review","Независимая проверка"),isOn:$node["independent"].toggle)
            }
            ForEach(others,id:\.self) { id in Toggle(p.t("After ","После ")+id,isOn:$node["requires"].includes(id)) }
            if node["phase"].str == "review" && !node["requires"].list.isEmpty {
                Picker(p.t("Review input", "Шаг для проверки"), selection: $node["reviews"].optional) {
                    Text(p.t("None", "Нет")).tag("")
                    ForEach(node["requires"].list.map(\.str), id: \.self) { Text($0).tag($0) }
                }
            }
            ForEach(p.catalog["routes"].fields.keys.sorted(),id:\.self) { id in Toggle("$"+id,isOn:$node["routes"].includes(id)) }
            Paths(label:p.t("Read paths","Чтение"),values:$node["reads"])
            if node["phase"].str == "implement" {
                Toggle(p.t("Lead chooses patch paths","Ведущий выбирает пути патча"),isOn:$node["host_paths"].toggle)
                if !node["host_paths"].yes {
                    Paths(label:p.t("Patch paths","Пути для патча"),values:$node["writes"])
                }
            }
        }
        Participants(rows:$node["participants"])
    }
}

struct Paths: View {
    let label: String
    @Binding var values: Doc
    var body: some View {
        TextField(label,text:Binding(get:{ values.list.map(\.str).joined(separator:",") },set:{ text in
            values = .array(text.components(separatedBy:",").map { .string($0) })
        })).onSubmit {
            values = .array(values.list.map { .string($0.str.trimmingCharacters(in:.whitespaces)) }.filter { !$0.str.isEmpty })
        }
    }
}

// An AppKit mouse sequence stays with the original node even while SwiftUI
// repositions it. Window coordinates avoid adding the live offset twice.
final class NodeMouseView: NSView {
    override var intrinsicContentSize: NSSize { NSSize(width: 136, height: 56) }
    var began: () -> Bool = { false }
    var changed: (CGSize) -> Void = { _ in }
    var ended: (CGSize?) -> Void = { _ in }
    private var start: NSPoint?

    override var mouseDownCanMoveWindow: Bool { false }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func mouseDown(with event: NSEvent) {
        start = began() ? event.locationInWindow : nil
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

private struct NodeMouseArea: NSViewRepresentable {
    let began: () -> Bool
    let changed: (CGSize) -> Void
    let ended: (CGSize?) -> Void
    func makeNSView(context: Context) -> NodeMouseView { NodeMouseView() }
    func updateNSView(_ view: NodeMouseView, context: Context) {
        view.began = began
        view.changed = changed
        view.ended = ended
    }
}

struct GraphCanvas: View {
    @EnvironmentObject var p: Panel
    @ObservedObject var editor: EditorSession
    @Binding var current: Int
    @State private var drag: Drag?
    @State private var offset = CGSize.zero
    static func position(_ origin: CGPoint, by translation: CGSize) -> CGPoint {
        CGPoint(x:max(68,origin.x+translation.width), y:max(28,origin.y+translation.height))
    }
    static func coordinates(_ origin: CGPoint, by translation: CGSize) -> Doc {
        let end = position(origin, by: translation)
        return .array([.number(Int(end.x.rounded())-68), .number(Int(end.y.rounded())-28)])
    }
    static func origin(_ i: Int, coords: Doc) -> CGPoint {
        return coords.list.count == 2 ? CGPoint(x:coords[0].int+68,y:coords[1].int+28)
            : CGPoint(x:85+(i%3)*160,y:40+(i/3)*86)
    }
    // The mouse area can receive a press while the ID field still has focus.
    // Resolve the node against the live draft after committing the rename.
    @MainActor struct Drag {
        let index: Int
        let id: String
        let origin: CGPoint

        init?(_ editor: EditorSession, index: Int) {
            guard !editor.busy, editor.draft["graph"]["nodes"].list.indices.contains(index),
                  editor.commitID() else { return nil }
            self.index = index
            id = editor.draft["graph"]["nodes"][index]["id"].str
            origin = GraphCanvas.origin(index, coords: editor.draft["layout"][id])
        }

        func finish(_ editor: EditorSession, delta: CGSize?) -> Bool {
            guard !editor.busy, editor.rename == nil,
                  editor.draft["graph"]["nodes"][index]["id"] == .string(id) else { return false }
            if let delta {
                var next = editor.draft
                next["layout"][id] = GraphCanvas.coordinates(origin, by: delta)
                editor.edit(next)
            }
            return true
        }
    }

    var body: some View {
        let nodes = editor.draft["graph"]["nodes"].list
        let layout = editor.draft["layout"]
        let points = nodes.enumerated().map { index, node in
            let id = node["id"].str
            if let drag, drag.index == index, drag.id == id { return Self.position(drag.origin, by: offset) }
            return Self.position(Self.origin(index, coords: layout[id]), by: .zero)
        }
        ScrollView([.horizontal,.vertical]) {
            ZStack(alignment:.topLeading) {
                Canvas { context,_ in
                    for i in nodes.indices {
                        for parent in nodes[i]["requires"].list {
                            guard let j = nodes.firstIndex(where:{ $0["id"] == parent }) else { continue }
                            var line = Path()
                            let a = points[j], b = points[i]
                            line.move(to:a); line.addLine(to:b)
                            let angle = atan2(b.y-a.y,b.x-a.x)
                            let edge = min(68/max(0.001,abs(cos(angle))),28/max(0.001,abs(sin(angle)))) + 3
                            let tip = CGPoint(x:b.x-edge*cos(angle), y:b.y-edge*sin(angle))
                            for turn in [-0.5, 0.5] {
                                line.move(to:tip)
                                line.addLine(to:CGPoint(x:tip.x-9*cos(angle+turn), y:tip.y-9*sin(angle+turn)))
                            }
                            context.stroke(line,with:.color(.secondary),lineWidth:1.5)
                        }
                    }
                }
                ForEach(nodes.indices,id:\.self) { i in
                    VStack { Text(nodes[i]["id"].str).bold().lineLimit(1); Text(p.label(nodes[i]["phase"].str)).font(.caption) }
                        .frame(width:136,height:56)
                        .background(current == i ? RyokuInk.accent.opacity(0.18) : Color.gray.opacity(0.12),in:RoundedRectangle(cornerRadius:12))
                        .background(.background, in: RoundedRectangle(cornerRadius: 12))
                        .overlay {
                            NodeMouseArea(began: {
                                let start = Drag(editor, index: i)
                                drag = start
                                offset = .zero
                                return start != nil
                            }, changed: { delta in
                                offset = delta
                            }, ended: { delta in
                                defer { drag = nil; offset = .zero }
                                guard let drag, drag.index == i, drag.finish(editor, delta: delta) else { return }
                                current = drag.index
                            })
                        }
                        .accessibilityElement(children: .combine)
                        .accessibilityAddTraits(.isButton)
                        .accessibilityAction { current = i }
                        .position(points[i])
                }
            }.frame(width:max(520,(points.map(\.x).max() ?? 0)+180),
                    height:max(160,(points.map(\.y).max() ?? 0)+110))
        }.frame(height:180)
    }
}
