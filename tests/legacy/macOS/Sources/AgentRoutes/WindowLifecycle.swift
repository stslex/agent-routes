import Foundation

// Decide what to show before touching AppKit. A nil tray preference means
// the first catalog has not loaded yet.
struct WindowLifecycle {
    enum ActivationPolicy: Equatable {
        case regular
        case accessory
    }

    enum PopoverState: Equatable {
        case closed
        case shown
        case closing
    }

    enum Effect: Equatable {
        case setPage(Page)
        case setActivationPolicy(ActivationPolicy)
        case scheduleReveal(UInt64)
        case showStatusItem
        case updateStatusItem
        case removeStatusItem
        case showPopover(activate: Bool)
        case closePopover
        case terminate
    }

    private(set) var page: Page
    private(set) var windowOpen: Bool
    private(set) var popover: PopoverState = .closed
    private(set) var pendingPage: Page?
    private(set) var trayPreference: Bool?
    var activationPolicy: ActivationPolicy { windowOpen ? .regular : .accessory }
    private(set) var hasStatusItem = false
    private(set) var terminated = false
    private var nextRevealToken: UInt64 = 0
    private(set) var activeRevealToken: UInt64?

    init(background: Bool, initialPage: Page = .activity) {
        self.page = initialPage
        self.windowOpen = !background
    }

    static func page(forShowRequest raw: String) -> Page {
        switch raw.trimmingCharacters(in: .whitespacesAndNewlines) {
        case "routes": return .routes
        case "preferences", "settings": return .preferences
        default: return .activity
        }
    }

    mutating func launch(hidden: Bool = false) -> [Effect] {
        guard !terminated else { return [] }
        if !windowOpen {
            hasStatusItem = true
            return [.setActivationPolicy(.accessory), .showStatusItem]
        }
        if hidden {
            return [.setPage(page), .setActivationPolicy(.regular)]
        }
        let token = issueRevealToken()
        return [.setPage(page), .setActivationPolicy(.regular), .scheduleReveal(token)]
    }

    mutating func syncPage(_ page: Page) {
        guard !terminated else { return }
        self.page = page
    }

    mutating func catalogUpdated(tray: Bool) -> [Effect] {
        guard !terminated else { return [] }
        trayPreference = tray
        return reconcileTray(refreshIfPresent: true)
    }

    mutating func togglePopover() -> [Effect] {
        guard !terminated, hasStatusItem, activeRevealToken == nil else { return [] }
        switch popover {
        case .shown:
            popover = .closing
            return [.closePopover]
        case .closing:
            return []
        case .closed:
            popover = .shown
            // Only activate when running without a visible/hidden regular window
            // so peeking at the menu bar does not unhide or raise the main window.
            return [.showPopover(activate: !windowOpen)]
        }
    }

    mutating func requestShow(_ target: Page) -> [Effect] {
        guard !terminated else { return [] }
        if popover != .closed {
            pendingPage = target
            activeRevealToken = nil
            if popover == .shown {
                popover = .closing
                return [.closePopover]
            }
            return []
        }
        return reveal(target)
    }

    mutating func popoverWillClose() -> [Effect] {
        guard !terminated else { return [] }
        if popover == .shown {
            popover = .closing
        }
        return []
    }

    mutating func popoverDidClose() -> [Effect] {
        guard !terminated else { return [] }
        popover = .closed
        if let target = pendingPage {
            return reveal(target)
        }
        return reconcileTray()
    }

    mutating func reopen(requestedPage: Page? = nil) -> [Effect] {
        guard !terminated else { return [] }
        return requestShow(requestedPage ?? pendingPage ?? page)
    }

    mutating func windowWillClose() -> [Effect] {
        guard !terminated else { return [] }
        pendingPage = nil
        activeRevealToken = nil
        windowOpen = false
        if trayPreference == false { return reconcileTray() }
        return [.setActivationPolicy(.accessory)] + reconcileTray()
    }

    mutating func completeReveal(token: UInt64) -> Bool {
        guard !terminated, windowOpen, popover == .closed, activeRevealToken == token else { return false }
        activeRevealToken = nil
        return true
    }

    private mutating func issueRevealToken() -> UInt64 {
        nextRevealToken &+= 1
        activeRevealToken = nextRevealToken
        return nextRevealToken
    }

    private mutating func reveal(_ target: Page) -> [Effect] {
        pendingPage = nil
        page = target
        var effects: [Effect] = [.setPage(target)]
        if !windowOpen { effects.append(.setActivationPolicy(.regular)) }
        windowOpen = true
        effects.append(.scheduleReveal(issueRevealToken()))
        return effects + reconcileTray()
    }

    private mutating func reconcileTray(refreshIfPresent: Bool = false) -> [Effect] {
        guard !terminated else { return [] }
        // A window can close before the first catalog arrives. Reconcile
        // the saved preference once it is known, including on reconnect.
        if !windowOpen && pendingPage == nil && trayPreference == false {
            terminated = true
            activeRevealToken = nil
            var effects: [Effect] = []
            if popover != .closed {
                popover = .closed
                effects.append(.closePopover)
            }
            if hasStatusItem {
                hasStatusItem = false
                effects.append(.removeStatusItem)
            }
            effects.append(.terminate)
            return effects
        }
        let wantItem = trayPreference ?? (hasStatusItem || !windowOpen)
        if wantItem {
            if !hasStatusItem {
                hasStatusItem = true
                return [.showStatusItem]
            }
            return refreshIfPresent ? [.updateStatusItem] : []
        } else if hasStatusItem {
            if popover == .shown {
                popover = .closing
                return [.closePopover]
            }
            if popover == .closing {
                return []
            }
            hasStatusItem = false
            return [.removeStatusItem]
        }
        return []
    }
}
