import AppKit
import Combine
import SwiftUI

// Keep the hosting controller at the root so SwiftUI still owns the toolbar.
// AppKit can reset the initial content limits while laying out the title bar.
private final class DashboardHost<Content: View>: NSHostingController<Content> {
    override func viewDidLayout() {
        super.viewDidLayout()
        if let window = view.window, window.contentMinSize != PanelGeometry.minimum {
            window.contentMinSize = PanelGeometry.minimum
        }
    }
}

@MainActor
enum PanelGeometry {
    static let minimum = NSSize(width: 890, height: 540)

    static func dashboardWindow<Content: View>(_ rootView: Content) -> NSWindow {
        let host = DashboardHost(rootView: rootView)
        // Navigation changes the toolbar and detail, but neither owns the window frame.
        host.sizingOptions = []
        let window = NSWindow(contentViewController: host)
        window.styleMask = [.titled, .closable, .resizable, .miniaturizable, .fullSizeContentView]
        window.toolbarStyle = .unified
        window.contentMinSize = minimum
        window.setContentSize(NSSize(width: 1050, height: 680))
        window.center()
        window.isReleasedWhenClosed = false
        return window
    }

    static func indicatorPopover(store: Store, updates: Updates) -> NSPopover {
        let host = NSHostingController(rootView: Indicator(store: store, updates: updates))
        // Only the explicit, screen-bounded contentSize should drive AppKit's placement.
        host.sizingOptions = []
        let popover = NSPopover()
        popover.behavior = .transient
        popover.contentViewController = host
        return popover
    }

    static func sizeIndicator(_ popover: NSPopover, in visibleFrame: NSRect, below anchor: NSRect,
                              rowCount: Int, hasUpdate: Bool) {
        let size = IndicatorLayout.contentSize(in: visibleFrame, below: anchor,
                                               rowCount: rowCount, hasUpdate: hasUpdate)
        if popover.contentSize != size { popover.contentSize = size }
    }

    static func showIndicator(_ popover: NSPopover, below button: NSStatusBarButton, store: Store,
                              updates: Updates, activate: Bool) -> AnyCancellable? {
        func resize() -> Bool {
            guard let window = button.window else { return false }
            let anchor = window.convertToScreen(button.convert(button.bounds, to: nil))
            guard let screen = window.screen ?? NSScreen.screens.first(where: { $0.frame.intersects(anchor) }) else {
                return false
            }
            sizeIndicator(popover, in: screen.visibleFrame, below: anchor,
                          rowCount: store.snapshot.menu.count, hasUpdate: updates.available != nil)
            return true
        }
        guard resize() else { return nil }
        if activate { NSApp.activate() }
        popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
        let content = Publishers.CombineLatest(
            store.$snapshot.map { $0.menu.count }.removeDuplicates(),
            updates.$available.map { $0 != nil }.removeDuplicates()
        ).map { _ in () }
        let screens = NotificationCenter.default.publisher(for: NSApplication.didChangeScreenParametersNotification)
            .map { _ in () }
        // @Published sends before the property changes. Read the new size on the next turn.
        return content.merge(with: screens).receive(on: DispatchQueue.main).sink {
            if popover.isShown { _ = resize() }
        }
    }
}

extension NSStatusBarButton {
    func displayActivity(_ snapshot: Snapshot, name: String, hasUpdate: Bool) {
        let label = "\(name) · \(snapshot.activitySummary)" + (snapshot.failed ? " · Failed" : "")
        image = NSImage(systemSymbolName: snapshot.statusSymbol, accessibilityDescription: label)
        title = snapshot.statusTitle + (hasUpdate ? " ↑" : "")
        toolTip = label
        setAccessibilityLabel(label)
    }
}

@main
@MainActor
final class Application: NSObject, NSApplicationDelegate, NSWindowDelegate, NSPopoverDelegate {
    let store = Store()
    let updates = Updates()
    private var window: NSWindow!
    private var item: NSStatusItem?
    private lazy var popover = PanelGeometry.indicatorPopover(store: store, updates: updates)
    private var indicatorChanges: AnyCancellable?
    private var lock: FileHandle?
    private let background: Bool
    private var lifecycle: WindowLifecycle
    private var state: URL {
        let env = ProcessInfo.processInfo.environment
        let root = env["XDG_STATE_HOME"] ?? ""
        let home = env["HOME"].map { URL(fileURLWithPath: $0) } ?? FileManager.default.homeDirectoryForCurrentUser
        let base = root.hasPrefix("/") && !root.split(separator: "/").contains("..") ?
            URL(fileURLWithPath: root) : home.appendingPathComponent(".local/state")
        return base.appendingPathComponent("agent-routes")
    }

    override init() {
        let trayLaunch = CommandLine.arguments.contains("--tray")
        self.background = trayLaunch
        self.lifecycle = WindowLifecycle(background: trayLaunch)
        super.init()
    }

    static func main() {
        let app = NSApplication.shared
        let delegate = Application()
        if delegate.background { app.setActivationPolicy(.accessory) }
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let fm = FileManager.default
        umask(0o077)
        try? fm.createDirectory(at: state, withIntermediateDirectories: true)
        let fd = open(state.appendingPathComponent("panel.lock").path, O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0o600)
        guard fd >= 0 else {
            if !background {
                let alert = NSAlert()
                alert.messageText = "Cannot open the Agent Routes state directory."
                alert.runModal()
            }
            NSApp.terminate(nil)
            return
        }
        lock = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        guard flock(fd, LOCK_EX | LOCK_NB) == 0 else {
            if !background { try? Data("panel".utf8).write(to: state.appendingPathComponent("show"), options: .withoutOverwriting) }
            NSApp.terminate(nil)
            return
        }
        setMenu()
        store.reveal = { [weak self] page in self?.show(page) }
        updates.canRestart = { [weak self] in self?.store.snapshot.active == 0 }
        window = PanelGeometry.dashboardWindow(
            Dashboard(store: store, updates: updates, languageChanged: { [weak self] in self?.setMenu() })
        )
        window.setFrameAutosaveName("AgentRoutes")
        window.delegate = self
        popover.delegate = self
        if !background, let requested = consumeShowRequest() {
            lifecycle.syncPage(requested)
        }
        apply(lifecycle.launch(hidden: NSApp.isHidden))
        // Opening an existing panel must not wait on an engine request.
        Task {
            while !Task.isCancelled {
                if let page = consumeShowRequest() { show(page) }
                syncCatalogIfLoaded()
                try? await Task.sleep(for: .seconds(1))
            }
        }
        Task {
            await store.load()
            var nextCheck = Date.distantPast
            while !Task.isCancelled {
                await store.refresh()
                if updates.automatic && Date() >= nextCheck {
                    updates.check()
                    nextCheck = Date().addingTimeInterval(6 * 3600)
                }
                try? await Task.sleep(for: .seconds(1))
            }
        }
    }

    private func consumeShowRequest() -> Page? {
        let flag = state.appendingPathComponent("show")
        guard let request = try? String(contentsOf: flag, encoding: .utf8) else { return nil }
        try? FileManager.default.removeItem(at: flag)
        return WindowLifecycle.page(forShowRequest: request)
    }

    private func syncCatalogIfLoaded() {
        guard store.hasCatalog else {
            // History can be read independently while settings are unavailable.
            refreshStatusItemAppearance()
            return
        }
        apply(lifecycle.catalogUpdated(tray: store.catalog.tray))
    }

    private func ensureStatusItem() {
        guard item == nil else { return }
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item?.button?.target = self
        item?.button?.action = #selector(toggle)
        item?.button?.imagePosition = .imageLeading
    }

    private func refreshStatusItemAppearance() {
        item?.button?.displayActivity(store.snapshot, name: store.catalog.name, hasUpdate: updates.available != nil)
    }

    private func apply(_ effects: [WindowLifecycle.Effect]) {
        for effect in effects {
            switch effect {
            case .setPage(let page):
                if store.page != page { store.page = page }
            case .setActivationPolicy(let policy):
                NSApp.setActivationPolicy(policy == .regular ? .regular : .accessory)
            case .scheduleReveal(let token):
                // Give AppKit a turn to finish any activation policy transition.
                DispatchQueue.main.async { [weak self] in
                    guard let self, self.lifecycle.completeReveal(token: token) else { return }
                    if NSApp.isHidden { NSApp.unhide(nil) }
                    if self.window.isMiniaturized { self.window.deminiaturize(nil) }
                    self.window.makeKeyAndOrderFront(nil)
                    NSApp.activate()
                    if !NSApp.isActive { self.window.orderFrontRegardless() }
                    // The dashboard also exists during tray-only startup. Offer setup only on reveal.
                    self.store.showSetupAssistant(automatically: true)
                }
            case .showStatusItem:
                ensureStatusItem()
                refreshStatusItemAppearance()
            case .updateStatusItem:
                refreshStatusItemAppearance()
            case .removeStatusItem:
                if let item {
                    NSStatusBar.system.removeStatusItem(item)
                    self.item = nil
                }
            case .showPopover(let activate):
                indicatorChanges = item?.button.flatMap {
                    PanelGeometry.showIndicator(popover, below: $0, store: store, updates: updates, activate: activate)
                }
                if indicatorChanges == nil { apply(lifecycle.popoverDidClose()) }
            case .closePopover:
                if popover.isShown {
                    popover.performClose(nil)
                } else {
                    apply(lifecycle.popoverDidClose())
                }
            case .terminate:
                NSApp.terminate(nil)
            }
        }
    }

    @objc func toggle() {
        apply(lifecycle.togglePopover())
    }

    func show(_ page: Page) {
        apply(lifecycle.requestShow(page))
    }

    func popoverWillClose(_ notification: Notification) {
        guard let closing = notification.object as? NSPopover, closing === popover else { return }
        apply(lifecycle.popoverWillClose())
    }

    func popoverDidClose(_ notification: Notification) {
        guard let closed = notification.object as? NSPopover, closed === popover else { return }
        indicatorChanges = nil
        apply(lifecycle.popoverDidClose())
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        guard window != nil else { return true }
        lifecycle.syncPage(store.page)
        apply(lifecycle.reopen(requestedPage: consumeShowRequest()))
        return false
    }

    func applicationDidUnhide(_ notification: Notification) {
        guard window != nil, lifecycle.windowOpen, !window.isVisible else { return }
        lifecycle.syncPage(store.page)
        apply(lifecycle.reopen(requestedPage: consumeShowRequest()))
    }

    func windowWillClose(_ notification: Notification) {
        guard let closed = notification.object as? NSWindow, closed === window else { return }
        syncCatalogIfLoaded()
        apply(lifecycle.windowWillClose())
    }

    @objc func settings() { show(.preferences) }
    @objc func check() { settings(); updates.check() }
    @objc func navigate(_ sender: NSMenuItem) {
        guard Page.allCases.indices.contains(sender.tag) else { return }
        show(Page.allCases[sender.tag])
    }

    func setMenu() {
        let main = NSMenu()
        func menu(_ title: String) -> NSMenu {
            let node = main.addItem(withTitle: title, action: nil, keyEquivalent: "")
            let sub = NSMenu(title: title)
            node.submenu = sub
            return sub
        }
        let app = menu("Agent Routes")
        app.addItem(withTitle: ui("About Agent Routes"), action: #selector(NSApp.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(withTitle: ui("Check for Updates…"), action: #selector(check), keyEquivalent: "").target = self
        app.addItem(withTitle: ui("Settings…"), action: #selector(settings), keyEquivalent: ",").target = self
        app.addItem(.separator())
        app.addItem(withTitle: ui("Hide Agent Routes"), action: #selector(NSApp.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: ui("Quit Agent Routes"), action: #selector(NSApp.terminate(_:)), keyEquivalent: "q")
        let edit = menu(InterfaceSettings.shared.language == "ru" ? ui("Edit menu") : "Edit")
        for (title, action, key) in [("Undo", "undo:", "z"), ("Cut", "cut:", "x"), ("Copy", "copy:", "c"),
                                     ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")] {
            edit.addItem(withTitle: ui(title), action: NSSelectorFromString(action), keyEquivalent: key)
        }
        let view = menu(ui("View"))
        for (index, page) in Page.allCases.enumerated() {
            let entry = view.addItem(withTitle: ui(page.rawValue), action: #selector(navigate(_:)), keyEquivalent: String(index+1))
            entry.tag = index
            entry.target = self
        }
        let windows = menu(ui("Window"))
        windows.addItem(withTitle: ui("Minimize"), action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windows.addItem(withTitle: ui("Close"), action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        NSApp.windowsMenu = windows
        NSApp.mainMenu = main
    }
}
