import SwiftUI
import SlexUi

struct Preferences: View {
    @Environment(Panel.self) private var p
    @EnvironmentObject private var updates: Updates
    @State private var section = "appearance"
    #if DEBUG && AGENT_ROUTES_DEMO
    @State private var connected = Set<String>()
    @State private var refreshed = false
    @State private var checked = false
    #endif

    private var items: [LibraryItem] {
        [
            LibraryItem(id: "appearance", title: p.t("Appearance", "Оформление"),
                        subtitle: p.t("Theme and language", "Тема и язык"), symbol: "circle.lefthalf.filled"),
            LibraryItem(id: "commands", title: p.t("Commands", "Команды"),
                        subtitle: p.t("Timeout and sync", "Таймаут и обновление"), symbol: "terminal", tint: SlexInk.teal),
            LibraryItem(id: "clients", title: p.t("MCP clients", "Клиенты MCP"),
                        subtitle: p.t("Connections", "Подключения"), symbol: "cable.connector", tint: SlexInk.review),
            LibraryItem(id: "access", title: p.t("Project access", "Доступ к проектам"),
                        subtitle: p.t("Saved permissions", "Разрешения"), symbol: "checkmark.shield", tint: SlexInk.review),
            LibraryItem(id: "updates", title: p.t("Updates", "Обновления"),
                        subtitle: AppProfile.name, symbol: "arrow.triangle.2.circlepath")
        ]
    }

    var body: some View {
        HSplitView {
            LibraryList(group: "settings", items: items, selection: section) { section = $0 }
                .padding(.top, 14).frame(minWidth: 200, idealWidth: 248, maxWidth: 296)
            VStack(alignment: .leading, spacing: 0) {
                if let item = items.first(where: { $0.id == section }) {
                    HStack(spacing: 10) {
                        StatusGlyph(item.symbol, tint: item.tint, size: 36)
                        Text(item.title).font(SlexType.title)
                    }.padding(.horizontal, 16).frame(height: 64)
                }
                SlexDivider()
                Form {
                    switch section {
                    case "appearance": appearance
                    case "commands": commands
                    case "clients": clients
                    case "access": ProjectAccess()
                    default: releases
                    }
                    #if DEBUG && AGENT_ROUTES_DEMO
                    Section {
                        Label(p.t("Demo stores preferences separately and simulates client setup, sync and app updates.",
                                  "Демо хранит настройки отдельно и имитирует подключение клиентов, обновление команд и приложения."),
                              systemImage: "testtube.2").font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                    }
                    #endif
                }.formStyle(.grouped).scrollContentBackground(.hidden).id(section)
            }.frame(minWidth: 420, maxWidth: .infinity, maxHeight: .infinity)
                .modifier(LibraryArrival(selection: section))
        }
    }

    private var appearance: some View {
        @Bindable var p = p
        return Section {
            Picker(p.t("Theme", "Тема"), selection: $p.theme) {
                Label(p.t("System", "Системная"), systemImage: "circle.lefthalf.filled").tag("system")
                Label(p.t("Light", "Светлая"), systemImage: "sun.max").tag("light")
                Label(p.t("Dark", "Тёмная"), systemImage: "moon").tag("dark")
            }
            Picker(p.t("Language", "Язык"), selection: $p.language) {
                Text(p.t("System", "Системный")).tag("system")
                Text("Русский").tag("ru")
                Text("English").tag("en")
            }
            Toggle(p.t("Show in menu bar", "В строке меню"), isOn: Binding(
                get: { p.catalog["tray"].yes },
                set: { p.writePreferences(["tray": .bool($0)]) }
            )).disabled(!p.canWritePreferences)
        }
    }

    @ViewBuilder private var commands: some View {
        Section {
            Stepper(p.t("Timeout, minutes", "Таймаут в минутах") + " · \(p.catalog["timeout_minutes"].int)",
                    value: Binding(get: { max(1, p.catalog["timeout_minutes"].int) },
                                   set: { p.writePreferences(["timeout_minutes": .number($0)]) }),
                    in: 1...180).disabled(!p.canWritePreferences)
            Button(p.migrationPending
                   ? p.t("Migrate and refresh commands", "Перенести настройки и обновить команды")
                   : p.t("Refresh commands", "Обновить команды"), systemImage: "arrow.clockwise") {
                #if DEBUG && AGENT_ROUTES_DEMO
                refreshed = true
                #else
                p.writePreferences()
                #endif
            }.buttonStyle(SlexActionStyle()).disabled(!p.canWritePreferences)
            #if DEBUG && AGENT_ROUTES_DEMO
            if refreshed {
                Label(p.t("Commands refreshed", "Команды обновлены"), systemImage: "checkmark.circle")
                    .foregroundStyle(SlexInk.positive)
            }
            #endif
            ForEach(p.catalog["notices"].list.indices, id: \.self) { i in
                Text(p.notice(p.catalog["notices"][i].str)).font(SlexType.detail)
            }
        }
    }

    private func clientState(_ row: Doc) -> String {
        #if DEBUG && AGENT_ROUTES_DEMO
        if connected.contains(row["host"].str) { return "existing" }
        #endif
        return row["state"].str
    }

    private func clientLabel(_ state: String) -> String {
        switch state {
        case "available": p.t("Connect", "Подключить")
        case "outdated": p.t("Update", "Обновить")
        case "existing": p.t("Connected", "Подключён")
        case "conflict": p.t("Conflict", "Конфликт")
        default: state
        }
    }

    @ViewBuilder private var clients: some View {
        Section {
            ForEach(p.hosts.indices, id: \.self) { i in
                let row = p.hosts[i]
                let state = clientState(row)
                let client = IntegrationKind(rawValue: row["host"].str)
                HStack(spacing: 10) {
                    StatusGlyph(client?.symbol ?? "terminal", tint: client?.tint ?? SlexInk.accent)
                    VStack(alignment: .leading, spacing: 3) {
                        Text(client?.title ?? row["host"].str).font(SlexType.rowTitle)
                        if row["reason"].str == "shared_servers" {
                            Text(p.t("Import ~/.agents/mcp.json in ZCode first", "Сначала импортируйте ~/.agents/mcp.json в ZCode"))
                                .font(SlexType.detail).foregroundStyle(SlexInk.caution)
                        } else {
                            Text(row["path"].str).font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                                .lineLimit(1).truncationMode(.middle).help(row["path"].str)
                        }
                    }
                    Spacer(minLength: 4)
                    if state == "available" || state == "outdated" {
                        Button(clientLabel(state), systemImage: state == "available" ? "plus" : "arrow.clockwise") {
                            #if DEBUG && AGENT_ROUTES_DEMO
                            connected.insert(row["host"].str)
                            #else
                            p.send("install", ["host": row["host"]])
                            #endif
                        }.buttonStyle(SlexActionStyle()).fixedSize()
                    } else {
                        Label(clientLabel(state), systemImage: state == "existing" ? "checkmark.circle" : "exclamationmark.triangle")
                            .foregroundStyle(state == "existing" ? SlexInk.positive : SlexInk.caution)
                    }
                }
            }
        }
        #if !AGENT_ROUTES_DEMO
        Section(p.t("Other client · executable and argument", "Другой клиент · программа и аргумент")) {
            Text(verbatim: PanelPipe.bundledEngine.path + "\nmcp").font(.body.monospaced()).textSelection(.enabled)
        }
        #endif
    }

    private var releases: some View {
        Section {
            LabeledContent(p.t("Version", "Версия"), value: Updates.current)
            Toggle(p.t("Check automatically", "Проверять автоматически"), isOn: $updates.automatic)
            HStack {
                Button(p.t("Check now", "Проверить"), systemImage: "arrow.clockwise") {
                    #if DEBUG && AGENT_ROUTES_DEMO
                    checked = true
                    #else
                    updates.check()
                    #endif
                }.buttonStyle(SlexActionStyle()).disabled(updates.busy)
                #if DEBUG && AGENT_ROUTES_DEMO
                if checked { Text(p.t("Up to date", "Установлена последняя версия")) }
                #else
                Text(p.message(updates.status))
                if let release = updates.available {
                    Button(p.t("Install", "Установить"), systemImage: "arrow.down.circle") {
                        updates.install(release)
                    }.buttonStyle(SlexActionStyle(.prominent)).disabled(updates.busy || !p.canRestart)
                }
                #endif
            }
        }
    }
}
