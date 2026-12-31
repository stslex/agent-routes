import SwiftUI
import SlexUi

extension Panel {
    func message(_ text: String) -> String {
        guard t("en", "ru") == "ru" else { return text }
        let messages = [
            "Could not load Antigravity models. Check your sign-in and refresh.": "Не удалось загрузить модели Antigravity. Проверьте авторизацию и обновите список.",
            "Could not save the model list.": "Не удалось сохранить список моделей.",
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
            "project access preview changed": "Данные разрешения изменились. Проверьте доступ ещё раз.",
            "choose distinct model IDs": "Укажите ID моделей без повторов.",
            "choose an available command": "Выберите доступную команду из каталога.",
            "unknown project permission": "Разрешение не найдено. Загрузите список заново.",
            "project permission already exists": "Такое разрешение уже существует. Измените его в списке.",
            "no members in this team": "В этой команде нет участников.",
            "no supported signed-in accounts": "Нет доступных аккаунтов. Проверьте авторизацию в клиенте.",
            "missing OpenCode providers": "В OpenCode не настроены провайдеры.",
            "select a provider account": "Выберите хотя бы один аккаунт провайдера.",
            "select one rule to edit": "Выберите одно разрешение для изменения.",
            "save or migrate the catalog first": "Сначала сохраните каталог или перенесите его на новую версию.",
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
        case "Antigravity did not return its model catalog. No prompt was sent.":
            t(message, "Antigravity не вернул список моделей. Задание не отправлено.")
        case "Could not open the ACP session. No prompt was sent.":
            t(message, "Не удалось открыть сеанс ACP. Задание не отправлено.")
        case "ACP did not confirm the requested model, effort or mode. No prompt was sent.":
            t(message, "Клиент ACP не подтвердил модель, усилие или режим. Задание не отправлено.")
        case "The ACP request failed after submission. Check the provider before retrying.":
            t(message, "Ошибка ACP при выполнении задания. Перед повтором проверьте провайдера.")
        case "The ACP client finished without a report.":
            t(message, "Клиент ACP завершил работу без отчёта.")
        case "Antigravity returned neither a report nor file changes.":
            t(message, "Antigravity завершил работу без отчёта и изменений файлов.")
        case "Antigravity returned a patch without a text report.":
            t(message, "Antigravity вернул патч без текстового отчёта.")
        case "The ACP client stopped before completing the report.":
            t(message, "Клиент ACP остановился до завершения отчёта.")
        case "Could not persist the worker result.": t(message, "Не удалось записать результат исполнителя.")
        case "Verify provider, assignment and input scope before retrying.":
            t(message, "Проверьте провайдера, назначение и область чтения перед повтором.")
        default: message
        }
    }

    func label(_ state:String)->String {
        let translations = ["running":"В работе","queued":"В очереди","completed":"Готово","accepted":"Принято","failed":"Ошибка","cancelled":"Отменено","interrupted":"Прервано","skipped":"Пропущено","cancelling":"Отмена","rejected":"Отклонено","implement":"Реализация","investigate":"Исследование","review":"Проверка"]
        return t(state,translations[state] ?? state)
    }
    func progressLabel(_ progress: Doc) -> String {
        switch progress["stage"].str {
        case "connecting": return t("Connecting", "Подключение")
        case "waiting": return t("Waiting for model", "Ожидание модели")
        case "thinking": return t("Thinking", "Обдумывание")
        case "answering": return t("Writing response", "Подготовка ответа")
        case "permission_denied": return t("Permission denied", "Доступ отклонён")
        case "tool":
            let step = progress["steps"].list.first { ["in_progress", "pending"].contains($0["state"].str) }
                ?? progress["steps"][0]
            let tool = switch step["tool"].str {
            case "read": t("Read", "Чтение")
            case "edit": t("Edit", "Изменение файлов")
            case "search": t("Search", "Поиск")
            case "execute": t("Command", "Команда")
            case "mcp": "MCP"
            default: t("Tool", "Инструмент")
            }
            let status = switch step["state"].str {
            case "pending": "queued"
            case "completed", "failed": step["state"].str
            default: "running"
            }
            return tool + " · " + label(status)
        default: return ""
        }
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

struct ActivitySelection {
    let run: Doc
    var workspace: String { run["workspace"].str }

    init(group: [Doc], selectedRun: String?) {
        run = group.first(where: { $0.runID == selectedRun }) ?? group[0]
    }
}

struct Activity: View {
    @Environment(Panel.self) var p
    @State private var selected: String?
    @State private var followLive = 0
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
        let live = rows.filter { ["running", "queued", "cancelling"].contains($0["state"].str) }
        let data = Self.groups(rows, lead: lead, status: status, query: p.query)
        let current = data.first(where: { $0.firstID == selected }) ?? data.first
        HSplitView {
            VStack(spacing: 0) {
                HStack(spacing: 8) {
                    filter(rows.map(\.activityLead), p.t("All leads","Ведущий"), $lead)
                    filter(rows.map { $0["state"].str }, p.t("All states","Статус"), $status, translate: true)
                }
                .padding(.horizontal, 12).frame(height: 60)
                if !live.isEmpty {
                    Button {
                        lead = ""
                        status = ""
                        p.query = ""
                        selected = nil
                        followLive += 1
                    } label: {
                        Label(p.t("Active", "В работе") + " · " + String(live.count),
                              systemImage: "waveform.path.ecg")
                    }.buttonStyle(SlexActionStyle()).controlSize(.small).padding(.bottom, 8)
                }
                runList(data, current?.firstID)
            }
            .frame(minWidth: 232, idealWidth: 278, maxWidth: 334)
            if let group = current {
                InvocationDetails(group: group, active: p.windowActive && p.tab == 0,
                                  selectedInvocation: $selected, followLive: followLive)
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
            .onChange(of: followLive) {
                if let first = data.first { reader.scrollTo(first.firstID, anchor: .top) }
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

private struct SelectedStepBounds: PreferenceKey {
    static var defaultValue: Anchor<CGRect>? { nil }
    static func reduce(value: inout Anchor<CGRect>?, nextValue: () -> Anchor<CGRect>?) {
        value = nextValue() ?? value
    }
}

#if DEBUG
struct ActivityWorkspaceKey: PreferenceKey {
    static var defaultValue: String { "" }
    static func reduce(value: inout String, nextValue: () -> String) {
        let next = nextValue()
        if !next.isEmpty { value = next }
    }
}
#endif

private struct InvocationDetails: View {
    @Environment(Panel.self) private var p
    @Environment(\.slexMotion) private var motion
    let group: [Doc]
    let active: Bool
    @Binding var selectedInvocation: String?
    let followLive: Int
    #if DEBUG && AGENT_ROUTES_DEMO
    @Environment(DemoPlayback.self) private var playback
    private var animating: Bool { active && playback.playing }
    #else
    private var animating: Bool { active }
    #endif
    @State private var selectedRun: String?
    @State private var journalID = ""

    var body: some View {
        let row = group[0]
        let selection = ActivitySelection(group: group, selectedRun: selectedRun)
        let run = selection.run
        let diagram = ActivityDiagram(run: run, group: group, catalog: p.catalog)
        ScrollView {
            VStack(alignment: .leading, spacing: 17) {
                HStack {
                    Text(row.commandTitle).font(SlexType.title).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    AgentBadge(state: AgentState(run["state"].str), pill: true)
                        .fixedSize().frame(minWidth: 120, alignment: .trailing)
                }
                .frame(minHeight: SlexMetrics.control)
                HStack(spacing: 7) {
                    Image(systemName: "folder")
                    workspaceLabel(selection.workspace)
                    Spacer()
                    if let time = run.createdAt {
                        Text(time, format: .dateTime.day().month().hour().minute())
                    }
                }.font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                if let diagram {
                    HStack {
                        Text(diagram.saved ? p.t("Workflow", "Сценарий") : p.t("Current layout", "Текущая схема"))
                            .font(SlexType.section)
                        Spacer()
                        Menu {
                            ForEach(Doc.orderedSteps(group), id: \.runID) { step in
                                Button(stepLabel(step)) { choose(step.runID) }
                            }
                        } label: { Text(stepLabel(run)).lineLimit(1) }
                        .disabled(group.count < 2)
                    }
                    ActivityGraph(diagram: diagram, run: run, picked: choose)
                } else if group.count > 1 {
                    history(run)
                } else if row["sequence"].list.count > 1 {
                    Text(row["sequence"].list.map(\.str).joined(separator:" → ")).font(SlexType.section)
                }
                HStack {
                    Text(run.activityHeading(phase: p.label(run["phase"].str))).font(SlexType.section)
                    Spacer()
                    #if DEBUG && AGENT_ROUTES_DEMO
                    if row["simulation"].yes {
                        demoControls(row)
                    }
                    #endif
                    if !run["legacy"].yes && !run["simulation"].yes && run["skip_reason"].str.isEmpty {
                        Button { journalID = run.runID } label: {
                            Label(p.t("Log","Журнал"), systemImage: "list.bullet.rectangle")
                        }.buttonStyle(SlexActionStyle()).controlSize(.small)
                    }
                }.frame(minHeight: SlexMetrics.control)
                reason(for: run)
                if run["skip_reason"].str.isEmpty {
                    AgentMap(run: run, active: animating, reservedSlots: group.lazy.map { $0["workers"].list.count }.max() ?? 0,
                             compact: diagram != nil)
                } else {
                    Text(p.t("Reason for skipping", "Причина пропуска") + " · " + run["skip_reason"].str)
                        .textSelection(.enabled)
                }
                if run["read_scope"] != .null {
                    Text(p.t("Read", "Чтение") + " · " + run.readScope(p))
                        .font(SlexType.detail).textSelection(.enabled)
                }
                if !run["legacy"].yes && !run["simulation"].yes && run["skip_reason"].str.isEmpty {
                    RunEvents(run: run, active: active).id(run.runID)
                }
            }.padding(22)
        }
        .onChange(of: followLive) { selectedRun = nil }
        .sheet(isPresented: Binding(get: { !journalID.isEmpty }, set: { if !$0 { journalID = "" } })) {
            RunJournal(id: journalID)
        }
    }

    private func workspaceLabel(_ path: String) -> some View {
        let label = Text(path).lineLimit(1).truncationMode(.middle).textSelection(.enabled)
        #if DEBUG
        return label.preference(key: ActivityWorkspaceKey.self, value: path)
        #else
        return label
        #endif
    }

    private func choose(_ id: String) {
        selectedInvocation = group.firstID
        selectedRun = id
    }

    private func stepLabel(_ step: Doc) -> String {
        let pass = step["workflow_pass"].int, attempt = step["attempt"].int
        return [step["workflow"].str, pass > 1 ? "#\(pass)" : "", step["step"].str,
                attempt > 1 ? "#\(attempt)" : "", p.label(step["state"].str)]
            .filter { !$0.isEmpty }.joined(separator: " · ")
    }

    @ViewBuilder private func reason(for run: Doc) -> some View {
        let text = run["workflow_reason"].str
        let longest = group.lazy.map { $0["workflow_reason"].str }.max { $0.count < $1.count } ?? ""
        if !longest.isEmpty {
            ZStack(alignment: .topLeading) {
                // Reserve up to two wrapped lines at the current width without
                // truncating a longer explanation on the selected step.
                Label(longest, systemImage: "arrow.triangle.branch").lineLimit(2).hidden()
                if !text.isEmpty {
                    Label(text, systemImage: "arrow.triangle.branch")
                        .foregroundStyle(SlexInk.secondary).textSelection(.enabled)
                }
            }
        }
    }

    #if DEBUG && AGENT_ROUTES_DEMO
    @ViewBuilder private func demoControls(_ run: Doc) -> some View {
        if run["state"].str != "completed" {
            Button { playback.playing.toggle() } label: {
                Label(playback.playing ? p.t("Pause demo", "Пауза демо") : p.t("Resume demo", "Продолжить демо"),
                      systemImage: playback.playing ? "pause.fill" : "play.fill")
            }.buttonStyle(SlexActionStyle()).controlSize(.small)
        } else {
            Button { playback.frame = 0; playback.playing = true } label: {
                Label(p.t("Replay demo", "Повторить демо"), systemImage: "arrow.counterclockwise")
            }.buttonStyle(SlexActionStyle()).controlSize(.small)
        }
    }
    #endif

    private func stepButton(_ step: Doc, returning: Bool, chosen: Bool) -> some View {
        let name = step["workflow"].str.isEmpty ? step["phase"].str : step["workflow"].str
        let pass = step["workflow_pass"].int
        let attempt = step["attempt"].int
        return Button {
            selectedInvocation = step.invocationID
            selectedRun = step.runID
        } label: {
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 5) {
                    Image(systemName: returning ? "arrow.uturn.backward" : AgentState(step["state"].str).symbol)
                        .frame(width: 16, height: 16)
                    Text((returning ? p.t("Resume ", "Возврат · ") : "") + name + (pass > 1 ? " · \(pass)" : ""))
                }.font(.system(size: 12, weight: .semibold))
                Text(step["step"].str + (attempt > 1 ? " · #\(attempt)" : ""))
                    .font(SlexType.identifier).foregroundStyle(SlexInk.secondary)
            }.padding(.horizontal, 12).frame(minHeight: 49)
                .background(SlexMetrics.rowShape.fill(.primary.opacity(0.022)))
                .contentShape(Rectangle())
        }.buttonStyle(SlexActionStyle(.row))
            .anchorPreference(key: SelectedStepBounds.self, value: .bounds) { chosen ? $0 : nil }
            // A completed step's checkmark can otherwise imply selection to VoiceOver.
            .accessibilityRemoveTraits(chosen ? [] : .isSelected)
            .accessibilityAddTraits(chosen ? .isSelected : [])
    }

    private func history(_ run: Doc) -> some View {
        let steps = Doc.orderedSteps(group)
        return ScrollViewReader { reader in
            ScrollView(.horizontal) {
                HStack(spacing: 8) {
                    ForEach(Array(steps.enumerated()), id: \.element.runID) { index, step in
                        // One scroll target per step, including its leading separator.
                        HStack(spacing: 8) {
                            if index != 0 { Image(systemName: "chevron.right").font(.caption2).foregroundStyle(.secondary) }
                            stepButton(step, returning: Doc.isReturn(steps, at: index), chosen: step.runID == run.runID)
                        }
                    }
                }
                // Move one glass plate. Animating the selection itself also crossfades
                // the worker cards and interpolates the surrounding scroll layout.
                .backgroundPreferenceValue(SelectedStepBounds.self) { anchor in
                    GeometryReader { proxy in
                        if let anchor {
                            let rect = proxy[anchor]
                            SlexSelection(in: SlexMetrics.rowShape)
                                .overlay(alignment: .leading) {
                                    Capsule().fill(.primary).frame(width: 2, height: 19).padding(.leading, 5)
                                }
                                .frame(width: rect.width, height: rect.height)
                                .offset(x: rect.minX, y: rect.minY)
                                .animation(motion.settle, value: run.runID)
                        }
                    }.allowsHitTesting(false).accessibilityHidden(true)
                }
                .padding(.horizontal, 3).padding(.vertical, 5)
            }
            .defaultScrollAnchor(.trailing, for: .initialOffset)
            .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { _ in
                reader.scrollTo(run.runID, anchor: run.runID == group.first?.runID ? .trailing : nil)
            }
            .onChange(of: run.runID) { _, id in
                withAnimation(motion.settle) { reader.scrollTo(id) }
            }
        }
    }
}

private struct RunJournal: View {
    @Environment(Panel.self) private var p
    @Environment(\.dismiss) private var dismiss
    let id: String
    @State private var starts = [0]
    @State private var page: Doc = .null

    var body: some View {
        VStack {
            ScrollView {
                Text(verbatim: page == .null ? "" : page.formatted)
                    .font(.body.monospaced()).textSelection(.enabled)
            }.id(starts.count)
            HStack {
                Button(p.t("Previous", "Назад")) { starts.removeLast() }.disabled(starts.count < 2)
                Text(String(starts.count)).monospacedDigit()
                Button(p.t("Next", "Далее")) { starts.append(page["cursor"].int) }
                    .disabled(page["events"].list.count < 200)
                Spacer()
                Button(p.t("Close", "Закрыть")) { dismiss() }.keyboardShortcut(.cancelAction)
            }
        }.padding().frame(width: 650, height: 500)
        .task(id: starts) {
            page = .null
            await p.call("journal", ["run_id":.string(id), "after":.number(starts.last ?? 0)]) { reply in
                if !Task.isCancelled { page = reply }
            }
        }
    }
}

private struct RunEvents: View {
    @Environment(Panel.self) private var p
    let run: Doc
    let active: Bool
    @State private var events: [Doc] = []

    var body: some View {
        VStack(alignment: .leading, spacing: 17) {
            if !events.isEmpty { Text(p.t("Latest events","Последние события")).font(SlexType.section) }
            ForEach(events.indices, id: \.self) { i in
                let event = events[i]
                let message = event["data"]["message"].str
                let progress = p.progressLabel(event["data"]["progress"])
                Text(["#\(event["worker"].int)", progress.isEmpty ? p.label(event["data"]["state"].str) : progress, p.eventMessage(message)]
                    .filter { !$0.isEmpty }.joined(separator: " · ")).foregroundStyle(SlexInk.secondary)
            }
        }
        .task(id: active ? run : .null) {
            guard active else { return }
            // Retain this run's last snapshot while polling. A different run
            // gets its own view identity and cannot display these events.
            await p.call("journal", ["run_id":run["run_id"], "latest":.bool(true)]) { reply in
                if !Task.isCancelled { events = Array(reply["events"].list.suffix(6).reversed()) }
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
        let fields = ["command_id","title","workspace","host","lead_model","workflow","workflow_reason","skip_reason","step","phase","state","run_id"]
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
