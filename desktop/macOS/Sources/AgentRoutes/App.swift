import SwiftUI
import RyokuDesign

#if !arch(arm64)
#error("Agent Routes requires Apple Silicon")
#endif

@MainActor final class Panel: ObservableObject {
    @Published var catalog: Doc = .null
    @Published var revision = Doc.null
    @Published var migrationPending = false
    @Published private(set) var writingPreferences = false
    @Published var rows: [Doc] = []
    @Published var hosts: [Doc] = []
    @Published var error = ""
    @Published var report = ""
    @Published var tab = CommandLine.arguments.contains("--routes") ? 1 : 0
    @Published var query = ""
    @Published var language = UserDefaults.standard.string(forKey: "language") ?? UserDefaults.standard.string(forKey: "interfaceLanguage") ?? "system" {
        didSet { UserDefaults.standard.set(language, forKey: "language") }
    }
    @Published var theme = UserDefaults.standard.string(forKey: "theme") ?? "system" {
        didSet { UserDefaults.standard.set(theme, forKey: "theme") }
    }
    let engine: PanelPipe
    let routes = EditorSession("routes")
    let workflows = EditorSession("workflows")
    let integrations = EditorSession("targets")
    var editors: [EditorSession] { [routes, workflows, integrations] }
    var hasDraft: Bool { editors.contains { $0.dirty || $0.busy } }
    var canWritePreferences: Bool { revision != .null && !writingPreferences }
    var canRestart: Bool { !writingPreferences && !hasDraft && active == 0 && error.isEmpty && revision != .null }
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
                let notices = catalog["notices"].list.map { notice($0.str) }.joined(separator:"\n")
                let wasPending = migrationPending
                migrationPending = result["migration_pending"].yes
                for editor in editors { editor.refresh(self) }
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
            // Each editor adopts the new revision only if its baseline is unchanged.
            if action == "load" {
                reloadPending = error is EngineDisconnected
            } else if error is EngineDisconnected || action == "save" || action == "preferences" || action == "sync" {
                await call("load")
            }
            let message = error.localizedDescription
            self.error = message == "catalog changed, reload before saving"
                ? t("The catalog changed. Retry if this entry is unchanged. If it changed, copy your edits before resetting.",
                    "Каталог изменился. Если запись прежняя, повторите сохранение. Если её тоже изменили, скопируйте свои правки перед сбросом.")
                : self.message(message)
        }
    }
    func send(_ action: String, _ args: [String: Doc] = [:]) { Task { await call(action, args) } }
    @discardableResult
    func writePreferences(_ values: [String: Doc]? = nil) -> Task<Void, Never>? {
        guard canWritePreferences else { return nil }
        writingPreferences = true
        var args = values ?? [:]
        args["revision"] = revision
        return Task {
            defer { writingPreferences = false }
            await call(values == nil ? "sync" : "preferences", args)
        }
    }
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
    private var pollTask: Task<Void, Never>?
    private var item: NSStatusItem?
    private var lease: FileHandle?
    private var smokeStarted = false
    var reopen: (() -> Void)?

    func applicationWillFinishLaunching(_ notification: Notification) {
        do {
            let env = ProcessInfo.processInfo.environment
            let root = env["XDG_STATE_HOME"].flatMap { $0.hasPrefix("/") ? $0 : nil }
                ?? (env["HOME"] ?? NSHomeDirectory()) + "/.local/state"
            let directory = URL(fileURLWithPath: root).appendingPathComponent("agent-routes")
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
            let path = directory.appendingPathComponent("panel-v2.lock").path
            let fd = open(path, O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0o600)
            guard fd >= 0 else { throw Problem("Cannot open panel lock") }
            lease = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
            let center = DistributedNotificationCenter.default()
            let name = Notification.Name("io.github.stslex.AgentRoutes.showPanel")
            guard flock(fd, LOCK_EX | LOCK_NB) == 0 else {
                guard errno == EWOULDBLOCK else { throw Problem("Cannot lock panel") }
                if !CommandLine.arguments.contains("--tray") {
                    center.postNotificationName(name, object: path, userInfo: ["routes": CommandLine.arguments.contains("--routes")],
                                                deliverImmediately: true)
                }
                exit(0)
            }
            center.addObserver(self, selector: #selector(reveal(_:)), name: name, object: path)
        } catch {
            FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
            exit(2)
        }
    }

    @objc private func reveal(_ note: Notification) {
        if note.userInfo?["routes"] as? Bool == true { panel?.tab = 1 }
        reopen?()
    }

    func updateTray() {
        guard let panel, panel.catalog["tray"].yes else {
            if let item { NSStatusBar.system.removeStatusItem(item) }
            item = nil
            return
        }
        if item == nil {
            item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
            let button = item?.button
            button?.image = NSImage(systemSymbolName: "point.3.connected.trianglepath.dotted",
                                    accessibilityDescription: "Agent Routes")
            button?.imagePosition = .imageLeading
            button?.target = self
            button?.action = #selector(activateTray(_:))
            button?.sendAction(on: [.leftMouseUp, .rightMouseUp])
        }
        item?.button?.title = panel.active > 0 ? " \(panel.active)" : ""
        item?.button?.toolTip = "Agent Routes · \(panel.active)"
    }

    @objc private func activateTray(_ button: NSStatusBarButton) {
        guard NSApp.currentEvent?.type == .rightMouseUp, let panel else { reopen?(); return }
        let menu = NSMenu()
        menu.addItem(withTitle: "Agent Routes", action: #selector(showPanel), keyEquivalent: "").target = self
        menu.addItem(.separator())
        menu.addItem(withTitle: panel.t("Quit", "Выйти"), action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        menu.popUp(positioning: nil, at: NSPoint(x: 0, y: button.bounds.height), in: button)
    }

    @objc private func showPanel() { reopen?() }

    // One polling loop across the window and menu bar. Cancelling a blocked
    // read disconnects the child. Writes continue to completion exactly once.
    func setPolling(_ enabled: Bool) {
        pollTask?.cancel()
        pollTask = nil
        guard enabled, let panel else { return }
        pollTask = Task { [weak self] in
            while !Task.isCancelled {
                await panel.call("activity")
                self?.updateTray()
                try? await Task.sleep(for: .seconds(2))
            }
        }
    }

    func smoke(_ panel: Panel) {
        guard !smokeStarted else { return }
        smokeStarted = true
        Task {
            func log(_ text: String) { FileHandle.standardError.write(Data(("Smoke: " + text + "\n").utf8)) }
            guard panel.catalog["version"].int == 2, panel.error.isEmpty,
                  panel.migrationPending == CommandLine.arguments.contains("--expect-legacy") else {
                log("unexpected catalog or panel error")
                exit(2)
            }
            if panel.migrationPending {
                guard !panel.report.isEmpty else { exit(3) }
                log("migration notice")
                try? await Task.sleep(for: .milliseconds(300))
                panel.report = ""
            }
            for (theme, language) in [("light","en"), ("dark","ru")] {
                panel.theme = theme
                panel.language = language
                for page in 0...4 {
                    panel.tab = page
                    try? await Task.sleep(for: .milliseconds(200))
                    log("\(theme) \(language) tab \(page)")
                }
            }
            if !panel.migrationPending {
                let app = Bundle.main.bundleURL
                let release = Release(tag_name: "macos-v" + Updates.current, draft: false, prerelease: false, assets: [])
                do {
                    try release.validate(app, installed: app)
                    let fm = FileManager.default
                    let link = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
                    try fm.createSymbolicLink(at: link, withDestinationURL: app.deletingLastPathComponent())
                    defer { try? fm.removeItem(at: link) }
                    try release.validate(link.appendingPathComponent(app.lastPathComponent), installed: app)
                }
                catch { log(error.localizedDescription); exit(9) }
                log("updater verified extracted app")
                guard await exerciseCanvas(panel, log: log) else { log("node did not move"); exit(8) }
                log("mouse drag updated layout")
            }
            if panel.catalog["tray"].yes {
                guard let window = NSApp.windows.first(where: { $0.title == "Agent Routes" && $0.isVisible }),
                      let button = item?.button else { log("missing window or status button"); exit(4) }
                window.performClose(nil)
                try? await Task.sleep(for: .milliseconds(400))
                guard !window.isVisible else { exit(5) }
                log("window closed")
                button.performClick(nil)
                for _ in 0..<50 {
                    if NSApp.windows.contains(where: { $0.title == "Agent Routes" && $0.isVisible }) { break }
                    try? await Task.sleep(for: .milliseconds(100))
                }
                guard NSApp.windows.contains(where: { $0.title == "Agent Routes" && $0.isVisible }) else { exit(6) }
                log("menu bar restored window")
            }
            guard panel.error.isEmpty else { exit(7) }
            log("completed")
            NSApp.terminate(nil)
        }
    }

    // Send window-local AppKit events to a real SwiftUI canvas. The editor is
    // detached from the installed catalog, including during upgrade previews.
    private func exerciseCanvas(_ panel: Panel, log: (String) -> Void) async -> Bool {
        let editor = EditorSession("workflows")
        let node: Doc = .object(["id": .string("check"), "phase": .string("review")])
        editor.draft["graph"]["nodes"] = .array([node])
        let view = GraphCanvas(editor: editor, current: .constant(0)).environmentObject(panel)
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 540, height: 180),
                              styleMask: [.titled], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = NSHostingView(rootView: view)
        window.center()
        window.makeKeyAndOrderFront(nil)
        defer { window.close() }
        try? await Task.sleep(for: .milliseconds(400))
        func target(in root: NSView) -> NodeMouseView? {
            if let node = root as? NodeMouseView { return node }
            for child in root.subviews {
                if let node = target(in: child) { return node }
            }
            return nil
        }
        guard let content = window.contentView else { return false }
        content.layoutSubtreeIfNeeded()
        guard let mouse = target(in: content), !mouse.bounds.isEmpty else {
            log("missing node hit area")
            return false
        }
        let center = mouse.convert(NSPoint(x: mouse.bounds.midX, y: mouse.bounds.midY), to: nil)
        let hit = content.hitTest(content.superview?.convert(center, from: nil) ?? center)
        log("hit area \(String(describing: hit.map { type(of: $0) }))")
        log("drag from \(center) in \(content.bounds.size)")
        let events: [(NSEvent.EventType, CGFloat, CGFloat)] = [
            (.leftMouseDown, 0, 0), (.leftMouseDragged, 23, 8),
            (.leftMouseDragged, 64, 32), (.leftMouseUp, 64, 32)
        ]
        for id in ["", "renamed"] {
            editor.stageID(id, for: "check")
            for (type, x, y) in events {
                guard let event = NSEvent.mouseEvent(with: type, location: NSPoint(x: center.x + x, y: center.y - y),
                        modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime, windowNumber: window.windowNumber,
                        context: nil, eventNumber: 1, clickCount: 1, pressure: type == .leftMouseUp ? 0 : 1) else { return false }
                window.sendEvent(event)
                try? await Task.sleep(for: .milliseconds(100))
            }
            if id.isEmpty && (!editor.undo.isEmpty || editor.draft["layout"] != .null) { return false }
        }
        guard editor.undo.count == 2, editor.undo[1]["graph"]["nodes"][0]["id"].str == "renamed",
              editor.draft["layout"]["check"] == .null else { return false }
        let position = editor.draft["layout"]["renamed"]
        log("drag saved \(position[0].int), \(position[1].int)")
        return position == .array([.number(81), .number(44)])
    }

    func shouldHideOnLaunch(requested: Bool) -> Bool {
        defer { initialLaunch = false }
        return initialLaunch && requested && panel?.catalog["tray"].yes == true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        panel?.catalog["tray"].yes != true
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let panel, panel.hasDraft else { return .terminateNow }
        guard !panel.editors.contains(where: { $0.busy }) else { return .terminateCancel }
        let alert = NSAlert()
        alert.messageText = panel.t("Discard unsaved changes and quit?", "Выйти без сохранения изменений?")
        alert.addButton(withTitle: panel.t("Keep editing", "Продолжить редактирование"))
        alert.addButton(withTitle: panel.t("Discard and quit", "Выйти без сохранения"))
        return alert.runModal() == .alertSecondButtonReturn ? .terminateNow : .terminateCancel
    }
}

@main struct AgentRoutesApp: App {
    @NSApplicationDelegateAdaptor(PanelLifecycle.self) private var lifecycle
    @StateObject private var panel = Panel()
    @StateObject private var updates = Updates()
    @Environment(\.openWindow) private var openWindow

    var body: some Scene {
        Window("Agent Routes", id: "panel") {
            Dashboard().environmentObject(panel).environmentObject(updates)
                .ryokuTheme().tint(RyokuInk.accent)
                .preferredColorScheme(panel.theme == "dark" ? .dark : panel.theme == "light" ? .light : nil)
                .frame(minWidth: 800, minHeight: 540)
                .onChange(of: panel.catalog["tray"]) { lifecycle.updateTray() }
                .onDisappear { lifecycle.setPolling(panel.catalog["tray"].yes) }
                .task {
                    lifecycle.panel = panel
                    lifecycle.reopen = {
                        openWindow(id: "panel")
                        NSApp.activate()
                        NSApp.windows.first { $0.title == "Agent Routes" }?.makeKeyAndOrderFront(nil)
                    }
                    lifecycle.setPolling(false)
                    await panel.call("load")
                    await panel.call("hosts")
                    await panel.call("activity")
                    guard !Task.isCancelled else { return }
                    updates.canRestart = { [weak panel = panel] in panel?.canRestart == true }
                    lifecycle.updateTray()
                    if CommandLine.arguments.contains("--smoke") {
                        lifecycle.smoke(panel)
                        return
                    }
                    updates.startMonitoring()
                    if lifecycle.shouldHideOnLaunch(requested: CommandLine.arguments.contains("--tray")) {
                        NSApp.windows.first { $0.title == "Agent Routes" }?.orderOut(nil)
                    }
                    lifecycle.setPolling(true)
                }
        }
        .defaultSize(width: 1060, height: 750)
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
                Library(editor: p.routes).ryokuTabPage(active: p.tab == 1)
                Library(editor: p.workflows).ryokuTabPage(active: p.tab == 2)
                Library(editor: p.integrations).ryokuTabPage(active: p.tab == 3)
                Preferences().ryokuTabPage(active: p.tab == 4)
            }
        }
        .environment(\.locale, p.locale)
        .onChange(of: p.tab) {
            NSApp.keyWindow?.makeFirstResponder(nil)
            p.query = ""
        }
        .alert(p.error, isPresented: Binding(get: { !p.error.isEmpty }, set: { if !$0 { p.error = "" } })) { Button("OK") {} }
        .sheet(isPresented: Binding(get: { !p.report.isEmpty }, set: { if !$0 { p.report = "" } })) {
            VStack {
                ScrollView { Text(verbatim: p.report).font(.body.monospaced()).textSelection(.enabled) }
                Button(p.t("Close","Закрыть")) { p.report = "" }.keyboardShortcut(.cancelAction)
            }.padding().frame(width: 650, height: 500)
        }
    }
}
