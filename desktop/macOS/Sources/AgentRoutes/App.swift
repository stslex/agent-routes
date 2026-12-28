import SwiftUI
import SlexUi

#if !arch(arm64)
#error("Agent Routes requires Apple Silicon")
#endif

@MainActor @Observable final class Panel {
    var catalog: Doc = .null
    var accessCommands: [Doc] = []
    var teamPolicies: Doc = .null
    var revision = Doc.null
    var migrationPending = false
    private(set) var writingPreferences = false
    private(set) var writingAccess = false
    var rows: [Doc] = []
    var usageRuns = 0
    var hosts: [Doc] = []
    var windowActive = true
    var error = ""
    var report = ""
    var tab = CommandLine.arguments.contains("--routes") ? 1 : 0
    var query = ""
    var language = UserDefaults.standard.string(forKey: "language") ?? UserDefaults.standard.string(forKey: "interfaceLanguage") ?? AppProfile.defaultLanguage {
        didSet { UserDefaults.standard.set(language, forKey: "language") }
    }
    var theme = UserDefaults.standard.string(forKey: "theme") ?? "system" {
        didSet { UserDefaults.standard.set(theme, forKey: "theme") }
    }
    let engine: PanelPipe
    let modelReader: PanelPipe
    let routes = EditorSession("routes")
    let workflows = EditorSession("workflows")
    let integrations = EditorSession("targets")
    var editors: [EditorSession] { [routes, workflows, integrations] }
    var keepsRunningInMenuBar: Bool { catalog["tray"].yes }
    var hasDraft: Bool { editors.contains { $0.dirty || $0.busy } }
    var canWritePreferences: Bool { revision != .null && !writingPreferences }
    var canRestart: Bool { !writingPreferences && !writingAccess && !hasDraft && active == 0 && error.isEmpty && revision != .null }
    @ObservationIgnored private var reloadPending = false
    init(engine: PanelPipe = PanelPipe()) {
        self.engine = engine
        modelReader = engine.makeReader()
    }
    var active: Int {
        rows.flatMap { $0["workers"].list }.filter { ["running","queued","cancelling"].contains($0["state"].str) }.count
    }
    var tabCounts: [Int] {
        #if DEBUG && AGENT_ROUTES_DEMO
        let simulated = 1
        #else
        let simulated = 0
        #endif
        return [Set(rows.map(\.invocationID)).count + simulated, catalog["routes"].fields.count,
         catalog["workflows"].fields.count, catalog["targets"].fields.count, usageRuns, hosts.count]
    }
    func t(_ en: String, _ ru: String) -> String {
        (language == "ru" || language == "system" && Locale.current.language.languageCode?.identifier == "ru") ? ru : en
    }
    var locale: Locale { language == "system" ? .current : Locale(identifier: language) }
    func call(_ action: String, _ args: [String: Doc] = [:], onSuccess: ((Doc) -> Void)? = nil) async {
        if action == "activity" && reloadPending { await call("load") }
        let access = action.hasPrefix("project_access_")
        let changingAccess = action == "project_access_grant" || action == "project_access_revoke"
        if changingAccess {
            guard !writingAccess else { return }
            writingAccess = true
        }
        defer { if changingAccess { writingAccess = false } }
        do {
            // Account probes can reach the normal pipe timeout. Keep permission
            // requests ordered on the provider pipe, independently of activity.
            let pipe = access ? modelReader : engine
            let result = try await pipe.send(action == "journal" ? "events" : action, args,
                                             deadlineAfter: access ? 60_000_000_000 : nil)
            switch action {
            case "load", "save", "preferences", "sync":
                reloadPending = false
                revision = result["revision"]
                catalog = result["catalog"]
                accessCommands = result["commands"].list.filter { $0["ready"] != .bool(false) }
                teamPolicies = result["team_policies"]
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
            case "check":
                report = result["valid"].yes ? t("Workflow is valid.", "Сценарий прошёл проверку.") : result.formatted
            case "models", "inspect", "events": report = result.formatted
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
    func poll(didUpdate: () -> Void = {}) async {
        while !Task.isCancelled {
            await call("activity")
            guard !Task.isCancelled else { return }
            didUpdate()
            let delay = windowActive && tab == 0 ? (active > 0 ? 500 : 1000) : 2000
            try? await Task.sleep(for: .milliseconds(delay))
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
    var openPanel: (() -> Void)?
    private var panelWindow: NSWindow? {
        NSApp.windows.first { $0.title == AppProfile.name && $0.sheetParent == nil }
    }

    func applicationWillFinishLaunching(_ notification: Notification) {
        do {
            let env = AppProfile.engineEnvironment ?? ProcessInfo.processInfo.environment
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
            #if DEBUG && AGENT_ROUTES_DEMO
            try AppProfile.prepareDemo()
            #endif
            center.addObserver(self, selector: #selector(reveal(_:)), name: name, object: path)
            NotificationCenter.default.addObserver(self, selector: #selector(panelWillClose(_:)),
                                                   name: NSWindow.willCloseNotification, object: nil)
        } catch {
            FileHandle.standardError.write(Data((error.localizedDescription + "\n").utf8))
            exit(2)
        }
    }

    @objc private func reveal(_ note: Notification) {
        if note.userInfo?["routes"] as? Bool == true { panel?.tab = 1 }
        showPanel()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        guard openPanel != nil else { return true }
        showPanel()
        return false
    }

    @objc private func panelWillClose(_ note: Notification) {
        guard let window = note.object as? NSWindow, window.title == AppProfile.name,
              window.sheetParent == nil, panel?.keepsRunningInMenuBar == true else { return }
        enterBackground()
    }

    func enterBackground() {
        guard panel?.keepsRunningInMenuBar == true else { return }
        updateTray()
        panel?.windowActive = false
        NSApp.setActivationPolicy(.accessory)
    }

    func closePanel() {
        guard let window = panelWindow, window.attachedSheet == nil else { return }
        window.performClose(nil)
    }

    @objc private func showPanel() {
        if NSApp.activationPolicy() != .regular { NSApp.setActivationPolicy(.regular) }
        if panelWindow?.isVisible != true { openPanel?() }
        if let window = panelWindow {
            if window.isMiniaturized { window.deminiaturize(nil) }
            window.makeKeyAndOrderFront(nil)
        }
        NSApp.activate()
    }

    func updateTray() {
        guard let panel, panel.keepsRunningInMenuBar else {
            if let item { NSStatusBar.system.removeStatusItem(item) }
            item = nil
            // A preference write can finish after the panel has closed.
            if NSApp.activationPolicy() == .accessory { showPanel() }
            return
        }
        if item == nil {
            item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
            let button = item?.button
            button?.image = NSImage(systemSymbolName: "point.3.connected.trianglepath.dotted",
                                    accessibilityDescription: AppProfile.name)
            button?.imagePosition = .imageLeading
            button?.target = self
            button?.action = #selector(activateTray(_:))
            button?.sendAction(on: [.leftMouseUp, .rightMouseUp])
        }
        item?.button?.title = panel.active > 0 ? " \(panel.active)" : ""
        item?.button?.toolTip = "\(AppProfile.name) · \(panel.active)"
    }

    @objc private func activateTray(_ button: NSStatusBarButton) {
        guard NSApp.currentEvent?.type == .rightMouseUp, let panel else { showPanel(); return }
        let menu = NSMenu()
        menu.addItem(withTitle: AppProfile.name, action: #selector(showPanel), keyEquivalent: "").target = self
        menu.addItem(.separator())
        menu.addItem(withTitle: panel.t("Quit", "Выйти"), action: #selector(NSApplication.terminate(_:)),
                     keyEquivalent: "").target = NSApp
        menu.popUp(positioning: nil, at: NSPoint(x: 0, y: button.bounds.height), in: button)
    }

    // One polling loop across the window and menu bar. Cancelling a blocked
    // read disconnects the child. Writes continue to completion exactly once.
    func setPolling(_ enabled: Bool) {
        guard enabled != (pollTask != nil) else { return }
        pollTask?.cancel()
        pollTask = nil
        guard enabled, let panel else { return }
        pollTask = Task { [weak self] in
            await panel.poll { self?.updateTray() }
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
                for page in panel.tabCounts.indices {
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
                guard let window = NSApp.windows.first(where: { $0.title == AppProfile.name && $0.isVisible }),
                      let button = item?.button else { log("missing window or status button"); exit(4) }
                window.performClose(nil)
                try? await Task.sleep(for: .milliseconds(400))
                guard !window.isVisible else { exit(5) }
                log("window closed")
                button.performClick(nil)
                for _ in 0..<50 {
                    if NSApp.windows.contains(where: { $0.title == AppProfile.name && $0.isVisible }) { break }
                    try? await Task.sleep(for: .milliseconds(100))
                }
                guard NSApp.windows.contains(where: { $0.title == AppProfile.name && $0.isVisible }) else { exit(6) }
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
        let view = GraphCanvas(editor: editor, current: .constant(0)).environment(panel)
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
        return initialLaunch && requested && panel?.keepsRunningInMenuBar == true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        panel?.keepsRunningInMenuBar != true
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
    @State private var panel = Panel(engine: PanelPipe(environment: AppProfile.engineEnvironment))
    @StateObject private var updates = Updates()
    @Environment(\.openWindow) private var openWindow
    @Environment(\.scenePhase) private var phase

    var body: some Scene {
        Window(Text(verbatim: AppProfile.name), id: "panel") {
            Dashboard().environment(panel).environmentObject(updates)
                .slexTheme().tint(SlexInk.accent)
                .ignoresSafeArea(.container, edges: .top)
                .frame(minWidth: 800, minHeight: 540)
                .onChange(of: panel.keepsRunningInMenuBar) { lifecycle.updateTray() }
                .onChange(of: phase, initial: true) { panel.windowActive = phase == .active }
                .onDisappear {
                    panel.windowActive = false
                    lifecycle.setPolling(panel.keepsRunningInMenuBar)
                }
                .task {
                    lifecycle.panel = panel
                    lifecycle.openPanel = { openWindow(id: "panel") }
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
                        NSApp.windows.first { $0.title == AppProfile.name }?.orderOut(nil)
                        lifecycle.enterBackground()
                    }
                    lifecycle.setPolling(true)
                }
        }
        .windowStyle(.hiddenTitleBar)
        .defaultSize(width: 1180, height: 780)
        .commands {
            // Redirect only the shortcut. Explicit Quit, updates and logout
            // must still use the ordinary termination and draft checks.
            CommandGroup(replacing: .appTermination) {
                if panel.keepsRunningInMenuBar {
                    Button(panel.t("Keep in Background", "Оставить в фоне")) {
                        lifecycle.closePanel()
                    }.keyboardShortcut("q")
                    Divider()
                    quitCommand
                } else {
                    quitCommand.keyboardShortcut("q")
                }
            }
        }
    }

    private var quitCommand: some View {
        Button(panel.t("Quit", "Завершить") + " " + AppProfile.name) { NSApp.terminate(nil) }
    }
}

struct Dashboard: View {
    @Environment(Panel.self) var p
    var tabs: [SlexTab] {
        let names = [p.t("Activity","Активность"),p.t("Routes","Маршруты"),p.t("Workflows","Сценарии"),
                     p.t("Integrations","Интеграции"),p.t("Usage","Расходы"),p.t("Settings","Настройки")]
        let symbols = ["waveform","point.3.connected.trianglepath.dotted","square.3.layers.3d","puzzlepiece.extension","chart.bar.xaxis","gearshape"]
        let counts = p.tabCounts
        return names.indices.map { SlexTab(id: $0, title: names[$0], symbol: symbols[$0], count: counts[$0]) }
    }
    @Environment(\.slexMotion) private var motion
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        @Bindable var p = p
        let sections = tabs
        let current = sections.first { $0.id == p.tab } ?? sections[0]
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                Text(current.title)
                    .font(.system(size: 23, weight: .semibold, design: .rounded))
                    .contentTransition(motion.enabled ? .opacity : .identity)
                    .animation(motion.settle, value: current.id)
                CountText(current.count).font(SlexType.detail)
                    .padding(.horizontal, 8).frame(minHeight: 21)
                    .background(.primary.opacity(0.06), in: Capsule())
                Spacer()
                #if DEBUG && AGENT_ROUTES_DEMO
                Label("Demo", systemImage: "hammer.fill")
                    .font(SlexType.badge).foregroundStyle(SlexInk.secondary)
                #endif
                DashboardSearch(workflows: p.workflows)
            }
            .padding(.leading, 104).padding(.trailing, 22)
            .frame(height: 58)
            .background { Color.clear.contentShape(Rectangle()).gesture(WindowDragGesture()) }
            HStack(alignment: .top, spacing: 12) {
                GlassRail(sections, selection: $p.tab)
                    .accessibilityLabel(p.t("Section", "Раздел"))
                DashboardPages(selection: p.tab)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(scheme == .dark ? Color.black.opacity(0.15) : Color.white.opacity(0.22))
                    .clipShape(RoundedRectangle(cornerRadius: 19, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 19, style: .continuous)
                        .strokeBorder(.primary.opacity(0.09)).allowsHitTesting(false))
            }
            .padding(.horizontal, 14).padding(.bottom, 14)
        }
        // A single backdrop stays still while the page layers transition.
        .background {
            let dark = scheme == .dark
            LinearGradient(colors: dark ? [.clear, .black.opacity(0.17), .black.opacity(0.24)]
                                        : [.white.opacity(0.15), .clear, .black.opacity(0.045)],
                           startPoint: .topLeading, endPoint: .bottomTrailing)
                .overlay {
                    RadialGradient(colors: [.white.opacity(dark ? 0.11 : 0.38), .clear],
                                   center: UnitPoint(x: 0.04, y: 0.1), startRadius: 0, endRadius: 290)
                }
                .ignoresSafeArea()
            PanelAppearance(theme: p.theme)
        }
        .slexWindowGlass()
        .environment(\.locale, p.locale)
        .onChange(of: p.tab) { if !p.query.isEmpty { p.query = "" } }
        .alert(p.error, isPresented: Binding(get: { !p.error.isEmpty }, set: { if !$0 { p.error = "" } })) { Button("OK") {} }
        .sheet(isPresented: Binding(get: { !p.report.isEmpty }, set: { if !$0 { p.report = "" } })) {
            VStack {
                ScrollView { Text(verbatim: p.report).font(.body.monospaced()).textSelection(.enabled) }
                Button(p.t("Close","Закрыть")) { p.report = "" }.keyboardShortcut(.cancelAction)
            }.padding().frame(width: 650, height: 500)
        }
    }
}

// All persistent hosting views inherit their appearance from this window.
// Clearing an explicit appearance reconnects them to macOS immediately, even
// while the window stays key. Do not retain a competing preferredColorScheme.
struct PanelAppearance: NSViewRepresentable {
    let theme: String

    final class Anchor: NSView {
        var theme = "system"
        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            applyTheme()
        }

        func applyTheme() {
            guard let window else { return }
            let name: NSAppearance.Name? = switch theme {
            case "dark": .darkAqua
            case "light": .aqua
            default: nil
            }
            guard window.appearance?.name != name else { return }
            window.appearance = name.flatMap { NSAppearance(named: $0) }
            window.contentView?.needsDisplay = true
        }
    }

    func makeNSView(context: Context) -> Anchor { Anchor() }
    func updateNSView(_ view: Anchor, context: Context) {
        view.theme = theme
        view.applyTheme()
    }
}

private struct DashboardSearch: View {
    @Environment(Panel.self) var p
    @ObservedObject var workflows: EditorSession
    @FocusState private var searching: Bool

    var body: some View {
        @Bindable var p = p
        if p.tab != 5 && (p.tab != 2 || !workflows.editingWorkflow) {
            HStack(spacing: 7) {
                Button {
                    if searching, let editor = NSApp.keyWindow?.firstResponder as? NSTextView, editor.isFieldEditor {
                        editor.selectAll(nil)
                    } else {
                        searching = true
                    }
                } label: {
                    Image(systemName: "magnifyingglass").foregroundStyle(SlexInk.secondary)
                }
                .buttonStyle(.plain).focusable(false)
                .keyboardShortcut("f", modifiers: .command)
                .help(p.t("Find", "Найти") + "  ⌘F")
                .accessibilityLabel(p.t("Find", "Найти"))
                TextField(p.t("Search", "Поиск"), text: $p.query)
                    .textFieldStyle(.plain).focused($searching).focusEffectDisabled()
                if p.query.isEmpty && !searching {
                    Text("⌘F").font(SlexType.badge).foregroundStyle(SlexInk.secondary)
                        .accessibilityHidden(true)
                } else if !p.query.isEmpty {
                    Button { p.query = ""; searching = true } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain).accessibilityLabel(p.t("Clear", "Очистить"))
                }
            }
            .padding(.horizontal, 12).frame(width: 220, height: 32)
            .background { SlexGlass(in: Capsule()).clipShape(Capsule()) }
            .overlay(Capsule().strokeBorder(.primary.opacity(searching ? 0.44 : 0.1)).allowsHitTesting(false))
        }
    }
}

// Keep each form's responder chain, scroll position and draft alive. Switching
// visibility in AppKit avoids invalidating every control's isEnabled value.
private struct DashboardPages: NSViewRepresentable {
    @Environment(Panel.self) private var panel
    @EnvironmentObject private var updates: Updates
    @Environment(\.slexMotion) private var motion
    let selection: Int

    func makeNSView(context: Context) -> NSView {
        let container = NSView()
        for index in panel.tabCounts.indices {
            let page = DashboardPage(index: index, panel: panel)
                .toggleStyle(SlexToggleStyle())
                .environment(panel).environmentObject(updates)
                .slexTheme().tint(SlexInk.accent)
            let host = NSHostingView(rootView: page)
            host.sizingOptions = []
            host.wantsLayer = true
            host.autoresizingMask = [.width, .height]
            host.isHidden = index != selection
            container.addSubview(host)
        }
        return container
    }

    func updateNSView(_ container: NSView, context: Context) {
        let pages = container.subviews
        guard pages.indices.contains(selection) else { return }
        let previous = pages.firstIndex { !$0.isHidden }
        guard previous != selection else { return }
        for (index, page) in pages.enumerated() where !page.isHidden && index != selection {
            page.layer?.removeAnimation(forKey: "sectionEntry")
            page.isHidden = true
        }
        let page = pages[selection]
        page.isHidden = false
        guard motion.enabled, let previous, let layer = page.layer else { return }
        SectionEntry.add(to: layer, forward: selection > previous)
    }
}

// Move only the incoming layer. Relayout of fields in the hidden editors
// would make input and focus lag behind the selection.
enum SectionEntry {
    static func add(to layer: CALayer, forward: Bool) {
        let slide = CABasicAnimation(keyPath: "transform.translation.y")
        slide.fromValue = forward ? -6 : 6
        slide.toValue = 0
        let fade = CABasicAnimation(keyPath: "opacity")
        fade.fromValue = 0.38
        fade.toValue = 1
        let group = CAAnimationGroup()
        group.duration = 0.21
        slide.duration = group.duration
        fade.duration = group.duration
        group.animations = [slide, fade]
        group.timingFunction = CAMediaTimingFunction(name: .easeOut)
        layer.add(group, forKey: "sectionEntry")
    }
}

private struct DashboardPage: View {
    let index: Int
    let panel: Panel

    var body: some View {
        Group {
            switch index {
            case 0: Activity()
            case 1: Library(editor: panel.routes)
            case 2: Library(editor: panel.workflows)
            case 3: Library(editor: panel.integrations)
            case 4: UsageView()
            default: Preferences()
            }
        }.environment(\.locale, panel.locale)
    }
}
