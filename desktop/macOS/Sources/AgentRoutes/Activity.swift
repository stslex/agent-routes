import SwiftUI
import SlexUi

extension Panel {
    func message(_ text: String) -> String {
        guard t("en", "ru") == "ru" else { return text }
        let messages = [
            "Missing usage breakdown": "Движок не вернул детализацию расходов.",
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
            "ID already exists": "Запись с таким ID уже есть. Переименуйте её перед восстановлением.",
            "archived entry missing": "Запись уже восстановлена или архив изменился.",
            "restore linked entries first": "Сначала восстановите связанные интеграции, маршруты и сценарии и проверьте, что они включены.",
            "duplicate or invalid participant": "Участник с таким ID уже существует или ID некорректен.",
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
#if DEBUG && AGENT_ROUTES_DEMO
@MainActor @Observable private final class DemoPlayback {
    var frame = 0
    var playing = true

    func advance() {
        frame += 1
        if frame == 4 { playing = false }
    }
}
#endif

struct Activity: View {
    @Environment(Panel.self) var p
    @State private var selected: String?
    @State private var lead = ""
    @State private var status = ""

    nonisolated static func groups(_ runs: [Doc], lead: String, status: String, query: String) -> [[Doc]] {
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
        let label = value.wrappedValue.isEmpty ? title : (translate ? p.label(value.wrappedValue) : value.wrappedValue)
        return Menu {
            Picker(title, selection: value) {
                Text(title).tag("")
                ForEach(Set(options).sorted().filter { !$0.isEmpty }, id: \.self) {
                    Text(translate ? p.label($0) : $0).tag($0)
                }
            }.pickerStyle(.inline)
        } label: {
            Text(label).lineLimit(1).truncationMode(.middle)
        }
            .menuStyle(.button).buttonStyle(SlexActionStyle()).controlSize(.small)
            .accessibilityLabel(title).accessibilityValue(label)
            .onChange(of: options) {
                if !options.contains(value.wrappedValue) { value.wrappedValue = "" }
            }
    }
    @Environment(\.slexMotion) private var motion
    #if DEBUG && AGENT_ROUTES_DEMO
    @State private var playback = DemoPlayback()
    #endif

    private var animateAgents: Bool {
        #if DEBUG && AGENT_ROUTES_DEMO
        playback.playing && p.windowActive && p.tab == 0
        #else
        p.windowActive && p.tab == 0
        #endif
    }

    private var activityRows: [Doc] {
        #if DEBUG && AGENT_ROUTES_DEMO
        DemoFixtures.liveRows(frame: playback.frame, russian: p.t("en", "ru") == "ru") + p.rows
        #else
        p.rows
        #endif
    }

    var body: some View {
        let rows = activityRows
        let data = Self.groups(rows, lead: lead, status: status, query: p.query)
        let current = data.first(where: { $0.firstID == selected }) ?? data.first
        HSplitView {
            VStack(spacing: 0) {
                HStack(spacing: 8) {
                    filter(rows.map(\.activityLead), p.t("All leads","Ведущий"), $lead)
                    filter(rows.map { $0["state"].str }, p.t("All states","Статус"), $status, translate: true)
                }
                .padding(.horizontal, 12).frame(height: 60)
                runList(data, current?.firstID)
            }
            .frame(minWidth: 232, idealWidth: 278, maxWidth: 334)
            if let group = current {
                InvocationDetails(group: group, active: p.windowActive && p.tab == 0)
                    #if DEBUG && AGENT_ROUTES_DEMO
                    .environment(playback)
                    #endif
                    .id(group.firstID)
                    .modifier(LibraryArrival(selection: group.firstID))
                    .frame(minWidth: 394, maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ContentUnavailableView(rows.isEmpty ? p.t("Start a command in chat","Запустите команду в чате") :
                    p.t("No matching runs","Нет подходящих запусков"), systemImage: "waveform")
            }
        }
        #if DEBUG && AGENT_ROUTES_DEMO
        .task(id: animateAgents) {
            guard animateAgents else { return }
            while !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(5)) } catch { return }
                guard animateAgents else { return }
                playback.advance()
            }
        }
        #endif
    }

    private func runList(_ data: [[Doc]], _ current: String?) -> some View {
        ScrollViewReader { reader in
            ScrollView {
                LazyVStack(spacing: 4) {
                    ForEach(data, id: \.firstID) { group in
                        let row = group[0]
                        let state = AgentState(row["state"].str)
                        Button { selected = group.firstID } label: {
                            HStack(spacing: 11) {
                                Capsule().fill(state.color).frame(width: 3, height: 34)
                                VStack(alignment: .leading, spacing: 5) {
                                    Text(row.commandTitle).font(SlexType.rowTitle).lineLimit(1)
                                    Text(row["workspace"].str).lineLimit(1).truncationMode(.middle)
                                        .foregroundStyle(SlexInk.secondary)
                                    HStack {
                                        Text(row.activityLead).foregroundStyle(SlexInk.secondary)
                                        Spacer()
                                        AgentBadge(state: state)
                                    }
                                }
                            }.font(SlexType.detail)
                                .padding(.horizontal, 12)
                                .frame(maxWidth: .infinity, minHeight: 82, alignment: .leading)
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(SlexActionStyle(.row))
                        .accessibilityAddTraits(group.firstID == current ? .isSelected : [])
                    }
                }
                .background(alignment: .top) {
                    if let index = data.firstIndex(where: { $0.firstID == current }) {
                        SlexListSelection(index: index, rowHeight: 82, spacing: 4)
                            .id(data.map(\.firstID))
                    }
                }
                .padding(.horizontal, 10).padding(.bottom, 10)
            }
            .onMoveCommand { direction in
                guard let i = data.firstIndex(where: { $0.firstID == current }) else { return }
                let next = i + (direction == .down ? 1 : direction == .up ? -1 : 0)
                guard next != i && data.indices.contains(next) else { return }
                selected = data[next].firstID
                withAnimation(motion.settle) { reader.scrollTo(data[next].firstID) }
            }
        }
    }
}

private struct InvocationDetails: View {
    @Environment(Panel.self) private var p
    @Environment(\.slexMotion) private var motion
    let group: [Doc]
    let active: Bool
    @Namespace private var stepSelection
    #if DEBUG && AGENT_ROUTES_DEMO
    @Environment(DemoPlayback.self) private var playback
    private var animating: Bool { active && playback.playing }
    #else
    private var animating: Bool { active }
    #endif
    @State private var selectedRun: String?
    @State private var events: [Doc] = []

    var body: some View {
        let row = group[0]
        let run = group.first(where: { $0.runID == selectedRun }) ?? row
        ScrollView {
            VStack(alignment: .leading, spacing: 17) {
                HStack {
                    Text(row.commandTitle).font(SlexType.title).textSelection(.enabled)
                    Spacer()
                    AgentBadge(state: AgentState(run["state"].str), pill: true)
                }
                HStack(spacing: 7) {
                    Image(systemName: "folder")
                    Text(row["workspace"].str).lineLimit(1).truncationMode(.middle).textSelection(.enabled)
                    Spacer()
                    if let time = run.createdAt {
                        Text(time, format: .dateTime.day().month().hour().minute())
                    }
                }.font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                if group.count > 1 {
                    history(run)
                } else if row["sequence"].list.count > 1 {
                    Text(row["sequence"].list.map(\.str).joined(separator:" → ")).font(SlexType.section)
                }
                HStack {
                    Text(run.activityHeading(phase: p.label(run["phase"].str))).font(SlexType.section)
                    Spacer()
                    #if DEBUG && AGENT_ROUTES_DEMO
                    if run["simulation"].yes && run.runID == row.runID {
                        demoControls(run)
                    }
                    #endif
                    if !run["legacy"].yes && !run["simulation"].yes {
                        Button { p.send("events", ["run_id": run["run_id"]]) } label: {
                            Label(p.t("Log","Журнал"), systemImage: "list.bullet.rectangle")
                        }.buttonStyle(SlexActionStyle()).controlSize(.small)
                    }
                }
                if !run["workflow_reason"].str.isEmpty {
                    Label(run["workflow_reason"].str, systemImage: "arrow.triangle.branch")
                        .foregroundStyle(SlexInk.secondary).textSelection(.enabled)
                }
                AgentMap(run: run, active: animating)
                    .id(run.runID)
                    .modifier(LibraryArrival(selection: run.runID))
                if run["read_scope"] != .null {
                    Text(p.t("Read", "Чтение") + " · " + run.readScope(p))
                        .font(SlexType.detail).textSelection(.enabled)
                }
                if !events.isEmpty { Text(p.t("Latest events","Последние события")).font(SlexType.section) }
                ForEach(events.indices, id: \.self) { i in
                    let event = events[i]
                    let message = event["data"]["message"].str
                    Text(["#\(event["worker"].int)", p.label(event["data"]["state"].str), p.eventMessage(message)]
                        .filter { !$0.isEmpty }.joined(separator: " · ")).foregroundStyle(SlexInk.secondary)
                }
            }.padding(22)
        }
        .task(id: active ? run : .null) {
            guard active else { return }
            events = []
            guard !run["legacy"].yes && !run["simulation"].yes else { return }
            await p.call("journal", ["run_id":run["run_id"]]) { reply in
                if !Task.isCancelled { events = Array(reply["events"].list.suffix(6).reversed()) }
            }
        }
    }

    #if DEBUG && AGENT_ROUTES_DEMO
    @ViewBuilder private func demoControls(_ run: Doc) -> some View {
        if run["state"].str == "running" {
            Button { playback.playing.toggle() } label: {
                Label(playback.playing ? p.t("Pause demo", "Пауза демо") : p.t("Resume demo", "Продолжить демо"),
                      systemImage: playback.playing ? "pause.fill" : "play.fill")
            }.buttonStyle(SlexActionStyle()).controlSize(.small)
        } else if run["state"].str == "completed" {
            Button { playback.frame = 0; playback.playing = true } label: {
                Label(p.t("Replay demo", "Повторить демо"), systemImage: "arrow.counterclockwise")
            }.buttonStyle(SlexActionStyle()).controlSize(.small)
        }
    }
    #endif

    private func history(_ run: Doc) -> some View {
        let steps = Doc.orderedSteps(group)
        return ScrollViewReader { reader in
            ScrollView(.horizontal) {
                HStack(spacing: 8) {
                    ForEach(steps.indices, id: \.self) { index in
                        let step = steps[index]
                        let returning = Doc.isReturn(steps, at: index)
                        let name = step["workflow"].str.isEmpty ? step["phase"].str : step["workflow"].str
                        let pass = step["workflow_pass"].int
                        if index != 0 { Image(systemName: "chevron.right").font(.caption2).foregroundStyle(.secondary) }
                        let chosen = step.runID == run.runID
                        Button {
                            withAnimation(motion.settle) { selectedRun = step.runID }
                        } label: {
                            VStack(alignment: .leading, spacing: 3) {
                                Label((returning ? p.t("Resume ", "Возврат · ") : "") + name + (pass > 1 ? " · \(pass)" : ""),
                                      systemImage: returning ? "arrow.uturn.backward" : AgentState(step["state"].str).symbol)
                                    .font(.system(size: 12, weight: chosen ? .semibold : .medium))
                                Text(step["step"].str + (step["attempt"].int > 1 ? " · #\(step["attempt"].int)" : ""))
                                    .font(SlexType.identifier).foregroundStyle(SlexInk.secondary)
                            }.padding(.horizontal, 12).frame(minHeight: 49)
                                .background {
                                    if chosen {
                                        SlexSelection(in: SlexMetrics.rowShape)
                                            .overlay(alignment: .leading) {
                                                Capsule().fill(.primary).frame(width: 2, height: 19).padding(.leading, 5)
                                            }
                                            .matchedGeometryEffect(id: "step", in: stepSelection)
                                    } else {
                                        SlexMetrics.rowShape.fill(.primary.opacity(0.022))
                                    }
                                }
                                .contentShape(Rectangle())
                        }.buttonStyle(SlexActionStyle(.row))
                            .accessibilityRemoveTraits(step.runID == run.runID ? [] : .isSelected)
                            .accessibilityAddTraits(step.runID == run.runID ? .isSelected : [])
                            .id(step.runID)
                    }
                }.padding(.horizontal, 3).padding(.vertical, 5)
            }
            .defaultScrollAnchor(.trailing, for: .initialOffset)
            .onChange(of: run.runID, initial: true) { previous, id in
                withAnimation(previous == id ? nil : motion.settle) { reader.scrollTo(id) }
            }
        }
    }
}
extension Array where Element == Doc { var firstID: String { first?.invocationID ?? "" } }
extension Doc {
    var commandTitle: String {
        ["$" + self["command_id"].str, self["title"].str].filter { !$0.isEmpty }.joined(separator: "  ·  ")
    }
    static func orderedSteps(_ group: [Doc]) -> [Doc] {
        if group.allSatisfy({ $0["invocation_index"].int > 0 }) {
            return group.sorted { $0["invocation_index"].int < $1["invocation_index"].int }
        }
        return group.reversed()
    }
    static func isReturn(_ steps: [Doc], at index: Int) -> Bool {
        guard index > 1 && steps.indices.contains(index) else { return false }
        let call = steps[index]["workflow_call_id"].str
        return !call.isEmpty && steps[index-1]["workflow_call_id"].str != call
            && steps.prefix(index-1).contains { $0["workflow_call_id"].str == call }
    }
    var reviewLocked: Bool { self["independent"].yes && !self["finished"].yes }
    func matchesActivity(_ query: String) -> Bool {
        let fields = ["command_id","title","workspace","host","lead_model","workflow","workflow_reason","step","phase","state","run_id"]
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
