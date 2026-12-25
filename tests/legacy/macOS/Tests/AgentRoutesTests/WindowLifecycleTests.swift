import XCTest
@testable import AgentRoutes

final class WindowLifecycleTests: XCTestCase {
    func testOpeningMenuCannotCancelScheduledReveal() {
        var lifecycle = WindowLifecycle(background: true)
        _ = lifecycle.launch()
        _ = lifecycle.requestShow(.routes)
        XCTAssertEqual(lifecycle.togglePopover(), [])
        XCTAssertTrue(lifecycle.completeReveal(token: 1))
        XCTAssertEqual(lifecycle.page, .routes)
        XCTAssertEqual(lifecycle.togglePopover(), [.showPopover(activate: false)])
    }

    func testNormalLaunchDelayedTrayEnabled() {
        var lifecycle = WindowLifecycle(background: false)
        XCTAssertEqual(lifecycle.launch(), [.setPage(.activity), .setActivationPolicy(.regular), .scheduleReveal(1)])
        XCTAssertFalse(lifecycle.hasStatusItem)
        XCTAssertTrue(lifecycle.completeReveal(token: 1))
        XCTAssertFalse(lifecycle.completeReveal(token: 1))

        XCTAssertEqual(lifecycle.catalogUpdated(tray: true), [.showStatusItem])
        XCTAssertTrue(lifecycle.hasStatusItem)
        XCTAssertNil(lifecycle.activeRevealToken)
    }

    func testNormalLaunchDelayedTrayDisabledAndClose() {
        var lifecycle = WindowLifecycle(background: false)
        _ = lifecycle.launch()
        XCTAssertEqual(lifecycle.catalogUpdated(tray: false), [])
        XCTAssertFalse(lifecycle.hasStatusItem)
        XCTAssertFalse(lifecycle.terminated)

        XCTAssertEqual(lifecycle.windowWillClose(), [.terminate])
        XCTAssertTrue(lifecycle.terminated)
    }

    func testEarlyCloseBeforeDelayedTrayLoadTerminatesWhenDisabled() {
        var lifecycle = WindowLifecycle(background: false)
        _ = lifecycle.launch()

        XCTAssertEqual(lifecycle.windowWillClose(), [.setActivationPolicy(.accessory), .showStatusItem])
        XCTAssertFalse(lifecycle.completeReveal(token: 1))
        XCTAssertFalse(lifecycle.terminated)
        XCTAssertTrue(lifecycle.hasStatusItem)

        XCTAssertEqual(lifecycle.catalogUpdated(tray: false), [.removeStatusItem, .terminate])
        XCTAssertTrue(lifecycle.terminated)
        XCTAssertFalse(lifecycle.hasStatusItem)
    }

    func testEarlyCloseBeforeDelayedTrayLoadStaysInTrayWhenEnabled() {
        var lifecycle = WindowLifecycle(background: false)
        _ = lifecycle.launch()

        XCTAssertEqual(lifecycle.windowWillClose(), [.setActivationPolicy(.accessory), .showStatusItem])
        XCTAssertEqual(lifecycle.catalogUpdated(tray: true), [.updateStatusItem])
        XCTAssertFalse(lifecycle.terminated)
        XCTAssertFalse(lifecycle.windowOpen)
        XCTAssertEqual(lifecycle.activationPolicy, .accessory)
        XCTAssertNil(lifecycle.activeRevealToken)
    }

    func testEarlyCloseReopenedBeforeDelayedTrayDisabledStaysOpen() {
        var lifecycle = WindowLifecycle(background: false)
        _ = lifecycle.launch()
        XCTAssertEqual(lifecycle.windowWillClose(), [.setActivationPolicy(.accessory), .showStatusItem])
        XCTAssertEqual(lifecycle.togglePopover(), [.showPopover(activate: true)])
        XCTAssertEqual(lifecycle.requestShow(.preferences), [.closePopover])
        XCTAssertEqual(lifecycle.pendingPage, .preferences)

        XCTAssertEqual(lifecycle.catalogUpdated(tray: false), [])
        XCTAssertFalse(lifecycle.terminated)
        XCTAssertTrue(lifecycle.hasStatusItem)

        XCTAssertEqual(
            lifecycle.popoverDidClose(),
            [.setPage(.preferences), .setActivationPolicy(.regular), .scheduleReveal(2), .removeStatusItem]
        )
        XCTAssertTrue(lifecycle.windowOpen)
        XCTAssertFalse(lifecycle.hasStatusItem)
        XCTAssertNil(lifecycle.pendingPage)
        XCTAssertTrue(lifecycle.completeReveal(token: 2))
    }

    func testHiddenTrayLaunchAvoidsStealingFocusAndReconcilesTray() {
        var lifecycle = WindowLifecycle(background: true)
        XCTAssertEqual(lifecycle.launch(), [.setActivationPolicy(.accessory), .showStatusItem])
        XCTAssertFalse(lifecycle.windowOpen)
        XCTAssertNil(lifecycle.activeRevealToken)

        XCTAssertEqual(lifecycle.catalogUpdated(tray: true), [.updateStatusItem])
        XCTAssertNil(lifecycle.activeRevealToken)

        XCTAssertEqual(lifecycle.togglePopover(), [.showPopover(activate: true)])
        XCTAssertEqual(lifecycle.catalogUpdated(tray: false), [.closePopover, .removeStatusItem, .terminate])
        XCTAssertTrue(lifecycle.terminated)
        XCTAssertEqual(lifecycle.popoverDidClose(), [])
    }

    func testHiddenWindowLaunchDoesNotStealFocusUntilReopen() {
        var lifecycle = WindowLifecycle(background: false)
        XCTAssertEqual(lifecycle.launch(hidden: true), [.setPage(.activity), .setActivationPolicy(.regular)])
        XCTAssertTrue(lifecycle.windowOpen)
        XCTAssertNil(lifecycle.activeRevealToken)

        XCTAssertEqual(lifecycle.catalogUpdated(tray: false), [])
        XCTAssertFalse(lifecycle.terminated)

        XCTAssertEqual(lifecycle.reopen(), [.setPage(.activity), .scheduleReveal(1)])
        XCTAssertTrue(lifecycle.completeReveal(token: 1))
    }

    func testPopoverToggleAvoidsActivatingWhenWindowIsOpen() {
        var lifecycle = WindowLifecycle(background: false)
        _ = lifecycle.launch()
        XCTAssertTrue(lifecycle.completeReveal(token: 1))
        XCTAssertEqual(lifecycle.catalogUpdated(tray: true), [.showStatusItem])

        XCTAssertEqual(lifecycle.togglePopover(), [.showPopover(activate: false)])
        XCTAssertEqual(lifecycle.togglePopover(), [.closePopover])
        XCTAssertEqual(lifecycle.popoverDidClose(), [])

        XCTAssertEqual(lifecycle.windowWillClose(), [.setActivationPolicy(.accessory)])
        XCTAssertEqual(lifecycle.togglePopover(), [.showPopover(activate: true)])
    }

    func testPendingRequestsAcrossPopoverDismissalReopenActivityAndSettings() {
        var lifecycle = WindowLifecycle(background: true)
        _ = lifecycle.launch()
        _ = lifecycle.catalogUpdated(tray: true)

        XCTAssertEqual(lifecycle.togglePopover(), [.showPopover(activate: true)])
        XCTAssertEqual(lifecycle.requestShow(.preferences), [.closePopover])
        XCTAssertEqual(
            lifecycle.popoverDidClose(),
            [.setPage(.preferences), .setActivationPolicy(.regular), .scheduleReveal(1)]
        )
        XCTAssertTrue(lifecycle.completeReveal(token: 1))

        XCTAssertEqual(lifecycle.windowWillClose(), [.setActivationPolicy(.accessory)])
        XCTAssertEqual(lifecycle.togglePopover(), [.showPopover(activate: true)])
        XCTAssertEqual(lifecycle.requestShow(.activity), [.closePopover])
        XCTAssertEqual(lifecycle.requestShow(.preferences), [])
        XCTAssertEqual(lifecycle.reopen(), [])
        XCTAssertEqual(lifecycle.pendingPage, .preferences)
        XCTAssertEqual(
            lifecycle.popoverDidClose(),
            [.setPage(.preferences), .setActivationPolicy(.regular), .scheduleReveal(2)]
        )
        XCTAssertTrue(lifecycle.completeReveal(token: 2))

        XCTAssertEqual(lifecycle.togglePopover(), [.showPopover(activate: false)])
        XCTAssertEqual(lifecycle.popoverWillClose(), [])
        XCTAssertEqual(lifecycle.requestShow(.activity), [])
        XCTAssertEqual(lifecycle.popoverDidClose(), [.setPage(.activity), .scheduleReveal(3)])
        XCTAssertTrue(lifecycle.completeReveal(token: 3))
    }

    func testWindowCloseInvalidatesPendingRevealAndPopoverRequest() {
        var lifecycle = WindowLifecycle(background: false)
        _ = lifecycle.launch()
        XCTAssertTrue(lifecycle.completeReveal(token: 1))
        _ = lifecycle.catalogUpdated(tray: true)

        XCTAssertEqual(lifecycle.requestShow(.preferences), [.setPage(.preferences), .scheduleReveal(2)])
        XCTAssertEqual(lifecycle.windowWillClose(), [.setActivationPolicy(.accessory)])
        XCTAssertFalse(lifecycle.completeReveal(token: 2))

        XCTAssertEqual(
            lifecycle.requestShow(.activity),
            [.setPage(.activity), .setActivationPolicy(.regular), .scheduleReveal(3)]
        )
        XCTAssertTrue(lifecycle.completeReveal(token: 3))
        XCTAssertEqual(lifecycle.togglePopover(), [.showPopover(activate: false)])
        XCTAssertEqual(lifecycle.requestShow(.preferences), [.closePopover])
        XCTAssertEqual(lifecycle.windowWillClose(), [.setActivationPolicy(.accessory)])
        XCTAssertNil(lifecycle.pendingPage)
        XCTAssertEqual(lifecycle.popoverDidClose(), [])
        XCTAssertFalse(lifecycle.windowOpen)
    }

    func testReopenRespectsSyncedSidebarPageAndShowRequests() {
        var lifecycle = WindowLifecycle(background: false)
        _ = lifecycle.launch()
        XCTAssertTrue(lifecycle.completeReveal(token: 1))

        lifecycle.syncPage(.preferences)
        XCTAssertEqual(lifecycle.reopen(), [.setPage(.preferences), .scheduleReveal(2)])
        XCTAssertEqual(lifecycle.reopen(requestedPage: .routes), [.setPage(.routes), .scheduleReveal(3)])
        XCTAssertFalse(lifecycle.completeReveal(token: 2))
        XCTAssertTrue(lifecycle.completeReveal(token: 3))

        XCTAssertEqual(WindowLifecycle.page(forShowRequest: "routes\n"), .routes)
        XCTAssertEqual(WindowLifecycle.page(forShowRequest: "settings"), .preferences)
        XCTAssertEqual(WindowLifecycle.page(forShowRequest: "preferences"), .preferences)
        XCTAssertEqual(WindowLifecycle.page(forShowRequest: "panel"), .activity)
        XCTAssertEqual(WindowLifecycle.page(forShowRequest: ""), .activity)
    }

    func testDisablingTrayWhilePopoverIsOpenDefersItemRemovalUntilDismissal() {
        var lifecycle = WindowLifecycle(background: false)
        _ = lifecycle.launch()
        XCTAssertTrue(lifecycle.completeReveal(token: 1))
        XCTAssertEqual(lifecycle.catalogUpdated(tray: true), [.showStatusItem])

        XCTAssertEqual(lifecycle.togglePopover(), [.showPopover(activate: false)])
        XCTAssertEqual(lifecycle.catalogUpdated(tray: false), [.closePopover])
        XCTAssertTrue(lifecycle.hasStatusItem)
        XCTAssertFalse(lifecycle.terminated)

        XCTAssertEqual(lifecycle.popoverDidClose(), [.removeStatusItem])
        XCTAssertFalse(lifecycle.hasStatusItem)
    }
}
