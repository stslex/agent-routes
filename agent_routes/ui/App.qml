pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C

Rectangle {
    id: root
    required property var bridge
    property int page: 0
    readonly property var cfg: bridge.catalog
    property var listings: ({})
    property var refreshing: ({})
    function copyId(key, reserved) {
        for (let i = 2; ; ++i) {
            const suffix = "-" + i
            const id = key.slice(0, 40 - suffix.length) + suffix
            if (!cfg.targets[id] && !reserved.includes(id)) return id
        }
    }
    function refreshOptions(key) {
        if (refreshing[key] || !cfg.targets[key]) return
        refreshing = Object.assign({}, refreshing, {[key]: true})
        bridge.refreshOptions(key)
    }
    Connections {
        target: root.bridge
        function onCatalogChanged() { root.refreshing = ({}) }
        function onModelOptionsReady(key, result) {
            const pending = Object.assign({}, root.refreshing)
            delete pending[key]
            root.refreshing = pending
            if (!result.choices)
                result = Object.assign({}, root.listings[key], {reason: "Could not refresh model choices."})
            root.listings = Object.assign({}, root.listings, {[key]: result})
        }
    }
    readonly property var workers: bridge.workers
    readonly property int running: workers.filter(w=>w.live).length
    readonly property var pages: ["Activity","Routes","Integrations","Projects","Preferences","MCP hosts"].map(k => Skin.t(k))
    readonly property var groups: ["","routes","targets","projects","preferences","hosts"]
    property string feedback: ""
    color: Skin.base
    Binding { target: Skin; property: "palette"; value: root.bridge.colors }
    Binding { target: Skin; property: "language"; value: root.bridge.language }
    Binding { target: Skin; property: "strings"; value: root.bridge.interfaceData }
    // Keep configured colors stable and allocate the remaining swatches to
    // unbound IDs in the open template. Ignore edits to task descriptions.
    readonly property string workflowTargets: {
        const ids = new Set()
        if (workflow.opened) {
            for (const n of workflow.nodes) for (const id of n.alternatives) ids.add(id)
            for (const id of Object.keys(root.cfg.targets)) ids.delete(id)
        }
        return Array.from(ids).sort().join(",")
    }
    Binding { target: Skin; property: "targets"; value: Object.keys(root.cfg.targets).sort() }
    Binding { target: Skin; property: "unbound"; value: root.workflowTargets ? root.workflowTargets.split(",") : [] }
    Binding { target: Skin; property: "overrides"; value: root.bridge.ownerColors }
    function notify(message) {
        feedback = message
        dismiss.restart()
    }
    function showError(title, context, message) {
        dismiss.stop()
        issue.title = Skin.t(title)
        issue.detail = [context, Skin.message(message)].filter(Boolean).join("\n\n")
        issue.open()
    }
    function edit(key) {
        presets.shown = false
        analytics.shown = false
        editor.open(groups[page], key)
    }
    function openPresets(tab) {
        editor.shown = false
        analytics.shown = false
        presets.open(tab || "export")
    }
    function openAnalytics() {
        editor.shown = false
        presets.shown = false
        analytics.open()
    }
    Workflow { id: workflow; app: root }
    function openWorkflow() { workflow.open() }
    property bool returnToWorkflow:false
    function workflowSettings(group,key) {
        workflow.close()
        page=group==="targets" ? 2 : 3
        edit(key)
        returnToWorkflow=editor.shown
    }
    Connections {
        target:editor
        function onShownChanged() {
            if(!editor.shown && root.returnToWorkflow) {
                root.returnToWorkflow=false
                Qt.callLater(()=>{ root.page=1; workflow.open() })
            }
        }
    }
    function openBulk() { bulk.open() }
    onPageChanged: {
        if (bulk.shown && !bulk.busy) bulk.shown = false
        editor.shown = false
        presets.shown = false
        analytics.shown = false
        if (page === 5) bridge.detectHosts()
        appear.restart()
    }
    Shortcut { sequence: "Ctrl+1"; onActivated: root.page = 0 }
    Shortcut { sequence: "Ctrl+2"; onActivated: root.page = 1 }
    Shortcut { sequence: "Ctrl+3"; onActivated: root.page = 2 }
    Shortcut { sequence: "Ctrl+4"; onActivated: root.page = 3 }
    Shortcut { sequence: "Ctrl+5"; onActivated: root.page = 5 }
    Shortcut { sequence: "Ctrl+,"; onActivated: root.page = 4 }
    Rectangle {
        id: rail
        width: Math.min(196, Math.round(root.width*.195))
        height: parent.height
        color: Skin.rail
        enabled: !editor.shown && !presets.shown && !analytics.shown && !bulk.shown
        ActivityGlyph {
            x: 19; y: 26; width: 21; height: width
            ink: Skin.accent
        }
        Type {
            x: 48; y: 23; height: 27; width: parent.width - x - 12
            text: root.cfg.name; font.pixelSize: 15; font.weight: Font.DemiBold
        }
        Rectangle {
            x: 11; width: parent.width-22; height: 37; radius: 9
            y: root.page === 4 ? parent.height - 54 : 86 + Math.min(root.page, 4)*42
            color: Skin.chosen
            Behavior on y { NumberAnimation { duration: 235; easing.type: Easing.OutCubic } }
        }
        Repeater {
            model: root.pages
            delegate: C.AbstractButton {
                id: nav
                required property int index
                required property string modelData
                x: 11; width: rail.width-22; height: 37
                y: index === 4 ? rail.height - 54 : 86 + Math.min(index, 4)*42
                readonly property bool chosen: root.page === index
                objectName: "nav-" + root.groups[index]
                text: modelData
                onClicked: root.page = index
                background: Rectangle {
                    radius: 9
                    color: (nav.hovered || nav.visualFocus) && !nav.chosen ? Skin.hover : "transparent"
                    Behavior on color { ColorAnimation { duration: 120 } }
                }
                Mark {
                    x: 11; anchors.verticalCenter: parent.verticalCenter
                    icon: nav.index; ink: nav.chosen ? Skin.accent : Skin.quiet
                }
                Type {
                    x: 39; height: parent.height
                    text: nav.text
                    color: nav.chosen ? Skin.ink : Skin.quiet
                    font.weight: nav.chosen ? Font.DemiBold : Font.Medium
                }
                Type {
                    visible: nav.index === 0 && root.running > 0
                    anchors.right: parent.right; anchors.rightMargin: 13
                    height: parent.height; text: root.running
                    mono: true; color: Skin.accent
                }
                HoverHandler { cursorShape: Qt.PointingHandCursor }
            }
        }
        // The selected worker's event density, oldest on the left.
        Column {
            id: trace
            x: 21; y: parent.height - implicitHeight - 87; width: parent.width - 42
            visible: root.page === 0 && monitor.events.length > 0
            spacing: 9
            readonly property int bins: 18
            readonly property real first: Math.min(...monitor.events.map(e=>e.time),monitor.events[0]?.time ?? 0)
            readonly property real last: Math.max(...monitor.events.map(e=>e.time),0)
            readonly property var counts: {
                const values = Array(bins).fill(0)
                for (const e of monitor.events) {
                    const pos = (e.time-first) / Math.max(.001,last-first)
                    values[Math.min(bins-1,Math.floor(pos*bins))]++
                }
                return values
            }
            Item {
                width: parent.width; height: 15
                Type { caps: true; text: Skin.t(monitor.detail.total > monitor.events.length ? "Recent events" : "Tool events") }
                Type { anchors.right: parent.right; mono: true; color: Skin.accent; text: monitor.events.length }
            }
            Row {
                spacing: (parent.width-trace.bins*5)/(trace.bins-1)
                Repeater {
                    model: trace.bins
                    delegate: Column {
                        id: bar
                        required property int index
                        readonly property int total: trace.counts[index] || 0
                        spacing: 3
                        Repeater {
                            model: 6
                            Rectangle {
                                required property int index
                                width: 5; height: 5; radius: 2.5
                                color: bar.total > (5-index) * Math.max(1,Math.max(...trace.counts)/6)
                                    ? Skin.accent : Skin.hair
                                Behavior on color { ColorAnimation { duration: 230 } }
                            }
                        }
                    }
                }
            }
            Item {
                width: parent.width; height: 14
                Type { mono: true; font.pixelSize: 10; color: Skin.muted; text: Qt.formatTime(new Date(trace.first*1000),"HH:mm:ss") }
                Type { anchors.right: parent.right; mono: true; font.pixelSize: 10; color: Skin.muted
                    text: Qt.formatTime(new Date(trace.last*1000),"HH:mm:ss") }
            }
        }
        Rectangle { anchors.right: parent.right; width: 1; height: parent.height; color: Skin.hair }
    }
    Item {
        id: body
        anchors.left: rail.right; anchors.right: parent.right
        height: parent.height
        enabled: !editor.shown && !presets.shown && !analytics.shown && !bulk.shown
        Monitor { id: monitor; anchors.fill: parent; app: root; visible: root.page === 0 }
        Library { anchors.fill: parent; app: root; visible: root.page > 0 && root.page < 5 }
        Hosts { anchors.fill: parent; app: root; visible: root.page === 5 }
        ParallelAnimation {
            id: appear
            NumberAnimation { target: body; property: "opacity"; from: .52; to: 1; duration: 185 }
            NumberAnimation { target: body; property: "y"; from: 6; to: 0; duration: 220; easing.type: Easing.OutCubic }
        }
    }
    Editor { id: editor; app: root; anchors.fill: parent; objectName: "editor" }
    BulkGrants { id: bulk; app: root; anchors.fill: parent; objectName: "bulk" }
    Presets { id: presets; app: root; anchors.fill: parent; objectName: "presets" }
    Analytics { id: analytics; app: root; anchors.fill: parent; objectName: "analytics" }
    C.Popup {
        id: issue
        objectName: "action-error"
        property string title
        property string detail
        parent: C.Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(540, root.width - 40)
        modal: true; focus: true; padding: 18
        closePolicy: C.Popup.CloseOnEscape
        background: Rectangle { radius: 10; color: Skin.base; border.color: Skin.hair }
        contentItem: Column {
            spacing: 12
            Type {
                text: issue.title; width: parent.width; color: Skin.error
                font.weight: Font.DemiBold; wrapMode: Text.Wrap; elide: Text.ElideNone
            }
            C.ScrollView {
                id: errorScroll
                width: parent.width; height: Math.min(root.height * .45, errorText.implicitHeight)
                clip: true; contentWidth: availableWidth
                C.TextArea {
                    id: errorText
                    objectName: "action-error-detail"
                    text: issue.detail; readOnly: true; selectByMouse: true
                    textFormat: TextEdit.PlainText; wrapMode: TextEdit.Wrap
                    color: Skin.ink; onTextChanged: cursorPosition = 0
                    background: Rectangle { radius: 6; color: Skin.alpha(Skin.error, .06) }
                }
            }
            Row {
                anchors.right: parent.right; spacing: 8
                Button { text: Skin.t("Copy"); onClicked: root.bridge.copyTemplate(issue.title + "\n" + issue.detail) }
                Button { objectName: "action-error-dismiss"; primary: true; text: Skin.t("Dismiss"); onClicked: issue.close() }
            }
        }
    }
    Rectangle {
        anchors.horizontalCenter: parent.horizontalCenter
        y: parent.height - height - 19 + (1 - opacity)*12
        radius: 8; width: Math.min(parent.width - 80, note.implicitWidth + 32)
        height: note.implicitHeight + 20
        color: Skin.ink
        opacity: dismiss.running ? 1 : 0
        visible: opacity > 0
        Behavior on opacity { NumberAnimation { duration: 180 } }
        Type {
            id: note; anchors.centerIn: parent; text: root.feedback
            color: Skin.base; width: parent.width - 32; wrapMode: Text.Wrap
        }
        Timer { id: dismiss; interval: 2700 }
    }
}
