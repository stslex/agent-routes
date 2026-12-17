import AppKit
import SwiftUI

@main
@MainActor
final class Application: NSObject, NSApplicationDelegate, NSWindowDelegate {
    let store = Store()
    let updates = Updates()
    private var window: NSWindow!
    private var item: NSStatusItem?
    private let popover = NSPopover()
    private var lock: FileHandle?
    private var background = CommandLine.arguments.contains("--tray")
    private var state: URL {
        let env = ProcessInfo.processInfo.environment
        let root = env["XDG_STATE_HOME"] ?? ""
        let home = env["HOME"].map { URL(fileURLWithPath: $0) } ?? FileManager.default.homeDirectoryForCurrentUser
        let base = root.hasPrefix("/") && !root.split(separator: "/").contains("..") ?
            URL(fileURLWithPath: root) : home.appendingPathComponent(".local/state")
        return base.appendingPathComponent("agent-routes")
    }

    static func main() {
        let app = NSApplication.shared
        let delegate = Application()
        app.delegate = delegate
        withExtendedLifetime(delegate) { app.run() }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        let fm = FileManager.default
        umask(0o077)
        try? fm.createDirectory(at: state, withIntermediateDirectories: true)
        let fd = open(state.appendingPathComponent("panel.lock").path, O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0o600)
        guard fd >= 0 else {
            let alert = NSAlert()
            alert.messageText = "Cannot open the Agent Routes state directory."
            alert.runModal()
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
        window = NSWindow(contentViewController: NSHostingController(rootView: Dashboard(store: store, updates: updates)))
        window.styleMask = [.titled, .closable, .resizable, .miniaturizable, .fullSizeContentView]
        window.toolbarStyle = .unified
        window.setContentSize(NSSize(width: 1050, height: 680))
        window.center()
        window.setFrameAutosaveName("AgentRoutes")
        window.isReleasedWhenClosed = false
        window.delegate = self
        popover.behavior = .transient
        popover.contentViewController = NSHostingController(rootView: Indicator(store: store, updates: updates))
        if !background { show(.activity) } else { NSApp.setActivationPolicy(.accessory) }
        Task {
            await store.load()
            if background && !store.catalog.tray { NSApp.terminate(nil); return }
            var nextCheck = Date.distantPast
            while !Task.isCancelled {
                let flag = state.appendingPathComponent("show")
                if let request = try? String(contentsOf: flag, encoding: .utf8) {
                    try? fm.removeItem(at: flag)
                    show(request == "routes" ? .routes : .activity)
                }
                await store.refresh()
                updateItem()
                if updates.automatic && Date() >= nextCheck {
                    updates.check()
                    nextCheck = Date().addingTimeInterval(6 * 3600)
                }
                try? await Task.sleep(for: .seconds(1))
            }
        }
    }

    func updateItem() {
        if store.catalog.tray {
            if item == nil {
                item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
                item?.button?.target = self
                item?.button?.action = #selector(toggle)
                item?.button?.imagePosition = .imageLeading
            }
            let count = store.snapshot.active
            let symbol = store.snapshot.failed ? "exclamationmark.triangle" : "arrow.triangle.branch"
            item?.button?.image = NSImage(systemSymbolName: symbol, accessibilityDescription: store.catalog.name)
            item?.button?.title = (count > 0 ? " \(count)" : "") + (updates.available == nil ? "" : " ↑")
            item?.button?.toolTip = "\(store.catalog.name) · \(count) active"
        } else if let item {
            NSStatusBar.system.removeStatusItem(item)
            self.item = nil
        }
    }

    @objc func toggle() {
        guard let button = item?.button else { return }
        if popover.isShown { popover.performClose(nil) }
        else { popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY) }
    }

    func show(_ page: Page) {
        popover.performClose(nil)
        background = false
        store.page = page
        NSApp.setActivationPolicy(.regular)
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { show(store.page) }
        return true
    }

    func windowWillClose(_ notification: Notification) {
        if store.catalog.tray { NSApp.setActivationPolicy(.accessory) }
        else { NSApp.terminate(nil) }
    }

    @objc func settings() { show(.preferences) }
    @objc func check() { settings(); updates.check() }
    @objc func navigate(_ sender: NSMenuItem) { show(Page.allCases[sender.tag]) }

    func setMenu() {
        let main = NSMenu()
        func menu(_ title: String) -> NSMenu {
            let node = main.addItem(withTitle: title, action: nil, keyEquivalent: "")
            let sub = NSMenu(title: title)
            node.submenu = sub
            return sub
        }
        let app = menu("Agent Routes")
        app.addItem(withTitle: "About Agent Routes", action: #selector(NSApp.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(withTitle: "Check for Updates…", action: #selector(check), keyEquivalent: "").target = self
        app.addItem(withTitle: "Settings…", action: #selector(settings), keyEquivalent: ",").target = self
        app.addItem(.separator())
        app.addItem(withTitle: "Hide Agent Routes", action: #selector(NSApp.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: "Quit Agent Routes", action: #selector(NSApp.terminate(_:)), keyEquivalent: "q")
        let edit = menu("Edit")
        for (title, action, key) in [("Undo", "undo:", "z"), ("Cut", "cut:", "x"), ("Copy", "copy:", "c"),
                                     ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")] {
            edit.addItem(withTitle: title, action: NSSelectorFromString(action), keyEquivalent: key)
        }
        let view = menu("View")
        for (index, page) in Page.allCases.enumerated() {
            let entry = view.addItem(withTitle: page.rawValue, action: #selector(navigate(_:)), keyEquivalent: String(index+1))
            entry.tag = index
            entry.target = self
        }
        let windows = menu("Window")
        windows.addItem(withTitle: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windows.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        NSApp.windowsMenu = windows
        NSApp.mainMenu = main
    }
}
