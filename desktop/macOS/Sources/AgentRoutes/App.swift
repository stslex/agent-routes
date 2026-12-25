import SwiftUI
import RyokuDesign

#if !arch(arm64)
#error("Agent Routes requires Apple Silicon")
#endif

@MainActor final class Panel: ObservableObject {
    @Published var catalog: Doc = .null
    @Published var revision = Doc.null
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
    let engine = PanelPipe()
    var active: Int {
        rows.flatMap { $0["workers"].list }.filter { ["running","queued","cancelling"].contains($0["state"].str) }.count
    }
    func t(_ en: String, _ ru: String) -> String {
        (language == "ru" || language == "system" && Locale.current.language.languageCode?.identifier == "ru") ? ru : en
    }
    func call(_ action: String, _ args: [String: Doc] = [:], onSuccess: ((Doc) -> Void)? = nil) async {
        do {
            let result = try await engine.send(action == "journal" ? "events" : action, args)
            switch action {
            case "load", "save", "preferences", "sync":
                revision = result["revision"]
                catalog = result["catalog"]
                let notices = catalog["notices"].list.map(\.str).joined(separator:"\n")
                if !notices.isEmpty && UserDefaults.standard.string(forKey:"notices") != notices {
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
        } catch let failure as EngineDisconnected {
            // Refresh the persisted revision without replaying a possibly completed save.
            if action != "load" { await call("load") }
            self.error = failure.localizedDescription
        } catch { self.error = error.localizedDescription }
    }
    func send(_ action: String, _ args: [String: Doc] = [:]) { Task { await call(action, args) } }
    func poll() async {
        while !Task.isCancelled {
            await call("activity")
            try? await Task.sleep(for: .seconds(2))
        }
    }
}

@main struct AgentRoutesApp: App {
    @StateObject private var panel = Panel()
    @StateObject private var updates = Updates()

    var body: some Scene {
        Window("Agent Routes", id: "panel") {
            Dashboard().environmentObject(panel).environmentObject(updates)
                .ryokuTheme().tint(RyokuInk.accent)
                .preferredColorScheme(panel.theme == "dark" ? .dark : panel.theme == "light" ? .light : nil)
                .frame(minWidth: 800, minHeight: 540)
                .task {
                    await panel.call("load")
                    await panel.call("hosts")
                    await panel.call("activity")
                    updates.canRestart = { [weak panel] in panel?.active == 0 }
                    if updates.automatic && !CommandLine.arguments.contains("--smoke") { updates.check() }
                    if CommandLine.arguments.contains("--smoke") {
                        guard panel.catalog["version"].int == 2 && panel.error.isEmpty else { exit(2) }
                        for page in 0...4 { panel.tab = page; try? await Task.sleep(for: .milliseconds(150)) }
                        NSApp.terminate(nil)
                    }
                    if CommandLine.arguments.contains("--tray") && panel.catalog["tray"].yes {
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
        Button("Agent Routes") { openWindow(id: "panel"); NSApp.activate(ignoringOtherApps: true) }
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
        return names.indices.map { RyokuTab(id: $0, title: names[$0], symbol: symbols[$0], count: 0) }
    }
    var body: some View {
        VStack(spacing: 0) {
            VStack(spacing: 12) {
                HStack {
                    Label("Agent Routes", systemImage: "point.3.connected.trianglepath.dotted").font(.title2.bold())
                    Spacer()
                    if p.tab != 4 {
                        TextField(p.t("Search","Поиск"), text: $p.query).textFieldStyle(.roundedBorder).frame(width: 220)
                    }
                }
                GlassTabs(tabs, selection: $p.tab)
            }.padding()
            Divider()
            ZStack {
                Activity().ryokuTabPage(active: p.tab == 0)
                Library(group: "routes").ryokuTabPage(active: p.tab == 1)
                Library(group: "workflows").ryokuTabPage(active: p.tab == 2)
                Library(group: "targets").ryokuTabPage(active: p.tab == 3)
                Preferences().ryokuTabPage(active: p.tab == 4)
            }
        }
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
