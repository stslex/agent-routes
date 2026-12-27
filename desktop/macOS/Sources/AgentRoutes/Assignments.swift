import SwiftUI
import SlexUi

extension Doc {
    // Dictionaries of Int or String do not accept null members in Rust.
    mutating func setMember(_ key: String, to value: Doc?) {
        var next = fields
        next[key] = value
        self = .object(next)
    }

    static let phases = ["investigate", "implement", "review"]

    static func groupName(_ text: String) -> String {
        text.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    // The engine matches group limits literally. Trim edited names on submission
    // so people can still type multi-word names and retain existing assignments.
    func normalizingGroups(since saved: Doc) -> Doc {
        let members = saved["participants"].list + saved["graph"]["nodes"].list.flatMap { $0["participants"].list }
        let original = Dictionary(members.map { ($0["id"].str, $0["group"]) }, uniquingKeysWith: { first, _ in first })
        func normalized(_ person: Doc) -> Doc {
            let group = person["group"]
            guard group != original[person["id"].str] else { return person }
            let name = Self.groupName(group.str)
            guard name != group.str else { return person }
            var updated = person
            updated["group"] = name.isEmpty ? .null : .string(name)
            return updated
        }

        var result = self
        if !self["participants"].list.isEmpty {
            result["participants"] = .array(self["participants"].list.map(normalized))
        }
        let nodes = self["graph"]["nodes"].list
        for i in nodes.indices where !nodes[i]["participants"].list.isEmpty {
            result["graph"]["nodes"][i]["participants"] = .array(nodes[i]["participants"].list.map(normalized))
        }
        return result
    }

    func levels(for model: String) -> [String] {
        let options = self["model_levels"][model]
        return (options == .null ? self["levels"] : options).list.map(\.str)
    }

    func effort(for phase: String) -> String {
        let override = self["phase_effort"][phase].str
        return override.isEmpty ? self["effort"].str : override
    }

    func allowedEfforts(in models: Doc) -> [String] {
        let allowed = self["levels"].list
        return models.levels(for: self["model"].str).filter { allowed.isEmpty || allowed.contains(.string($0)) }
    }

    func permits(phase: String) -> Bool {
        self["phases"].list.isEmpty || self["phases"].list.contains(.string(phase))
    }

    func unavailablePhases(in models: Doc) -> [String] {
        let levels = allowedEfforts(in: models)
        return Self.phases.filter { phase in
            let selected = effort(for: phase)
            return permits(phase: phase) && (levels.isEmpty || !selected.isEmpty && !levels.contains(selected))
        }
    }
}

struct Limits: View {
    @Environment(Panel.self) private var p
    @Binding var doc: Doc
    @State private var newGroup = ""

    private var group: String { Doc.groupName(newGroup) }
    private var duplicate: Bool { doc["groups"].fields[group] != nil }

    var body: some View {
        LimitField(label: p.t("Parallel tasks", "Параллельно"), value: $doc["limit"])
        LimitField(label: p.t("Calls", "Вызовы"), value: $doc["calls"])
        Text(p.t("0 removes the limit.", "0 снимает ограничение."))
            .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
        DisclosureGroup(p.t("Group limits", "Лимиты групп") + " · \(doc["groups"].fields.count)") {
            ForEach(doc["groups"].fields.keys.sorted(), id: \.self) { name in
                HStack {
                    LimitField(label: name, value: $doc["groups"][name], minimum: 1)
                    Button(role: .destructive) {
                        doc["groups"].setMember(name, to: nil)
                    } label: { Label(p.t("Remove limit", "Удалить лимит"), systemImage: "minus.circle") }
                    .buttonStyle(SlexActionStyle(.icon))
                }
            }
            HStack {
                TextField(p.t("Group", "Группа"), text: $newGroup)
                Button(p.t("Add", "Добавить"), systemImage: "plus") {
                    doc["groups"][group] = .number(1)
                    newGroup = ""
                }.buttonStyle(SlexActionStyle()).controlSize(.small)
                    .disabled(group.isEmpty || duplicate)
            }
            Text(duplicate ? p.t("This group already has a limit.", "Для группы уже задан лимит.")
                : p.t("Use the group name from the participant’s advanced settings.",
                      "Укажите группу из дополнительных настроек участника."))
                .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
        }
    }
}

private struct LimitField: View {
    let label: String
    @Binding var value: Doc
    var minimum = 0
    private var number: Binding<Int> {
        Binding(get: { value.int }, set: {
            guard (minimum...Int(UInt32.max)).contains($0) else { return }
            value = $0 == 0 ? .null : .number($0)
        })
    }

    var body: some View {
        HStack {
            Text(label).lineLimit(1).truncationMode(.middle).help(label)
            Spacer(minLength: 4)
            TextField(label, value: number, format: .number.grouping(.never))
                .labelsHidden().multilineTextAlignment(.trailing).monospacedDigit().frame(width: 92)
                .textFieldStyle(.roundedBorder)
            Stepper(label, value: number, in: minimum...Int(UInt32.max)).labelsHidden()
        }
    }
}

struct Participants: View {
    @Environment(Panel.self) private var p
    @Binding var rows: Doc
    var phase: String? = nil
    @State private var selected = ""
    private var index: Int { rows.list.firstIndex(where: { $0["id"].str == selected }) ?? 0 }
    private var keys: [String] { p.catalog["targets"].fields.keys.sorted() }

    private func move(_ step: Int) {
        let i = index
        guard rows.list.indices.contains(i + step) else { return }
        selected = rows[i]["id"].str
        rows.list.swapAt(i, i + step)
    }

    private func title(_ i: Int) -> String {
        let row = rows[i]
        let integration = row["integration"].str
        let name = p.catalog["targets"][integration]["name"].str
        return !row["name"].str.isEmpty ? row["name"].str : name.isEmpty ? integration : name
    }

    var body: some View {
        Section(p.t("Participants", "Участники") + " · \(rows.list.count)") {
            if keys.isEmpty {
                Text(p.t("Create an integration to add participants.", "Создайте интеграцию, чтобы добавить участника."))
                    .foregroundStyle(SlexInk.caution)
            }
            if !rows.list.isEmpty {
                if phase == nil && rows.list.count <= 6 {
                    memberList
                } else {
                    Picker(p.t("Assignment", "Назначение"), selection: Binding(
                        get: { rows[index]["id"].str }, set: { selected = $0 }
                    )) {
                        ForEach(rows.list.indices, id: \.self) { i in
                            Text("\(i + 1) · " + title(i)).tag(rows[i]["id"].str)
                        }
                    }
                }
            }
            controls
            if !rows.list.isEmpty {
                ParticipantFields(person: $rows[index], keys: keys, phase: phase)
                    .id(rows[index]["id"].str)
            }
        }
    }

    private var memberList: some View {
        VStack(spacing: 2) {
            ForEach(rows.list.indices, id: \.self) { i in
                let member = rows[i]
                let target = p.catalog["targets"][member["integration"].str]
                let client = IntegrationKind(rawValue: target["kind"].str) ?? .codex
                Button { selected = member["id"].str } label: {
                    HStack(spacing: 10) {
                        StatusGlyph(client.symbol, tint: client.tint)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(title(i)).font(SlexType.rowTitle)
                            if !member["specialization"].str.isEmpty {
                                Text(member["specialization"].str).font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                            }
                        }
                        Spacer(minLength: 4)
                        Text([member["model"].str, member["effort"].str].filter { !$0.isEmpty }.joined(separator: " · "))
                            .font(SlexType.detail).foregroundStyle(SlexInk.secondary).truncationMode(.middle)
                        Image(systemName: "checkmark").foregroundStyle(SlexInk.accent).opacity(i == index ? 1 : 0)
                    }
                    .lineLimit(1).padding(.horizontal, 10)
                    .frame(maxWidth: .infinity).frame(height: 50).contentShape(Rectangle())
                }
                .buttonStyle(SlexActionStyle(.row))
                .accessibilityAddTraits(i == index ? .isSelected : [])
            }
        }
        .background(alignment: .top) {
            SlexListSelection(index: index, rowHeight: 50, spacing: 2)
        }
    }

    private var controls: some View {
        HStack(spacing: 5) {
            Button(p.t("Add participant", "Добавить участника"), systemImage: "plus") {
                guard let key = keys.first else { return }
                let id = Doc.id()
                rows.list.append(.object(["id": id, "integration": .string(key)]))
                selected = id.str
            }.disabled(keys.isEmpty).accessibilityLabel(p.t("Add participant", "Добавить участника")).help(p.t("Add participant", "Добавить участника"))
            Button(p.t("Duplicate", "Дублировать"), systemImage: "plus.square.on.square") {
                let i = index
                rows.duplicate(i)
                selected = rows[i + 1]["id"].str
            }.disabled(rows.list.isEmpty).accessibilityLabel(p.t("Duplicate", "Дублировать")).help(p.t("Duplicate", "Дублировать"))
            Button(p.t("Move up", "Выше"), systemImage: "arrow.up") { move(-1) }
                .disabled(index == 0).accessibilityLabel(p.t("Move up", "Выше")).help(p.t("Move up", "Выше"))
            Button(p.t("Move down", "Ниже"), systemImage: "arrow.down") { move(1) }
                .disabled(index + 1 >= rows.list.count).accessibilityLabel(p.t("Move down", "Ниже")).help(p.t("Move down", "Ниже"))
            Spacer()
            Button(role: .destructive) {
                let i = index
                guard rows.list.indices.contains(i) else { return }
                rows.list.remove(at: i)
                selected = rows[min(i, rows.list.count - 1)]["id"].str
            } label: { Label(p.t("Remove participant", "Удалить участника"), systemImage: "trash") }
            .disabled(rows.list.isEmpty).accessibilityLabel(p.t("Remove participant", "Удалить участника")).help(p.t("Remove participant", "Удалить участника"))
        }.buttonStyle(SlexActionStyle(.icon)).controlSize(.small)
    }
}

private struct ParticipantFields: View {
    @Environment(Panel.self) private var p
    @Binding var person: Doc
    let keys: [String]
    let phase: String?
    @State private var options = Doc.null
    @State private var failure = ""
    @State private var loaded: [Doc] = []

    private var levels: [String] { person.allowedEfforts(in: options) }
    private var visible: Bool { p.tab == (phase == nil ? 1 : 2) }
    private var request: [Doc] { [person["integration"], p.revision] }

    var body: some View {
        Group {
            Picker(p.t("Integration", "Интеграция"), selection: $person["integration"].text) {
                if !keys.contains(person["integration"].str) {
                    Text(p.t("Missing", "Отсутствует") + " · " + person["integration"].str).tag(person["integration"].str)
                }
                ForEach(keys, id: \.self) { Text($0) }
            }
            TextField(p.t("Display name", "Имя"), text: $person["name"].text)
            TextField(p.t("Specialization", "Специализация"), text: $person["specialization"].text)
            ModelField(model: $person["model"].optional, choices: options["models"].list.map(\.str))
            effort(p.t("Effort", "Усилие"), value: $person["effort"].optional)
            TextField(p.t("Instructions", "Инструкции"), text: $person["instructions"].text, axis: .vertical)
                .lineLimit(1...8)
            warnings
            DisclosureGroup(p.t("Advanced", "Дополнительно")) {
                TextField(p.t("Group", "Группа"), text: $person["group"].optional)
                filters
                Text(p.t("Effort by phase", "Усилие по этапам")).font(SlexType.section)
                ForEach(Doc.phases, id: \.self) { phase in
                    effort(p.label(phase), value: Binding(
                        get: { person["phase_effort"][phase].str },
                        set: { person["phase_effort"].setMember(phase, to: $0.isEmpty ? nil : .string($0)) }
                    ), inherit: true)
                }
            }
        }.task(id: request + [.bool(visible)]) {
            let source = request
            // A catalog refresh in Integrations does not change the saved revision.
            let key = person["integration"].str
            guard visible, loaded != source || p.catalog["targets"][key]["kind"].str == "agy" else { return }
            loaded = []
            options = .null
            failure = ""
            guard keys.contains(key) else { return }
            do {
                try await Task.sleep(for: .milliseconds(150))
                let result = try await p.integrationModels(for: p.catalog["targets"][key], key: key)
                if !Task.isCancelled {
                    loaded = source
                    options = result
                }
            } catch {
                if !Task.isCancelled { failure = p.message(error.localizedDescription) }
            }
        }
    }

    private func effort(_ label: String, value: Binding<String>, inherit: Bool = false) -> some View {
        let fallback = person["effort"].str
        let lead = p.t("Lead decides", "Решает ведущий")
        return Picker(label, selection: value) {
            Text(inherit ? p.t("Inherit · ", "Общее · ") + (fallback.isEmpty ? lead : fallback) : lead).tag("")
            let current = value.wrappedValue
            if !current.isEmpty && !levels.contains(current) {
                Text(options == .null ? current : current + p.t(" · unsupported", " · недоступно")).tag(current)
            }
            ForEach(levels, id: \.self) { Text($0) }
        }
    }

    @ViewBuilder private var filters: some View {
        Text(p.t("Allowed phases", "Доступные этапы")).font(SlexType.section)
        ForEach(Doc.phases, id: \.self) { phase in
            Toggle(p.label(phase), isOn: $person["phases"].includes(phase))
        }
        Text(p.t("Allowed effort levels", "Допустимые уровни усилия")).font(SlexType.section)
        let supported = options.levels(for: person["model"].str)
        let saved = person["levels"].list.map(\.str)
        ForEach(supported + saved.filter { !supported.contains($0) }, id: \.self) { level in
            Toggle(level + (options == .null || supported.contains(level) ? "" : p.t(" · unsupported", " · недоступно")),
                   isOn: $person["levels"].includes(level))
        }
        Text(p.t("An empty list allows all options. A phase override takes priority over general effort.",
                 "Пустой список разрешает все варианты. Настройка этапа важнее общего усилия."))
            .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
    }

    @ViewBuilder private var warnings: some View {
        if !failure.isEmpty { warning(failure) }
        if let phase, !person.permits(phase: phase) {
            warning(p.t("This step’s phase is excluded.", "Этап этого шага исключён в настройках участника."))
        }
        if options != .null {
            if !options["available"].yes {
                warning(p.t("The client executable was not found.", "Не найдена программа клиента."))
            }
            let conflicts = person.unavailablePhases(in: options)
            if !conflicts.isEmpty {
                warning(p.t("Model or effort limits exclude ", "Модель или ограничения усилия исключают этапы ")
                    + conflicts.map { p.label($0) }.joined(separator: ", "))
            }
        }
    }

    private func warning(_ text: String) -> some View {
        Label(text, systemImage: "exclamationmark.triangle")
            .font(SlexType.detail).foregroundStyle(SlexInk.caution)
    }
}
