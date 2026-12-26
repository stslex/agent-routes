import SwiftUI
import RyokuDesign

extension Panel {
    func message(_ text: String) -> String {
        guard t("en", "ru") == "ru" else { return text }
        let messages = [
            "No check yet": "Проверки ещё не было",
            "Checking GitHub…": "Проверяем GitHub…",
            "No newer build available.": "Установлена последняя версия.",
            "Downloading and verifying…": "Загружаем и проверяем…",
            "The update checksum did not match GitHub.": "Контрольная сумма обновления отличается от указанной на GitHub.",
            "GitHub is unavailable. Try again later.": "GitHub недоступен. Повторите попытку позже.",
            "No matching archive.": "Нет подходящего архива.",
            "Download failed.": "Ошибка загрузки.",
            "Wrong application or version in this release.": "Неверное приложение или версия в архиве.",
            "Could not unpack or verify the new app.": "Не удалось распаковать или проверить приложение.",
            "The update has a different signing identity.": "Подпись обновления принадлежит другому разработчику.",
            "Save edits and finish active work before updating.": "Сохраните изменения и завершите работу перед обновлением.",
            "Move Agent Routes to a writable Applications folder and reopen it.": "Переместите Agent Routes в доступную для записи папку «Программы» и откройте снова.",
            "Could not replace the app. Check folder permissions.": "Не удалось заменить приложение. Проверьте права на папку.",
            "The local engine stopped responding.": "Локальный движок перестал отвечать.",
            "The local engine closed the connection.": "Локальный движок закрыл соединение.",
            "The previous local engine is still stopping.": "Предыдущий процесс движка ещё завершается.",
            "invalid paths": "Проверьте пути чтения и записи. Для реализации укажите пути патча или поручите выбор ведущему.",
            "invalid or duplicate step": "У шага неверный или повторяющийся идентификатор.",
            "missing dependency or cycle": "В графе есть цикл или отсутствует зависимость.",
            "missing or disabled reference": "Проверьте подключения и включённые маршруты.",
            "missing outcome or acceptance": "Укажите ожидаемый результат и критерии приёмки.",
            "entry in use": "Запись используется в других назначениях.",
            "review requires input step": "Добавьте проверяемый шаг в зависимости.",
            "native is legacy-only": "Шаги native поддерживаются только при переносе.",
            "independent review in progress": "Дождитесь завершения всех независимых проверок."
        ]
        if text.hasPrefix("Version "), text.hasSuffix(" available") {
            return "Доступна версия " + text.dropFirst(8).dropLast(10)
        }
        return messages[text] ?? text
    }

    func notice(_ message: String) -> String {
        guard t("en", "ru") == "ru" else { return message }
        return message
            .replacingOccurrences(of: "Access starts in the invocation folder. Old project grants are inactive.",
                                  with: "Доступ ограничен папкой вызова. Старые разрешения проектов больше не действуют.")
            .replacingOccurrences(of: "Edited command preserved", with: "Сохранена изменённая команда")
            .replacingOccurrences(of: "select a migrated variant", with: "выберите вариант переноса")
            .replacingOccurrences(of: "choose an executor for legacy native steps", with: "назначьте исполнителя для старых шагов native")
            .replacingOccurrences(of: "reassign missing integration", with: "замените отсутствующую интеграцию")
            .replacingOccurrences(of: "Unreadable legacy policy", with: "Не удалось прочитать старые настройки")
            .replacingOccurrences(of: "Unreadable legacy template", with: "Не удалось прочитать старый шаблон")
            .replacingOccurrences(of: "Invalid legacy template", with: "Некорректный старый шаблон")
            .replacingOccurrences(of: "Invalid legacy layout", with: "Некорректные координаты старого графа")
    }
    func eventMessage(_ message: String) -> String {
        switch message {
        case "result ready": t(message, "Результат готов")
        case "stopped": t(message, "Исполнитель остановлен")
        case "timeout, check provider before retry": t(message, "Время истекло. Проверьте провайдера перед повтором.")
        case "lead in current session": t(message, "Ведущий в текущем чате")
        case "supervisor unavailable": t(message, "Процесс управления недоступен")
        case "Could not persist the worker result.": t(message, "Не удалось записать результат исполнителя.")
        case "Verify provider, assignment and input scope before retrying.":
            t(message, "Проверьте провайдера, назначение и область чтения перед повтором.")
        default: message
        }
    }

    func label(_ state:String)->String {
        let translations = ["running":"В работе","queued":"В очереди","completed":"Готово","accepted":"Принято","failed":"Ошибка","cancelled":"Отменено","interrupted":"Прервано","cancelling":"Отмена","rejected":"Отклонено","implement":"Реализация","investigate":"Исследование","review":"Проверка"]
        return t(state,translations[state] ?? state)
    }
}
struct Activity: View {
    @EnvironmentObject var p: Panel
    @State private var selected: String?
    @State private var lead = ""
    @State private var status = ""
    @State private var events: [Doc] = []

    static func groups(_ runs: [Doc], lead: String, status: String, query: String) -> [[Doc]] {
        var seen = Set<String>()
        let rows = Dictionary(grouping: runs, by: \.invocationID)
        return runs.compactMap { row -> [Doc]? in
            let id = row.invocationID
            guard seen.insert(id).inserted, let group = rows[id],
                  lead.isEmpty || row.activityLead == lead,
                  status.isEmpty || group.contains(where: { $0["state"].str == status }),
                  query.isEmpty || group.contains(where: { $0.matchesActivity(query) })
            else { return nil }
            return group
        }
    }
    func filter(_ options: [String], _ title: String, _ value: Binding<String>, translate: Bool = false) -> some View {
        Picker(title, selection: value) {
            Text(title).tag("")
            ForEach(Set(options).sorted().filter { !$0.isEmpty }, id: \.self) { Text(translate ? p.label($0) : $0).tag($0) }
        }.labelsHidden()
            .onChange(of: options) {
                if !options.contains(value.wrappedValue) { value.wrappedValue = "" }
            }
    }
    func title(_ r: Doc) -> String { "$" + r["command_id"].str + "   " + r["title"].str }
    var body: some View {
        let data = Self.groups(p.rows, lead: lead, status: status, query: p.tab == 0 ? p.query : "")
        let current = data.first(where: { $0.firstID == selected }) ?? data.first
        HSplitView {
            VStack {
                HStack {
                    filter(p.rows.map(\.activityLead), p.t("All leads","Ведущий"), $lead)
                    filter(p.rows.map { $0["state"].str }, p.t("All states","Статус"), $status, translate: true)
                }.padding(.horizontal)
                List {
                    ForEach(data, id: \.firstID) { group in
                        let active = group.firstID == current?.firstID
                        Button { selected = group.firstID } label: {
                            summary(group[0], active: active)
                        }.buttonStyle(.plain)
                            .accessibilityAddTraits(active ? .isSelected : [])
                    }
                }.onMoveCommand { direction in
                    guard let i = data.firstIndex(where: { $0.firstID == current?.firstID }) else { return }
                    let next = i + (direction == .down ? 1 : direction == .up ? -1 : 0)
                    if data.indices.contains(next) { selected = data[next].firstID }
                }
                Button(p.t("Usage","Расходы")) { p.send("analytics") }
            }.padding(.vertical).frame(minWidth: 250, idealWidth: 340, maxWidth: 370)
            if let group = current {
                details(group)
            } else {
                ContentUnavailableView(p.rows.isEmpty ? p.t("Start a command in chat","Запустите команду в чате") :
                    p.t("No matching runs","Нет подходящих запусков"), systemImage: "waveform")
            }
        }
    }
    func summary(_ row: Doc, active: Bool) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(title(row)).font(RyokuType.rowTitle).lineLimit(1)
            Text(row["workspace"].str).lineLimit(1).truncationMode(.middle).foregroundStyle(RyokuInk.secondary)
            HStack {
                Text(row.activityLead).foregroundStyle(RyokuInk.accent)
                Spacer()
                Text(p.label(row["state"].str))
            }
        }.font(RyokuType.detail).padding(10).contentShape(Rectangle())
            .background(RyokuInk.accent.opacity(active ? 0.13 : 0), in: RyokuMetrics.rowShape)
    }
    func details(_ group: [Doc]) -> some View {
        let row = group[0]
        return ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Text(title(row)).font(RyokuType.title)
                Text(row["workspace"].str).foregroundStyle(RyokuInk.secondary)
                Label([p.t("Lead","Ведущий"),row.activityLead,row["lead_model"].str].filter { !$0.isEmpty }.joined(separator: "   ·   "), systemImage: "person.crop.circle")
                    .foregroundStyle(RyokuInk.accent).bold().padding().frame(maxWidth: .infinity, alignment: .leading)
                    .background(RyokuInk.accent.opacity(0.1), in: RoundedRectangle(cornerRadius: 12))
                if row["sequence"].list.count > 1 {
                    Text(row["sequence"].list.map(\.str).joined(separator:" → ")).font(RyokuType.section)
                }
                ForEach(group, id: \.runID) { run in
                    HStack {
                        Text(run.activityHeading(phase: p.label(run["phase"].str))).font(RyokuType.section)
                        Spacer()
                        if let created = run.createdAt {
                            Text(created, format: .dateTime.day().month().year().hour().minute().second())
                                .font(RyokuType.detail).foregroundStyle(RyokuInk.secondary)
                        }
                        if !run["legacy"].yes {
                            Button(p.t("Log","Журнал")) { p.send("events", ["run_id": run["run_id"]]) }
                        }
                    }
                    let jobs = run["workers"].list
                    if run["read_scope"] != .null {
                        Text(p.t("Read", "Чтение") + " · " + run.readScope(p))
                            .font(RyokuType.detail).textSelection(.enabled)
                    }
                    ProgressView(value:Double(jobs.filter { $0["state"].str == "completed" }.count), total:Double(max(1,jobs.count)))
                    ForEach(run["workers"].list.indices, id: \.self) { i in worker(run, i) }
                }
                if !events.isEmpty { Text(p.t("Latest events","Последние события")).bold() }
                ForEach(events.indices, id: \.self) { i in
                    let event = events[i]
                    let message = event["data"]["message"].str
                    Text(["#\(event["worker"].int)", p.label(event["data"]["state"].str), p.eventMessage(message)]
                        .filter { !$0.isEmpty }.joined(separator: " · ")).foregroundStyle(RyokuInk.secondary)
                }
            }.padding(22)
        }.frame(minWidth: 380, maxWidth: .infinity).id(row.runID)
        .task(id: row) {
            events = []
            guard !row["legacy"].yes else { return }
            await p.call("journal", ["run_id":row["run_id"]]) { reply in
                if !Task.isCancelled { events = Array(reply["events"].list.suffix(6).reversed()) }
            }
        }
    }
    func worker(_ run: Doc, _ i: Int) -> some View {
        let w = run["workers"][i], dest = w["recipient"]
        let number = w["worker"].int > 0 ? w["worker"].int : i+1
        let args: [String: Doc] = ["run_id":run["run_id"], "worker":.number(number)]
        let name = w["name"].str.isEmpty ? w["integration"].str : w["name"].str
        return HStack {
            VStack(alignment: .leading) {
                Text(["#\(number)", w["lead"].yes ? p.t("Lead","Ведущий") : name,
                      dest["model"].str, dest["effort"].str].filter { !$0.isEmpty }.joined(separator:" · ")).bold()
                Text([dest["provider"].str,dest["profile"].str,dest["funding"].str,String(w["participant_id"].str.suffix(8))]
                    .filter { !$0.isEmpty }.joined(separator:" · ")).foregroundStyle(RyokuInk.secondary)
                if !w["paths"].list.isEmpty {
                    Text(p.t("Patch", "Патч") + " · " + w["paths"].list.map(\.str).joined(separator:", ")).textSelection(.enabled)
                }
                if w["attempt_id"] != .null && run["winner"]["attempt_id"] == w["attempt_id"] {
                    Label(p.t("Integrated", "Применён"), systemImage:"checkmark.circle")
                }
            }
            Spacer()
            Text(p.label(w["state"].str))
            if ["running","queued"].contains(w["state"].str) { Button(p.t("Stop","Стоп")) { p.send("stop",args) } }
            if !w["lead"].yes && w["state"].str == "completed" {
                Button(p.t("Result","Результат")) { p.send("inspect",args) }.disabled(run.reviewLocked)
                    .accessibilityLabel(p.t("Result for worker ", "Результат исполнителя ") + String(number))
            }
        }.padding().background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 12))
    }
}
extension Array where Element == Doc { var firstID: String { first?.invocationID ?? "" } }
extension Doc {
    var reviewLocked: Bool { self["independent"].yes && !self["finished"].yes }
    func matchesActivity(_ query: String) -> Bool {
        let fields = ["command_id","title","workspace","host","lead_model","workflow","step","phase","state","run_id"]
        if fields.contains(where: { self[$0].str.localizedCaseInsensitiveContains(query) }) { return true }
        return self["workers"].list.contains { row in
            ["name","participant_id","integration","specialization","state"].contains {
                row[$0].str.localizedCaseInsensitiveContains(query)
            } || ["model","effort","profile","provider","funding"].contains {
                row["recipient"][$0].str.localizedCaseInsensitiveContains(query)
            }
        }
    }
    @MainActor func readScope(_ panel: Panel) -> String {
        let scope = self["read_scope"]
        var files = scope["files"].list.map(\.str)
        if scope["full_snapshot"].yes { files.append(panel.t("Filtered snapshot", "Отфильтрованный снимок")) }
        if scope["diff"].yes { files.append("diff") }
        return files.isEmpty ? panel.t("No files", "Без файлов") : files.joined(separator:", ")
    }
    var runID: String { self["run_id"].str }
    var invocationID: String { self["invocation_id"].str }
    var activityLead: String { self["host"].str.isEmpty && self["legacy"].yes ? "0.x" : self["host"].str }
    var createdAt: Date? {
        guard case let .number(ms) = self["created"], ms > 0 else { return nil }
        return Date(timeIntervalSince1970: Double(ms) / 1000)
    }
    func activityHeading(phase: String) -> String {
        let attempt = self["attempt"].int
        return [self["legacy"].yes ? "0.x" : "", self["workflow"].str, self["step"].str, phase,
                attempt > 0 ? "#\(attempt)" : ""].filter { !$0.isEmpty }.joined(separator: "   ·   ")
    }
}

struct Preferences: View {
    @EnvironmentObject var p: Panel
    @EnvironmentObject var updates: Updates
    func connectionLabel(_ state: String) -> String {
        switch state {
        case "available": p.t("Connect", "Подключить")
        case "outdated": p.t("Update", "Обновить")
        case "existing": p.t("Connected", "Подключён")
        case "conflict": p.t("Conflict", "Конфликт")
        default: state
        }
    }
    var body: some View {
        Form {
            Section(p.t("Appearance","Оформление")) {
                Picker(p.t("Theme","Тема"), selection: $p.theme) {
                    Text(p.t("System","Системная")).tag("system")
                    Text(p.t("Light","Светлая")).tag("light")
                    Text(p.t("Dark","Тёмная")).tag("dark")
                }
                Picker(p.t("Language","Язык"), selection: $p.language) {
                    Text(p.t("System","Системный")).tag("system")
                    Text("Русский").tag("ru")
                    Text("English").tag("en")
                }
                Toggle(p.t("Menu bar","Строка меню"), isOn: Binding(get: { p.catalog["tray"].yes },
                    set: { p.writePreferences(["tray":.bool($0)]) }))
                    .disabled(!p.canWritePreferences)
                Stepper(p.t("Timeout in minutes","Таймаут в минутах") + " · \(p.catalog["timeout_minutes"].int)",
                        value: Binding(get: { max(1,p.catalog["timeout_minutes"].int) },
                                       set: { p.writePreferences(["timeout_minutes":.number($0)]) }), in: 1...180)
                    .disabled(!p.canWritePreferences)
            }
            Section(p.t("MCP clients","Клиенты MCP")) {
                ForEach(p.hosts.indices, id: \.self) { i in
                    let row = p.hosts[i]
                    LabeledContent(row["host"].str) {
                        if row["reason"].str == "shared_servers" {
                            Text(p.t("Import ~/.agents/mcp.json in ZCode first", "Сначала импортируйте ~/.agents/mcp.json в ZCode"))
                        } else {
                            Text(row["path"].str).lineLimit(1).truncationMode(.middle)
                        }
                        Button(connectionLabel(row["state"].str)) {
                            p.send("install",["host":row["host"]])
                        }.disabled(!["available","outdated"].contains(row["state"].str))
                    }
                }
                Text(p.t("Custom client · executable and argument", "Другой клиент · программа и аргумент"))
                Text(verbatim: PanelPipe.bundledEngine.path + "\nmcp").font(.body.monospaced()).textSelection(.enabled)
                Button(p.migrationPending
                       ? p.t("Migrate and refresh commands","Перенести настройки и обновить команды")
                       : p.t("Refresh commands","Обновить команды")) { p.writePreferences() }
                    .disabled(!p.canWritePreferences)
                ForEach(p.catalog["notices"].list.indices, id: \.self) { i in Text(p.notice(p.catalog["notices"][i].str)) }
            }
            Section(p.t("Updates","Обновления")) {
                Toggle(p.t("Check automatically","Проверять автоматически"),isOn:$updates.automatic)
                HStack {
                    Button(p.t("Check now","Проверить")) { updates.check() }.disabled(updates.busy)
                    Text(p.message(updates.status))
                    if let release = updates.available {
                        Button(p.t("Install","Установить")) { updates.install(release) }.disabled(updates.busy || !p.canRestart)
                    }
                }
            }
        }.formStyle(.grouped)
    }
}
