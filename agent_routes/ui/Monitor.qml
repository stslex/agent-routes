pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C

Item {
    id: view
    objectName: "monitor"
    required property var app
    readonly property var rows: app.workers
    readonly property bool allowAll: app.cfg.allow_all === true
    property string selection: ""
    property int inspectRevision: 0
    property string findingIssue: ""
    readonly property var row: rows.find(w => w.key === selection) || rows[0] || ({})
    readonly property var detail: inspectRevision >= 0 && row.key && visible
        ? app.bridge.inspect(row.run, row.worker) : ({})
    // Inspection can unlock a report between two updates of the activity list.
    readonly property var progress: detail.count !== undefined ? detail : row
    readonly property var events: detail.steps || []
    readonly property var findings: detail.findings ? Array.from(detail.findings) : []
    readonly property var findingDecisions: [
        { key: "unchecked", label: Skin.t("Unchecked") },
        { key: "confirmed", label: Skin.t("Confirmed") },
        { key: "duplicate", label: Skin.t("Duplicate") },
        { key: "false_positive", label: Skin.t("False positive") }
    ]
    property double now: Date.now()/1000
    property string pendingStop: ""
    property bool showsRetryPreview: false
    property int tab: 0
    readonly property string current: row.key || ""
    readonly property bool queued: row.state === "queued" && !!row.live
    readonly property int queuedCount: rows.filter(w => w.state === "queued" && w.live).length
    readonly property bool canStopWorker: !!row.live
    readonly property bool canStopRun: (progress.count ?? row.count ?? 0) > 1
        && rows.some(w => w.run === row.run && w.live)
    readonly property bool canShowRetryPreview: row.state === "failed" && !row.live
    readonly property bool showReviewMeta: row.phase === "review"
    readonly property string rawDiagnostic: {
        const parts = [row.error, detail.issue]
            .map(v => typeof v === "string" ? v.trim() : "")
            .filter(Boolean)
        return Array.from(new Set(parts)).join("\n")
    }
    readonly property var errorGuidance: row.guidance || (rawDiagnostic ? {
        title: "Run data unavailable", action: "Refresh Activity to reload this run.", destination:"refresh"
    } : null)
    readonly property string errorContext: {
        const workerLabel = [row.name || "", row.worker !== undefined && row.worker !== null ? "#" + row.worker : ""]
            .filter(Boolean).join(" ")
        const phaseLabel = row.phase ? Skin.label(row.phase) : ""
        const routeLabel = row.route && row.route !== row.name ? row.route : ""
        return [workerLabel, row.model || "", phaseLabel, routeLabel].filter(Boolean).join(" · ")
    }
    function errorActionLabel(destination) {
        return ({
            integrations: Skin.t("Open Integrations"),
            projects: Skin.t("Open Projects"),
            settings: Skin.t("Open Settings"),
            refresh: Skin.t("Refresh")
        })[destination] || ""
    }
    function runErrorAction(destination) {
        if (destination === "integrations") view.app.page = 2
        else if (destination === "projects") view.app.page = 3
        else if (destination === "settings") view.app.page = 4
        else if (destination === "refresh") view.inspectRevision += 1
    }
    readonly property string reviewMetaText: {
        const role = Skin.roleLabel(row.review_role) || (Skin.language === "ru" ? Skin.t("General review") : "General")
        const size = formatBytes(row.diff_bytes)
        return role + "  ·  " + Skin.t("Full diff") + (size ? " (" + size + ")" : "")
    }
    function formatBytes(value) {
        if (typeof value !== "number" || !isFinite(value) || value < 0) return ""
        const bytes = Math.floor(value)
        if (bytes < 1024) return bytes + " B"
        if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1).replace(/\.0$/, "") + " KB"
        return (bytes / (1024 * 1024)).toFixed(1).replace(/\.0$/, "") + " MB"
    }
    onVisibleChanged: {
        if (visible) now = Date.now()/1000
        else pendingStop = ""
    }
    onCanStopWorkerChanged: if (!canStopWorker && pendingStop === "stop") pendingStop = ""
    onQueuedChanged: if (pendingStop === "stop") pendingStop = ""
    onCanStopRunChanged: if (!canStopRun && pendingStop === "stopRun") pendingStop = ""
    onCanShowRetryPreviewChanged: if (!canShowRetryPreview) showsRetryPreview = false
    onDetailChanged: {
        if (visible && ((tab === 2 && !detail.draft) || (tab === 1 && detail.report === undefined)))
            tab = 0
    }
    onCurrentChanged: {
        pendingStop = ""
        showsRetryPreview = false
        findingIssue = ""
        tab = 0
        if (scroll) scroll.contentY = 0
        if (enter) enter.restart()
    }
    onTabChanged: findingIssue = ""
    onEventsChanged: {
        if (events.length && events[0].time > now) now = Date.now()/1000
    }
    function decideFinding(findingId, decision) {
        const runId = row.run
        const workerNum = row.worker
        if (!runId || !workerNum || !findingId) return
        findingIssue = ""
        let error = ""
        try {
            error = app.bridge.setFinding(runId, workerNum, findingId, decision) || ""
        } catch (err) {
            error = String(err || "Could not save finding decision.")
        }
        if (row.run === runId && row.worker === workerNum) {
            inspectRevision += 1
        }
        if (error) {
            findingIssue = error
            app.showError("Could not save the finding decision", errorContext, error)
        }
    }
    function requestStop(action) {
        if (!(action === "stop" ? canStopWorker : canStopRun)) return
        if (pendingStop !== action) {
            pendingStop = action
            return
        }
        pendingStop = ""
        run(action)
    }
    function run(action) {
        const stopMessage = queued ? "Cancellation requested for queued worker" : "Stop requested for this worker"
        const context = errorContext
        const error = app.bridge.perform(row.run, row.worker, action)
        if (error) app.showError(({copy:"Could not copy the patch path",stop:"Could not stop the worker",
            stopRun:"Could not stop the run",accept:"Could not save the draft",reject:"Could not dismiss the draft"})[action],
            context, error)
        else {
            if (action === "accept" || action === "reject") tab = 0
            app.notify(({copy:"Patch path copied",stop:stopMessage,
                         stopRun:"Stop requested for all workers in this run",accept:"Saved to Hermes",
                         reject:"Draft dismissed"})[action])
        }
    }
    Timer { interval: 1000; repeat: true; running: view.visible && view.app.running > view.queuedCount
        onTriggered: view.now = Date.now()/1000 }
    Rectangle {
        id: list
        color: Skin.base
        width: Math.min(325, Math.floor(parent.width * .365))
        height: parent.height
        Type {
            id: listTitle
            x: 21; y: 12; width: Math.max(0, analyticsBtn.x - x - 8)
            text: Skin.t("Activity"); font.pixelSize: list.width < 310 ? 18 : 21; font.weight: Font.DemiBold
        }
        Type {
            x: listTitle.x; y: 40; width: listTitle.width
            text: view.app.running ? view.app.running + " " + Skin.t("live") : Skin.t("Idle"); caps: true
            color: view.app.running ? Skin.accent : Skin.quiet
        }
        Button {
            id: analyticsBtn
            anchors.right: parent.right; anchors.rightMargin: 16; y: 21
            objectName: "open-analytics"
            text: Skin.t("Analytics")
            implicitHeight: 28; padding: 8
            onClicked: view.app.openAnalytics()
        }
        Rectangle { y: 69; height: 1; width: parent.width; color: Skin.hair }
        Flickable {
            id: feed
            x: 0; y: 70; width: parent.width; height: parent.height - y
            clip: true; contentHeight: stack.implicitHeight + 20
            boundsBehavior: Flickable.StopAtBounds
            C.ScrollBar.vertical: C.ScrollBar {}
            Column {
                id: stack
                width: feed.width
                Type { visible: !view.rows.length; x: 21; height: 65; color: Skin.quiet; text: Skin.t("No runs yet") }
                Repeater {
                    model: view.rows.length
                    delegate: Column {
                        id: group
                        required property int index
                        readonly property var task: view.rows[index] ?? ({})
                        readonly property bool queued: task.state === "queued" && !!task.live
                        width: stack.width
                        Item {
                            visible: group.index === 0 || group.index === view.app.running
                            width: parent.width; height: 44
                            Type {
                                x: 21; y: 6; height: 36; caps: true
                                objectName: "activity-group-" + group.index
                                text: !group.task.live ? Skin.t("Recent") : !view.queuedCount ? Skin.t("Running")
                                    : (view.app.running - view.queuedCount) + " running · " + view.queuedCount + " queued"
                            }
                            Type {
                                visible: !group.task.live || !view.queuedCount
                                anchors.right: parent.right; anchors.rightMargin: 21; y: 6; height: 36
                                color: Skin.muted; mono: true
                                text: String(group.task.live ? view.app.running : view.rows.length-view.app.running).padStart(2,"0")
                            }
                        }
                        C.AbstractButton {
                            id: item
                            objectName: "activity-worker-" + group.task.key
                            x: 10; width: parent.width - 20; height: 76
                            text: group.task.task ?? ""
                            Accessible.description: group.queued ? "Queued · waiting for a worker slot" : Skin.state(group.task)
                            readonly property bool chosen: group.task.key === view.current
                            onClicked: view.selection = group.task.key
                            background: Rectangle {
                                radius: 11; y: 2; height: item.height - 4
                                color: item.chosen ? Skin.chosen : item.hovered || item.visualFocus ? Skin.hover : "transparent"
                                Behavior on color { ColorAnimation { duration: 155 } }
                            }
                            ActivityGlyph {
                                x: 11; y: 13; width: 17; height: width
                                ink: item.chosen ? Skin.accent : group.task.live && !group.queued ? Skin.ink : Skin.quiet
                                kind: group.queued ? "branch" : Skin.symbol(group.task,view.now)
                                motion: !!group.task.live && !group.queued
                            }
                            Type {
                                x: 37; y: 11; width: parent.width - x - 12; height: 20
                                text: item.text; font.weight: Font.DemiBold
                            }
                            Type {
                                x: 37; y: 32; width: parent.width-x-12; font.pixelSize: 12
                                text: [group.task.project,group.task.route].filter(Boolean).join("   ·   ")
                                color: Skin.quiet
                            }
                            Type {
                                objectName: "activity-state-" + group.task.key
                                x: 37; y: 51; width: stamp.x - x - 4
                                font.pixelSize: 11; color: item.chosen ? Skin.quiet : Skin.muted
                                readonly property string worker: (group.task.name || "") + " " + (group.task.worker ?? "") +
                                    (group.task.review_role ? " · " + Skin.roleLabel(group.task.review_role) : "")
                                text: group.queued ? Skin.t("Queued") + "   ·   " + worker :
                                    group.task.proposal === "pending" && !group.task.locked && group.task.state === "done" ? Skin.t("Skill to review") :
                                    worker + "   ·   " + Skin.state(group.task)
                            }
                            Type {
                                id: stamp
                                anchors.right: parent.right; anchors.rightMargin: 12; y: 50
                                mono: true; font.pixelSize: 10; color: item.chosen ? Skin.quiet : Skin.muted
                                text: group.queued ? "" : group.task.live ? Skin.duration(view.now-group.task.started)
                                    : Qt.formatTime(new Date(group.task.started*1000), "HH:mm")
                            }
                            HoverHandler { cursorShape: Qt.PointingHandCursor }
                        }
                    }
                }
            }
        }
    }

    Rectangle {
        id: inspector
        anchors.left: list.right; anchors.right: parent.right
        height: parent.height; color: Skin.paper
        Rectangle { height: parent.height; width: 1; color: Skin.hair }
        Column {
            anchors.centerIn: parent; spacing: 15; width: parent.width-68
            visible: !view.current
            ActivityGlyph { ink: Skin.accent; width: 36; height: width }
            Type { text: Skin.t("Your first run"); font.pixelSize: 24; font.weight: Font.DemiBold }
            Type {
                width: parent.width; color: Skin.quiet; wrapMode: Text.Wrap
                lineHeight: 1.4
                text: view.allowAll
                    ? Skin.t("Call a route by name from a connected host in any folder, or run without files.")
                    : Skin.t("Choose a repository in Projects, then call a route by name from a connected host.")
            }
            Type {
                width: parent.width; mono: true; color: Skin.accent; wrapMode: Text.Wrap
                text: Object.keys(view.app.cfg.routes).filter(k=>view.app.cfg.routes[k].enabled).map(k=>"$"+k).join("    ")
            }
            Button { visible: !view.allowAll; text: Skin.t("Open projects"); onClicked: view.app.page = 3 }
        }
        Item {
            id: sheet
            x: 26; width: parent.width-52; height: parent.height
            visible: !!view.current
            ParallelAnimation {
                id: enter
                NumberAnimation { target: sheet; property: "opacity"; from: .4; to: 1; duration: 185 }
                NumberAnimation { target: sheet; property: "y"; from: 6; to: 0; duration: 230; easing.type: Easing.OutCubic }
            }
            Mark { y: 26; icon: 3; ink: Skin.quiet }
            Type {
                x: 26; y: 24; height: 22; width: parent.width - x; showFull: true
                text: [view.row.project || "Project", view.row.route, view.row.host].filter(Boolean).join("    /    ")
                color: Skin.quiet; font.pixelSize: 12
            }
            Flow {
                id: controls
                width: parent.width; y: 52; spacing: 6
                function dismissStop() {
                    const button = view.pendingStop === "stopRun" ? stopRun : stopWorker
                    view.pendingStop = ""
                    button.forceActiveFocus()
                }
                Keys.onEscapePressed: event => {
                    event.accepted = !!view.pendingStop
                    if (event.accepted) controls.dismissStop()
                }
                Button {
                    id: stopWorker
                    objectName: "stopWorker"
                    visible: view.canStopWorker
                    width: Math.min(implicitWidth, controls.width)
                    focusPolicy: Qt.StrongFocus
                    text: view.queued ? (danger ? Skin.t("Confirm cancellation") : Skin.t("Cancel queued worker"))
                        : (danger ? Skin.t("Confirm stop worker") : Skin.t("Stop worker"))
                    danger: view.pendingStop === "stop"
                    Accessible.description: view.queued ? "Cancels only the selected queued worker."
                        : "Stops only the selected worker. Other workers in this run are not stopped."
                    onClicked: view.requestStop("stop")
                }
                Button {
                    id: stopRun
                    objectName: "stopRun"
                    visible: view.canStopRun
                    width: Math.min(implicitWidth, controls.width)
                    focusPolicy: Qt.StrongFocus
                    text: danger ? Skin.t("Confirm stop all workers in this run") : Skin.t("Stop all workers in this run")
                    danger: view.pendingStop === "stopRun"
                    Accessible.description: "Stops running workers and cancels queued workers in the selected run."
                    onClicked: view.requestStop("stopRun")
                }
                Button {
                    visible: !!view.pendingStop
                    text: view.queued && view.pendingStop === "stop" ? Skin.t("Keep worker") : Skin.t("Cancel stop"); plain: true
                    focusPolicy: Qt.StrongFocus
                    onClicked: controls.dismissStop()
                }
                Button { visible: !!view.detail.changed?.length; text: Skin.t("Copy patch path")
                    onClicked: view.run("copy") }
            }
            Type {
                id: title
                y: Math.max(68, controls.y + controls.implicitHeight + 9)
                width: parent.width; text: view.row.task || ""; showFull: true
                font.pixelSize: 25; font.weight: Font.DemiBold; font.letterSpacing: -.55
                maximumLineCount: 3; wrapMode: Text.Wrap
            }
            Type {
                id: sub
                y: title.y + title.height + 8; width: parent.width; showFull: true
                text: [view.row.name,view.row.model,(view.row.effort || "").toUpperCase(),
                       view.row.confirmed ? Skin.t("Confirmed") : Skin.t("Requested")].filter(Boolean).join("   ·   ")
                color: Skin.quiet; font.pixelSize: 12
            }
            Item {
                id: strip
                y: sub.y+sub.height+21; width: parent.width
                height: (reviewMeta.visible ? reviewMeta.y + reviewMeta.height : tokensSummary.y + tokensSummary.height) + 16
                Rectangle { width: parent.width; height: 1; color: Skin.hair }
                ActivityGlyph {
                    y: 22; width: 24; height: width; ink: Skin.accent
                    kind: view.queued ? "branch" : Skin.symbol(view.row,view.now)
                    motion: !!view.row.live && !view.queued
                }
                Type {
                    objectName: "workerState"
                    x: 36; y: 15; width: parent.width*.44; font.weight: Font.Medium
                    text: view.queued ? Skin.t("Queued") : Skin.state(view.row) + "   " +
                        Skin.duration(view.row.live ? view.now-view.row.started : view.row.duration || 0)
                }
                Type {
                    id: workerProgress
                    objectName: "workerProgress"
                    x: view.progress.review_incomplete ? 0 : 36
                    y: view.progress.review_incomplete ? 60 : 37
                    width: view.progress.review_incomplete ? parent.width : parent.width*.42
                    font.pixelSize: 11; wrapMode: Text.Wrap; elide: Text.ElideNone
                    color: view.progress.review_incomplete ? Skin.error : Skin.quiet
                    font.weight: view.progress.review_incomplete ? Font.DemiBold : Font.Normal
                    text: Skin.t(view.progress.review_incomplete
                        ? "%1 of %2 reviewers completed successfully" : "%1 of %2 workers done")
                        .arg(view.progress.completed ?? 0).arg(view.progress.count ?? 0)
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }
                Type {
                    id: queueNote
                    objectName: "workerQueueNote"
                    visible: view.queued
                    x: 36; y: workerProgress.y + workerProgress.height + 4; width: parent.width - x
                    font.pixelSize: 11; color: Skin.quiet; wrapMode: Text.Wrap
                    text: Skin.t("Waiting for a worker slot")
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }
                Type {
                    id: incompleteReview
                    objectName: "missingReviewers"
                    visible: !!view.progress.review_incomplete
                    y: workerProgress.y + workerProgress.height + 4; width: parent.width
                    font.pixelSize: 11; color: Skin.error; wrapMode: Text.Wrap
                    maximumLineCount: 2; elide: Text.ElideRight; showFull: true
                    text: Skin.t("Incomplete review") + (view.detail.missingReviewers ? " · " + Skin.t("Missing") + " · " +
                        view.detail.missingReviewers.replace(/\((failed|interrupted|cancelled)\)/g,
                            (_, state) => "(" + Skin.state({state}) + ")") : "")
                    Accessible.role: Accessible.StaticText
                    Accessible.name: text
                }
                Type {
                    id: usage; objectName: "workerContext"; anchors.right: parent.right; y: 15
                    font.pixelSize: 11; color: Skin.quiet
                    text: view.row.size ? Skin.t("Context") + "   " + Number(view.row.used).toLocaleString(Qt.locale("en_US"),"f",0)
                        + " / " + Number(view.row.size).toLocaleString(Qt.locale("en_US"),"f",0) : Skin.t("Context unavailable")
                }
                Row {
                    anchors.right: parent.right; y: 38; spacing: 2
                    visible: !!view.row.size
                    Repeater {
                        model: 31
                        Rectangle {
                            required property int index
                            width: 3; height: 10; radius: 1
                            color: index < Math.round(31*view.row.used/view.row.size) ? Skin.accent : Skin.hair
                            Behavior on color { ColorAnimation { duration: 280 } }
                        }
                    }
                }
                Type {
                    id: tokensLabel
                    y: incompleteReview.visible ? incompleteReview.y + incompleteReview.height + 8
                        : queueNote.visible ? queueNote.y + queueNote.height + 8
                        : Math.max(60, workerProgress.y + workerProgress.height + 6)
                    font.pixelSize: 11; color: Skin.quiet
                    text: Skin.t("Tokens")
                }
                Type {
                    id: tokensSummary
                    objectName: "workerTokensSummary"
                    x: Math.max(tokensLabel.width, reviewLabel.visible ? reviewLabel.width : 0) + 10
                    y: tokensLabel.y; width: parent.width - x
                    font.pixelSize: 11; wrapMode: Text.Wrap
                    text: view.detail.tokenSummary ?? view.row.tokenSummary ?? "—"
                }
                Type {
                    id: reviewLabel
                    visible: view.showReviewMeta
                    y: tokensSummary.y + tokensSummary.height + 6
                    font.pixelSize: 11; color: Skin.quiet
                    text: Skin.t("Review")
                }
                Type {
                    id: reviewMeta
                    objectName: "workerReviewSummary"
                    visible: view.showReviewMeta
                    x: tokensSummary.x
                    y: reviewLabel.y; width: parent.width - x
                    font.pixelSize: 11; wrapMode: Text.Wrap; showFull: true
                    text: view.reviewMetaText
                }
            }
            Row {
                id: tabs
                y: strip.y + strip.height; spacing: 5
                Repeater {
                    model: ["Timeline","Report","Skill draft"]
                    delegate: Button {
                        id: tab
                        required property int index
                        required property string modelData
                        objectName: "tab-" + ["timeline","report","draft"][tab.index]
                        visible: index === 0 || (index === 1 ? view.detail.report !== undefined : !!view.detail.draft)
                        text: Skin.t(modelData); plain: view.tab !== index
                        onClicked: {
                            view.tab = index
                            if (index === 1) view.inspectRevision += 1
                            scroll.contentY = 0
                        }
                    }
                }
            }
            Type {
                anchors.right: parent.right; y: tabs.y; height: 31
                mono: true; color: Skin.muted; text: (view.row.run || "").slice(0,8) + " / " + (view.row.worker ?? "")
            }
            Rectangle { width: parent.width; height: 1; y: tabs.y+43; color: Skin.hair }
            Flickable {
                id: scroll
                objectName: "inspector-scroll"
                width: parent.width + 13; y: tabs.y+46
                height: Math.max(0, parent.height-y-(view.tab === 2 ? 56 : 18))
                clip: true; boundsBehavior: Flickable.StopAtBounds
                activeFocusOnTab: true
                Accessible.role: Accessible.Pane
                Accessible.name: Skin.t("Worker details")
                Keys.onPressed: event => {
                    if (event.key === Qt.Key_PageUp || event.key === Qt.Key_PageDown) {
                        const step = event.key === Qt.Key_PageUp ? -scroll.height : scroll.height
                        scroll.contentY = Math.max(0, Math.min(scroll.contentHeight - scroll.height, scroll.contentY + step))
                        event.accepted = true
                    }
                }
                contentHeight: flow.implicitHeight + 22
                C.ScrollBar.vertical: C.ScrollBar {}
                Column {
                    id: flow
                    objectName: "inspector-flow"
                    width: sheet.width; y: 11; spacing: 8
                    Rectangle {
                        id: errorCard
                        objectName: "worker-error-card"
                        visible: !!view.errorGuidance
                        width: parent.width
                        height: visible ? errorCardBody.implicitHeight + 18 : 0
                        radius: 8
                        color: Skin.alpha(Skin.error, 0.08)
                        border.color: Skin.alpha(Skin.error, 0.28)
                        Column {
                            id: errorCardBody
                            x: 11; y: 9; width: parent.width - 22; spacing: 6
                            Type {
                                objectName: "worker-error-title"
                                width: parent.width
                                wrapMode: Text.Wrap; elide: Text.ElideNone
                                font.pixelSize: 14; font.weight: Font.DemiBold
                                color: Skin.error
                                text: view.errorGuidance ? Skin.t(view.errorGuidance.title) : ""
                                Accessible.role: Accessible.StaticText
                                Accessible.name: text
                            }
                            Type {
                                objectName: "worker-error-context"
                                visible: !!text
                                width: parent.width
                                wrapMode: Text.Wrap; elide: Text.ElideNone
                                font.pixelSize: 11; color: Skin.quiet
                                text: view.errorContext
                                Accessible.role: Accessible.StaticText
                                Accessible.name: text
                            }
                            Type {
                                objectName: "worker-error-action"
                                width: parent.width
                                wrapMode: Text.Wrap; elide: Text.ElideNone
                                font.pixelSize: 13; color: Skin.ink
                                text: view.errorGuidance ? Skin.t(view.errorGuidance.action) : ""
                                Accessible.role: Accessible.StaticText
                                Accessible.name: text
                            }
                            Rectangle {
                                visible: !!view.rawDiagnostic
                                width: parent.width; height: 1
                                color: Skin.alpha(Skin.error, 0.18)
                            }
                            Flow {
                                visible: !!view.rawDiagnostic
                                width: parent.width; spacing: 6
                                Type {
                                    height: 24; caps: true; color: Skin.quiet
                                    text: Skin.t("Raw diagnostic")
                                }
                                Button {
                                    objectName: "worker-error-copy"
                                    text: Skin.t("Copy")
                                    implicitHeight: 24; padding: 6
                                    focusPolicy: Qt.StrongFocus
                                    onClicked: {
                                        view.app.bridge.copyTemplate(view.rawDiagnostic)
                                        view.app.notify(Skin.t("Diagnostic copied"))
                                    }
                                }
                                Button {
                                    objectName: "worker-error-open-action"
                                    visible: !!(view.errorGuidance && view.errorActionLabel(view.errorGuidance.destination))
                                    text: view.errorGuidance ? view.errorActionLabel(view.errorGuidance.destination) : ""
                                    plain: true; implicitHeight: 24; padding: 6
                                    focusPolicy: Qt.StrongFocus
                                    onClicked: if (view.errorGuidance) view.runErrorAction(view.errorGuidance.destination)
                                }
                            }
                            TextEdit {
                                objectName: "worker-error-raw"
                                visible: !!text
                                width: parent.width
                                readOnly: true; selectByMouse: true; selectByKeyboard: true
                                textFormat: TextEdit.PlainText
                                wrapMode: TextEdit.Wrap
                                font.family: Skin.mono; font.pixelSize: 11
                                color: Skin.ink; selectionColor: Skin.accent; selectedTextColor: Skin.contrast
                                text: view.rawDiagnostic
                                Accessible.role: Accessible.StaticText
                                Accessible.name: Skin.t("Raw diagnostic") + ": " + text
                            }
                        }
                    }
                    Type {
                        objectName: "worker-review-locked"
                        width: parent.width
                        visible: !!(view.progress.locked && !view.row.live)
                        wrapMode: Text.Wrap; elide: Text.ElideNone
                        color: Skin.quiet
                        text: Skin.t("Waiting for all reviewers")
                        Accessible.role: Accessible.StaticText
                        Accessible.name: text
                    }
                    Type {
                        objectName: "worker-blocked-requests"
                        width: parent.width
                        visible: (view.row.blocked_requests || 0) > 0
                        wrapMode: Text.Wrap; elide: Text.ElideNone
                        color: Skin.error
                        text: Skin.t("Blocked permission requests") + " · " + (view.row.blocked_requests || 0)
                        Accessible.role: Accessible.StaticText
                        Accessible.name: text
                    }
                    Column {
                        width: parent.width; visible: view.tab === 0; spacing: 8
                        Button {
                            objectName: "retryWorker"
                            visible: view.canShowRetryPreview
                            width: Math.min(implicitWidth, parent.width)
                            focusPolicy: Qt.StrongFocus
                            text: Skin.t(view.showsRetryPreview ? "Hide retry preview" : "Retry preview")
                            Accessible.description: Skin.t(view.showsRetryPreview ? "Hides the eligibility and scope preview."
                                : "Shows the eligibility and scope preview without starting a retry.")
                            onClicked: view.showsRetryPreview = !view.showsRetryPreview
                        }
                        Type {
                            objectName: "retrySummary"
                            visible: !view.queued && (!view.canShowRetryPreview || view.showsRetryPreview)
                            width: parent.width; wrapMode: Text.Wrap; elide: Text.ElideNone
                            text: Skin.t(view.canShowRetryPreview ? "Retry preview" : "Retry unavailable") + "\n"
                                + Skin.message(view.detail.retrySummary || (view.canShowRetryPreview
                                    ? "Retry eligibility could not be verified here." : view.row.live
                                    ? "Retry is unavailable while this worker is active." : "Only failed workers can be retried."))
                            Accessible.role: Accessible.StaticText
                            Accessible.name: text
                        }
                        Type {
                            objectName: "attemptSummary"
                            visible: !!view.detail.attemptSummary
                            width: parent.width; wrapMode: Text.Wrap; elide: Text.ElideNone
                            text: view.detail.attemptSummary ? Skin.t("Attempt details") + "\n" + Skin.message(view.detail.attemptSummary) : ""
                            Accessible.role: Accessible.StaticText
                            Accessible.name: text
                        }
                    }
                    Column {
                        width: parent.width; visible: view.tab === 0
                        Repeater {
                            model: view.tab === 0 ? view.events.length : 0
                            delegate: Item {
                                id: tick
                                required property int index
                                readonly property var event: view.events[index] || ({})
                                width: flow.width; height: 38
                                Rectangle { x: 6; width: 1; color: Skin.hair
                                    y: tick.index ? 0 : 19; height: parent.height-y }
                                Rectangle {
                                    x: 2; y: 15; width: 9; height: 9; radius: 5
                                    border.color: tick.index === 0 ? Skin.accent : Skin.muted
                                    color: tick.index ? Skin.paper : Skin.accent
                                }
                                Type { x: 24; height: parent.height; mono: true; color: Skin.muted
                                    text: Qt.formatTime(new Date(tick.event.time*1000),"HH:mm:ss") }
                                Type { x: 97; height: parent.height; font.pixelSize: 12
                                    width: 65; font.weight: Font.Medium; text: Skin.action(tick.event.tool) }
                                Type {
                                    x: 164; width: Math.max(0,outcome.x-x-5); height: parent.height
                                    mono: true; elide: Text.ElideMiddle
                                    color: Skin.quiet; text: tick.event.file || ""
                                }
                                Type {
                                    id: outcome; anchors.right: parent.right; height: parent.height
                                    font.pixelSize: 11; color: tick.event.state === "failed" ? Skin.error : tick.index ? Skin.muted : Skin.accent
                                    text: ({completed:"Done", failed:"Failed", cancelled:"Cancelled", in_progress:"Started",
                                           running:"Started", pending:Skin.t("Queued")})[tick.event.state] || ""
                                }
                            }
                        }
                        Type {
                            visible: view.detail.total > view.events.length
                            x: 24; height: 32; color: Skin.quiet; font.pixelSize: 12
                            text: Skin.language === "ru" ? "Последние события · " + view.events.length + " из " + view.detail.total
                                : "Showing the latest " + view.events.length + " of " + view.detail.total + " events"
                        }
                        Item {
                            width: parent.width; height: 38
                            Rectangle { x: 6; width: 1; color: Skin.hair; height: 19; visible: view.events.length > 0 }
                            Rectangle { x: 2; y: 15; width: 9; height: 9; radius: 5; color: Skin.paper; border.color: Skin.muted }
                            Type { x: 24; height: parent.height; color: Skin.muted; mono: true; width: parent.width - 24
                                text: (Skin.t(view.row.started_at ? "Worker started" : "Run created") + "   ") +
                                    Qt.locale("en_US").toString(new Date((view.row.started || 0)*1000), "MMM d, yyyy   HH:mm:ss") }
                        }
                    }
                    Type {
                        objectName: "review-summary"
                        visible: view.tab === 1 && !!text
                        width: parent.width; wrapMode: Text.Wrap; elide: Text.ElideNone
                        textFormat: Text.PlainText
                        font.weight: Font.DemiBold
                        text: Skin.message(view.detail.reviewSummary || "")
                    }
                    Type {
                        objectName: "finding-issue"
                        visible: !!view.findingIssue
                        width: parent.width; wrapMode: Text.Wrap; elide: Text.ElideNone
                        textFormat: Text.PlainText
                        font.pixelSize: 12; color: Skin.error
                        text: view.findingIssue
                    }
                    Column {
                        id: findingsSection
                        objectName: "review-findings"
                        visible: view.tab === 1 && view.row.phase === "review" && !view.progress.locked && view.findings.length > 0
                        width: parent.width; spacing: 8
                        Type { caps: true; color: Skin.quiet; text: Skin.t("Review findings") }
                        Repeater {
                            model: view.findings
                            delegate: Rectangle {
                                id: findingRow
                                required property int index
                                required property var modelData
                                readonly property string findingId: typeof findingRow.modelData?.id === "string" ? findingRow.modelData.id : ""
                                readonly property string findingLabel: typeof findingRow.modelData?.label === "string" ? findingRow.modelData.label : ""
                                readonly property string findingDecision: typeof findingRow.modelData?.decision === "string" && findingRow.modelData.decision.length > 0
                                    ? findingRow.modelData.decision : "unchecked"
                                objectName: "finding-" + findingRow.index
                                width: findingsSection.width
                                height: findingBody.implicitHeight + 18
                                radius: 8; color: Skin.rail
                                border.color: Skin.hair
                                Column {
                                    id: findingBody
                                    x: 10; y: 9; width: parent.width - 20; spacing: 8
                                    Type {
                                        objectName: "finding-label-" + findingRow.index
                                        width: parent.width
                                        wrapMode: Text.Wrap; elide: Text.ElideNone
                                        textFormat: Text.PlainText
                                        font.pixelSize: 12; font.weight: Font.Medium
                                        color: Skin.ink
                                        text: findingRow.findingLabel
                                    }
                                    Flow {
                                        width: parent.width; spacing: 6
                                        Repeater {
                                            model: view.findingDecisions
                                            delegate: Button {
                                                id: decisionBtn
                                                required property var modelData
                                                readonly property string choiceKey: decisionBtn.modelData.key
                                                objectName: "finding-" + findingRow.index + "-" + decisionBtn.choiceKey
                                                text: decisionBtn.modelData.label
                                                implicitHeight: 28; padding: 8
                                                primary: findingRow.findingDecision === decisionBtn.choiceKey
                                                enabled: !!findingRow.findingId
                                                onClicked: view.decideFinding(findingRow.findingId, decisionBtn.choiceKey)
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                    TextEdit {
                        objectName: "worker-report"
                        visible: view.tab !== 0
                        width: parent.width; readOnly: true; selectByMouse: true
                        textFormat: TextEdit.PlainText
                        wrapMode: TextEdit.Wrap
                        font.family: Skin.mono; font.pixelSize: 12
                        color: Skin.ink; selectionColor: Skin.accent; selectedTextColor: Skin.contrast
                        text: view.tab === 2 ? view.detail.draft || "" :
                            [(view.detail.changed || []).join("\n"),view.detail.report].filter(Boolean).join("\n\n")
                    }
                }
            }
            Row {
                visible: view.tab === 2 && !!view.detail.draft
                anchors.bottom: parent.bottom; anchors.bottomMargin: 15; anchors.right: parent.right
                spacing: 10
                Button { text: Skin.t("Dismiss"); onClicked: view.run("reject") }
                Button { text: Skin.t("Save to Hermes"); primary: true; onClicked: view.run("accept") }
            }
        }
    }
}
