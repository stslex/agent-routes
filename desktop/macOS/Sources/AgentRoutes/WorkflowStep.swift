import SwiftUI
import SlexUi

/// Links that would introduce a cycle cannot be added. Existing broken links
/// stay visible so an imported draft can always be repaired in the inspector.
struct WorkflowDependencies {
    let choices: [String]
    let descendants: Set<String>
    let missing: Set<String>
    let included: Set<String>
    private let stepID: String

    init(step: Doc, nodes: [Doc]) {
        let source = step["id"].str
        stepID = source
        included = Set(step["requires"].list.map(\.str))
        var children: [String: [String]] = [:]
        for node in nodes {
            for parent in node["requires"].list {
                children[parent.str, default: []].append(node["id"].str)
            }
        }
        var pending = [source]
        var visited = Set<String>()
        while let next = pending.popLast() {
            if visited.insert(next).inserted {
                pending += children[next, default: []]
            }
        }
        descendants = visited
        var seen = Set([source])
        let others = nodes.map { $0["id"].str }.filter { seen.insert($0).inserted }
        missing = included.subtracting(others)
        choices = others + missing.sorted()
    }

    func canAdd(_ prerequisiteID: String) -> Bool {
        choices.contains(prerequisiteID) && !descendants.contains(prerequisiteID)
            && !missing.contains(prerequisiteID) && !included.contains(prerequisiteID)
    }

    /// The inspector and canvas share one edit so undo also restores a review's input.
    @discardableResult
    func set(_ prerequisiteID: String, included: Bool, on step: inout Doc) -> Bool {
        guard step["id"].str == stepID else { return false }
        let id = Doc.string(prerequisiteID)
        var required = step["requires"].list
        guard required.contains(id) != included else { return false }
        if included {
            guard canAdd(prerequisiteID) else { return false }
            required.append(id)
        } else {
            required.removeAll { $0 == id }
            if step["reviews"] == id { step["reviews"] = .null }
        }
        step["requires"] = .array(required)
        return true
    }
}

struct NodeFields: View {
    @Environment(Panel.self) var p
    @Environment(\.slexMotion) private var motion
    @Binding var node: Doc
    @ObservedObject var editor: EditorSession
    @FocusState private var editingID: Bool

    var body: some View {
        Section {
            if node["legacy_native"].yes && !node["lead"].yes && node["routes"].list.isEmpty && node["participants"].list.isEmpty {
                Text(p.t("Legacy native step · assign an executor","Старый шаг native · назначьте исполнителя")).foregroundStyle(SlexInk.caution)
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
                    .foregroundStyle(SlexInk.caution)
            }
            Picker(p.t("Phase","Этап"),selection:$node["phase"].text) {
                ForEach(Doc.phases, id: \.self) { Text(p.label($0)).tag($0) }
            }
            Text(phaseHint).font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                .fixedSize(horizontal: false, vertical: true)
            WorkflowText(label: p.t("Outcome", "Результат"), value: $node["outcome"].text)
            WorkflowText(label: p.t("Acceptance criteria", "Критерии приёмки"), value: $node["acceptance"].text)
            if node["phase"].str == "review" {
                Toggle(p.t("Independent review","Независимая проверка"),isOn:$node["independent"].toggle)
            }
        }
        dependencies
        assignments
        Participants(rows: $node["participants"], phase: node["phase"].str)
        Section(p.t("Files", "Файлы")) {
            Toggle(p.t("Require project and full diff", "Весь проект и полный diff"),
                   isOn: $node["project_with_diff"].toggle)
                .disabled(!node["project_with_diff"].yes && !node["reads"].list.isEmpty)
            if node["project_with_diff"].yes {
                Text(p.t("Each worker needs a filtered project copy and diff. Its provider may receive their contents. Edit permissions are separate.",
                         "Каждому исполнителю нужны отфильтрованная копия проекта и diff. Их содержимое может получить провайдер. Права на правки задаются отдельно."))
                    .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
            } else {
                Paths(label: p.t("Files to read", "Доступно для чтения"), values: $node["reads"])
                if !node["reads"].list.isEmpty {
                    Text(p.t("Remove the read paths to select the whole project.", "Для доступа ко всему проекту уберите пути чтения."))
                        .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                }
            }
            if node["phase"].str == "implement" {
                Toggle(p.t("Lead chooses files to edit", "Файлы для правок выбирает ведущий"),
                       isOn: $node["host_paths"].toggle)
                if node["host_paths"].yes {
                    Text(p.t("At launch, the lead names the files or folders each participant may change in their patch.",
                             "При запуске ведущий указывает, в каких файлах или папках каждый участник может предложить изменения."))
                        .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                } else {
                    Paths(label: p.t("Allowed changes", "Где разрешены правки"), values: $node["writes"])
                    Text(p.t("A patch is a set of proposed changes. The lead can only assign edits within the listed files and folders.",
                             "Патч — это предложенные изменения. Ведущий может поручить правки только в указанных файлах и папках."))
                        .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                    if (!node["routes"].list.isEmpty || !node["participants"].list.isEmpty)
                        && node["writes"].list.allSatisfy({ $0.str.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }) {
                        Label(p.t("Add a file or folder, or let the lead choose.",
                                  "Добавьте файл или папку либо разрешите ведущему выбрать их."),
                              systemImage: "exclamationmark.triangle")
                            .font(SlexType.detail).foregroundStyle(SlexInk.caution)
                    }
                }
            }
            Text(p.t("Use paths relative to the project folder, like src or src/App.swift. Enter one per field without a trailing slash or wildcards.",
                     "Укажите пути от корня проекта, например src или src/App.swift. Каждый путь вводите отдельно, без / в конце и без масок."))
                .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
        }
    }

    private var phaseHint: String {
        switch node["phase"].str {
        case "implement":
            p.t("Participants prepare a patch in an isolated copy. The lead checks and applies it separately.",
                "Участники готовят правки в отдельной копии. Ведущий проверяет и применяет их отдельно.")
        case "review":
            p.t("Check the result against the acceptance criteria. Add a dependency to select a step for review.",
                "Сверьте результат с критериями приёмки. Добавьте зависимость, чтобы выбрать шаг для ревью.")
        default:
            p.t("Use this phase for research and planning. To split the work, add two steps and specify a separate outcome for each.",
                "Подходит для исследования и планирования. Их можно разделить на два шага и задать каждому свой результат.")
        }
    }

    @ViewBuilder private var dependencies: some View {
        let links = WorkflowDependencies(step: node, nodes: editor.draft["graph"]["nodes"].list)
        if !links.choices.isEmpty {
            let blocked = links.choices.filter { links.descendants.contains($0) && !links.included.contains($0) }
            Section(p.t("Run after", "Запустить после")) {
                ForEach(links.choices.filter { links.included.contains($0) || !links.descendants.contains($0) }, id: \.self) { id in
                    dependency(id, links: links)
                }
                if !blocked.isEmpty {
                    DisclosureGroup(p.t("Would create a cycle", "Создадут цикл") + " · \(blocked.count)") {
                        Text(p.t("These steps already depend on this step, directly or indirectly.",
                                 "Эти шаги уже зависят от текущего напрямую или через другие шаги."))
                            .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                        ForEach(blocked, id: \.self) { id in
                            Label(id, systemImage: "arrow.triangle.2.circlepath")
                                .font(SlexType.identifier).foregroundStyle(SlexInk.secondary)
                        }
                    }
                }
                if node["phase"].str == "review" && !node["requires"].list.isEmpty {
                    Picker(p.t("Review input", "Шаг для проверки"), selection: $node["reviews"].optional) {
                        Text(p.t("None", "Нет")).tag("")
                        ForEach(links.choices.filter(links.included.contains), id: \.self) { Text($0).tag($0) }
                    }
                }
            }
        }
    }

    private func dependency(_ id: String, links: WorkflowDependencies) -> some View {
        let selected = links.included.contains(id)
        let cycle = links.descendants.contains(id)
        let hint = selected ? p.t("Remove dependency", "Убрать зависимость") : p.t("Add dependency", "Добавить зависимость")
        return Button {
            var next = node
            if links.set(id, included: !selected, on: &next) { node = next }
        } label: {
            HStack(spacing: 8) {
                Image(systemName: selected ? "checkmark.circle.fill" : "plus.circle")
                    .foregroundStyle(selected ? SlexInk.accent : Color.secondary)
                    .contentTransition(motion.enabled ? .symbolEffect(.replace) : .identity)
                    .animation(motion.settle, value: selected)
                VStack(alignment: .leading, spacing: 2) {
                    Text(id).lineLimit(1).truncationMode(.middle)
                    if cycle || links.missing.contains(id) {
                        Text(cycle ? p.t("Circular dependency", "Циклическая зависимость")
                                   : p.t("Missing step", "Шаг отсутствует"))
                            .font(SlexType.detail).foregroundStyle(SlexInk.caution)
                    }
                }
                Spacer(minLength: 4)
                if selected { Image(systemName: "xmark").font(.caption).foregroundStyle(SlexInk.secondary) }
            }.padding(.horizontal, 9).frame(maxWidth: .infinity, minHeight: 32).contentShape(Rectangle())
                .background {
                    if selected { SlexGlass(in: SlexMetrics.rowShape, tint: SlexInk.accent.opacity(0.06)) }
                }
        }
        .buttonStyle(SlexActionStyle(.row))
        .accessibilityAddTraits(selected ? .isSelected : [])
        .accessibilityHint(hint).help(hint)
        .accessibilityIdentifier("workflow.requires." + id)
    }

    private var assignments: some View {
        let routes = p.catalog["routes"]
        let selected = node["routes"].list.map(\.str)
        let policy = p.teamPolicies[editor.original.isEmpty ? editor.key : editor.original]
        let delegated = policy != .null && (!selected.isEmpty || !node["participants"].list.isEmpty)
        let choices = Set(selected).union(routes.fields.keys).sorted()
        return Section(p.t("Lead and routes", "Ведущий и маршруты")) {
            if delegated {
                Text(p.t("Assign this step to the team. The lead needs your approval to take over.",
                         "Шаг выполняет команда. Перехват ведущим требует вашего согласия."))
                    .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                if node["phase"].str != "review" && policy.list.contains(node["id"]) {
                    Toggle(p.t("Allow skipping with a reason", "Разрешить пропуск с объяснением"), isOn: $node["lead"].toggle)
                }
            } else {
                Toggle(p.t("Lead in chat", "Ведущий в чате"), isOn: $node["lead"].toggle)
            }
            ForEach(choices, id: \.self) { id in
                let route = routes[id]
                let unavailable = route == .null || route["enabled"] == .bool(false)
                Toggle(isOn: $node["routes"].includes(id)) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text("$" + id).lineLimit(1).truncationMode(.middle)
                        if unavailable {
                            Text(route == .null ? p.t("Missing route", "Маршрут отсутствует")
                                                : p.t("Route disabled", "Маршрут выключен"))
                                .font(SlexType.detail).foregroundStyle(SlexInk.caution)
                        }
                    }
                }.disabled(unavailable && !selected.contains(id))
            }
        }
    }
}

/// One value per field keeps commas in file and directory names intact.
private struct Paths: View {
    @Environment(Panel.self) var p
    let label: String
    @Binding var values: Doc

    var body: some View {
        VStack(spacing: 8) {
            HStack {
                Text(label)
                Spacer()
                Button(p.t("Add path", "Добавить путь"), systemImage: "plus.circle") {
                    values.list.append(.string(""))
                }.buttonStyle(SlexActionStyle(.icon)).help(p.t("Add path", "Добавить путь"))
            }
            ForEach(values.list.indices, id: \.self) { i in
                HStack {
                    TextField(label, text: $values[i].text, prompt: Text("src"), axis: .vertical)
                        .labelsHidden().textFieldStyle(.roundedBorder)
                    Button(p.t("Remove path", "Убрать путь"), systemImage: "minus.circle", role: .destructive) {
                        if values.list.indices.contains(i) { values.list.remove(at: i) }
                    }.buttonStyle(SlexActionStyle(.icon)).help(p.t("Remove path", "Убрать путь"))
                }
            }
        }.padding(.vertical, 3)
    }
}
