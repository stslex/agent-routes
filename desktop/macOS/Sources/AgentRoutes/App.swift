import SwiftUI
import RyokuDesign

#if !arch(arm64)
#error("Agent Routes requires Apple Silicon")
#endif

@MainActor final class Panel: ObservableObject {
    @Published var catalog: Doc = .null
    @Published var revision = Doc.null
    @Published var migrationPending = false
    @Published var rows: [Doc] = []
    @Published var hosts: [Doc] = []
    @Published var error = ""
    @Published var report = ""
    @Published var tab = CommandLine.arguments.contains("--routes") ? 1 : 0
    @Published var query = ""
    @Published var language = UserDefaults.standard.string(forKey: "language") ?? "system" {
        didSet { UserDefaults.standard.set(language, forKey: "language") }
    }
    @Published var theme = UserDefaults.standard.string(forKey: "theme") ?? "system" {
        didSet { UserDefaults.standard.set(theme, forKey: "theme") }
    }
    let engine: PanelPipe
    private var reloadPending = false
    init(engine: PanelPipe = PanelPipe()) { self.engine = engine }
    var active: Int {
        rows.flatMap { $0["workers"].list }.filter { ["running","queued","cancelling"].contains($0["state"].str) }.count
    }
    var tabCounts: [Int] {
        [Set(rows.map(\.invocationID)).count, catalog["routes"].fields.count,
         catalog["workflows"].fields.count, catalog["targets"].fields.count, hosts.count]
    }
    func t(_ en: String, _ ru: String) -> String {
        (language == "ru" || language == "system" && Locale.current.language.languageCode?.identifier == "ru") ? ru : en
    }
    var locale: Locale { language == "system" ? .current : Locale(identifier: language) }
    func call(_ action: String, _ args: [String: Doc] = [:], onSuccess: ((Doc) -> Void)? = nil) async {
        if action == "activity" && reloadPending { await call("load") }
        do {
            let result = try await engine.send(action == "journal" ? "events" : action, args)
            switch action {
            case "load", "save", "preferences", "sync":
                reloadPending = false
                revision = result["revision"]
                catalog = result["catalog"]
                let notices = catalog["notices"].list.map(\.str).joined(separator:"\n")
                let wasPending = migrationPending
                migrationPending = result["migration_pending"].yes
                if migrationPending && !wasPending {
                    report = t("Previewing 0.x. Saving catalog changes or refreshing commands will migrate your settings and create a backup.",
                               "Предпросмотр 0.x. Сохранение изменений в каталоге или обновление команд перенесёт настройки и создаст резервную копию.") + "\n\n" + notices
                } else if !migrationPending && !notices.isEmpty && UserDefaults.standard.string(forKey:"notices") != notices {
                    UserDefaults.standard.set(notices,forKey:"notices")
                    report = notices
                }
            case "activity": if rows != result.list { rows = result.list }
            case "hosts": hosts = result.list
            case "install": await call("hosts")
            case "stop": await call("activity")
            case "models", "inspect", "events", "analytics", "check": report = result.formatted
            default: break
            }
            onSuccess?(result)
        } catch is CancellationError {
            // A window or selection disappeared during a read.
        } catch {
            // Refresh the persisted baseline after a conflict or lost reply.
            // The editor retains its draft and original revision until reset.
            if action == "load" {
                reloadPending = error is EngineDisconnected
            } else if error is EngineDisconnected || action == "save" || action == "preferences" || action == "sync" {
                await call("load")
            }
            let message = error.localizedDescription
            self.error = message == "catalog changed, reload before saving"
                ? t("The catalog changed. Copy your edits, then reset to load the latest version.",
                    "Каталог изменился. Скопируйте свои правки и нажмите «Сброс», чтобы загрузить новую версию.")
                : message
        }
    }
    func send(_ action: String, _ args: [String: Doc] = [:]) { Task { await call(action, args) } }
    func poll() async {
        while !Task.isCancelled {
            await call("activity")
            try? await Task.sleep(for: .seconds(2))
        }
    }
}

@MainActor final class PanelLifecycle: NSObject, NSApplicationDelegate {
    weak var panel: Panel?
    private var initialLaunch = true

    func shouldHideOnLaunch(requested: Bool) -> Bool {
        defer { initialLaunch = false }
        return initialLaunch && requested && panel?.catalog["tray"].yes == true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        panel?.catalog["tray"].yes != true
    }
}

@main struct AgentRoutesApp: App {
    @NSApplicationDelegateAdaptor(PanelLifecycle.self) private var lifecycle
    @StateObject private var panel = Panel()
    @StateObject private var updates = Updates()

    var body: some Scene {
        Window("Agent Routes", id: "panel") {
            Dashboard().environmentObject(panel).environmentObject(updates)
                .ryokuTheme().tint(RyokuInk.accent)
                .preferredColorScheme(panel.theme == "dark" ? .dark : panel.theme == "light" ? .light : nil)
                .frame(minWidth: 800, minHeight: 540)
                .task {
                    lifecycle.panel = panel
                    await panel.call("load")
                    await panel.call("hosts")
                    await panel.call("activity")
                    updates.canRestart = { [weak panel = panel] in panel?.active == 0 }
                    if updates.automatic && !CommandLine.arguments.contains("--smoke") { updates.check() }
                    if CommandLine.arguments.contains("--smoke") {
                        guard panel.catalog["version"].int == 2 && panel.error.isEmpty else { exit(2) }
                        for page in 0...4 { panel.tab = page; try? await Task.sleep(for: .milliseconds(150)) }
                        NSApp.terminate(nil)
                    }
                    if lifecycle.shouldHideOnLaunch(requested: CommandLine.arguments.contains("--tray")) {
                        NSApp.windows.first { $0.title == "Agent Routes" }?.orderOut(nil)
                    }
                    while !Task.isCancelled {
                        if !panel.catalog["tray"].yes { await panel.call("activity") }
                        try? await Task.sleep(for: .seconds(2))
                    }
                }
        }
        .defaultSize(width: 1060, height: 750)
        MenuBarExtra(isInserted: Binding(get: { panel.catalog["tray"].yes }, set: { _ in })) {
            Tray(panel: panel)
        } label: {
            Label(panel.active == 0 ? "" : String(panel.active), systemImage: "point.3.connected.trianglepath.dotted")
                .task { await panel.poll() }
        }
    }
}

struct Tray: View {
    @ObservedObject var panel: Panel
    @Environment(\.openWindow) var openWindow
    var body: some View {
        Button("Agent Routes") {
            openWindow(id: "panel")
            NSApp.windows.first { $0.title == "Agent Routes" }?.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
        }
        Text(panel.t("Active","Активны") + " · \(panel.active)")
        Divider()
        Button(panel.t("Quit","Выйти")) { NSApp.terminate(nil) }
    }
}

struct Dashboard: View {
    @EnvironmentObject var p: Panel
    var tabs: [RyokuTab] {
        let names = [p.t("Activity","Активность"),p.t("Routes","Маршруты"),p.t("Workflows","Сценарии"),
                     p.t("Integrations","Интеграции"),p.t("Settings","Настройки")]
        let symbols = ["waveform","point.3.connected.trianglepath.dotted","square.3.layers.3d","puzzlepiece.extension","gearshape"]
        let counts = p.tabCounts
        return names.indices.map { RyokuTab(id: $0, title: names[$0], symbol: symbols[$0], count: counts[$0]) }
    }
    var body: some View {
        VStack(spacing: 0) {
            VStack(spacing: 12) {
                HStack {
                    Label("Agent Routes", systemImage: "point.3.connected.trianglepath.dotted").font(RyokuType.title)
                    Spacer()
                    if p.tab != 4 {
                        TextField(p.t("Search","Поиск"), text: $p.query).textFieldStyle(.roundedBorder).frame(width: 220)
                    }
                }.frame(height: 42)
                GlassTabs(tabs, selection: $p.tab)
                    .accessibilityLabel(p.t("Section", "Раздел"))
            }.padding(.horizontal, RyokuMetrics.inset).padding(.top, 14).padding(.bottom, 12)
            Divider()
            ZStack {
                Activity().ryokuTabPage(active: p.tab == 0)
                Library(group: "routes").ryokuTabPage(active: p.tab == 1)
                Library(group: "workflows").ryokuTabPage(active: p.tab == 2)
                Library(group: "targets").ryokuTabPage(active: p.tab == 3)
                Preferences().ryokuTabPage(active: p.tab == 4)
            }
        }
        .environment(\.locale, p.locale)
        .onChange(of: p.tab) { p.query = "" }
        .alert(p.error, isPresented: Binding(get: { !p.error.isEmpty }, set: { if !$0 { p.error = "" } })) { Button("OK") {} }
        .sheet(isPresented: Binding(get: { !p.report.isEmpty }, set: { if !$0 { p.report = "" } })) {
            VStack {
                ScrollView { Text(verbatim: p.report).font(.body.monospaced()).textSelection(.enabled) }
                Button(p.t("Close","Закрыть")) { p.report = "" }.keyboardShortcut(.cancelAction)
            }.padding().frame(width: 650, height: 500)
        }
    }
}
