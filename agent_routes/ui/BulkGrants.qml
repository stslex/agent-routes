pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C

FocusScope {
    id: bulk
    required property var app
    readonly property var cfg: app.cfg
    readonly property var hostIds: ["codex", "agy", "opencode", "zcode"]
    property bool shown: false
    property bool busy: false
    property var available: []
    property var roots: []
    property var hosts: []
    property var workers: []
    property string group: ""
    property string saveAs: ""
    property var plan: null
    property string undoToken: ""
    property string message: ""
    property bool error: false
    visible: shown
    focus: shown
    Keys.onEscapePressed: if (!busy) shown = false

    function open() {
        available = Object.keys(cfg.projects).sort()
        roots = []; hosts = []; workers = []
        group = ""; saveAs = ""; plan = null; message = ""
        revoke.checked = false; restricted.checked = false; unverified.checked = false
        options.contentY = 0
        shown = true
        forceActiveFocus()
    }
    function flip(ids, id) { return ids.includes(id) ? ids.filter(k => k !== id) : ids.concat([id]) }
    function choose(ids) { workers = ids; group = "" }
    function request(action, payload) {
        busy = true; message = ""; error = false
        app.bridge.bulkGrants(action, payload)
    }
    function review() {
        request("previewGrants", {selection: {
            roots, hosts, workers, group, save_as: revoke.checked ? "" : saveAs,
            mode: revoke.checked ? "revoke" : "grant",
            include_restricted: restricted.checked, allow_unverified: unverified.checked
        }})
    }
    Connections {
        target: bulk.app.bridge
        function onGrantResult(action, result) {
            bulk.busy = false
            if (result.error) {
                bulk.error = true; bulk.message = result.error; bulk.plan = null
            } else if (action === "scanProjects") {
                const added = result.roots.filter(p => !bulk.available.includes(p))
                bulk.available = bulk.available.concat(added).sort()
                bulk.message = added.length + " new roots found · " + result.skipped + " skipped. Select the roots to include."
            } else if (action === "previewGrants") {
                bulk.plan = result; summary.contentY = 0
            } else if (action === "applyGrants") {
                bulk.undoToken = bulk.plan.token
                bulk.message = "Saved · " + bulk.plan.changed + " projects changed"
                bulk.plan = null
            } else {
                bulk.undoToken = ""; bulk.message = "Restored previous settings."
            }
        }
    }

    component Check: C.CheckBox {
        id: option
        height: 30
        contentItem: Type {
            leftPadding: option.indicator.width + option.spacing
            text: option.text; showFull: true
        }
    }

    Rectangle { anchors.fill: parent; color: Skin.base }
    Item {
        anchors.fill: parent; anchors.margins: 26
        enabled: !bulk.busy
        Type {
            font.pixelSize: 22; font.weight: Font.DemiBold
            text: bulk.plan ? "Review project access" : "Bulk project access"
        }
        Row {
            anchors.right: parent.right; spacing: 8
            Button {
                text: Skin.t("Select everything"); objectName: "bulk-everything"; visible: !bulk.plan
                hint: Skin.t("All current projects, hosts and workers. Review exceptions before applying.")
                onClicked: {
                    bulk.roots = bulk.available.slice(); bulk.hosts = bulk.hostIds.slice()
                    bulk.choose(Object.keys(bulk.cfg.targets))
                }
            }
            Button {
                text: Skin.t("Close"); objectName: "bulk-close"
                onClicked: bulk.shown = false
            }
        }
        Item {
            id: form
            y: 48; width: parent.width; height: parent.height - 128
            visible: !bulk.plan
            readonly property int split: Math.round(width * 0.44)
            Type { text: "Git roots   ·   " + bulk.roots.length + " selected"; caps: true }
            Row {
                y: 24; spacing: 6
                Button {
                    text: Skin.t("Scan folder…"); objectName: "bulk-scan"
                    onClicked: {
                        const path = bulk.app.bridge.chooseProject()
                        if (path) bulk.request("scanProjects", {folder: path})
                    }
                }
                Button {
                    text: Skin.t("All current projects"); objectName: "bulk-projects"
                    onClicked: bulk.roots = bulk.available.slice()
                }
                Button { text: Skin.t("Clear"); onClicked: bulk.roots = [] }
            }
            ListView {
                y: 66; width: form.split - 10; height: parent.height - y; clip: true
                model: bulk.available
                C.ScrollBar.vertical: C.ScrollBar {}
                delegate: Check {
                    required property string modelData
                    width: form.split - 22; text: modelData
                    checked: bulk.roots.includes(modelData)
                    onClicked: bulk.roots = bulk.flip(bulk.roots, modelData)
                }
                Type { visible: !bulk.available.length; text: Skin.t("Scan a folder to find local projects."); color: Skin.quiet }
            }
            Flickable {
                id: options
                x: form.split + 12; width: parent.width - x; height: parent.height
                clip: true; contentHeight: fields.implicitHeight
                C.ScrollBar.vertical: C.ScrollBar {}
                Column {
                    id: fields
                    width: options.width - 16; spacing: 7
                    Type { text: Skin.t("Coordinating hosts"); caps: true }
                    Flow {
                        width: parent.width; spacing: 4
                        Button {
                            text: Skin.t("All hosts"); objectName: "bulk-hosts"
                            onClicked: { bulk.hosts = bulk.hostIds.slice(); bulk.group = "" }
                        }
                        Repeater {
                            model: bulk.hostIds
                            delegate: Check {
                                required property string modelData
                                text: modelData; objectName: "bulk-host-" + modelData
                                checked: bulk.hosts.includes(modelData)
                                onClicked: { bulk.hosts = bulk.flip(bulk.hosts, modelData); bulk.group = "" }
                            }
                        }
                    }
                    Type { text: "Worker destinations   ·   " + bulk.workers.length + " selected"; caps: true }
                    Flow {
                        width: parent.width; spacing: 5
                        Button {
                            text: Skin.t("All current destinations"); objectName: "bulk-destinations"
                            onClicked: bulk.choose(Object.keys(bulk.cfg.targets))
                        }
                        Button { text: Skin.t("Clear"); onClicked: bulk.choose([]) }
                        Repeater {
                            model: Object.keys(bulk.cfg.grant_groups || {})
                            delegate: Button {
                                required property string modelData
                                text: "Use " + modelData
                                onClicked: {
                                    const saved = bulk.cfg.grant_groups[modelData]
                                    bulk.workers = Object.keys(saved.workers); bulk.hosts = saved.hosts
                                    bulk.group = modelData
                                }
                            }
                        }
                    }
                    Repeater {
                        model: Object.keys(bulk.cfg.targets)
                        delegate: Check {
                            required property string modelData
                            width: fields.width; text: modelData + "   ·   " + bulk.cfg.targets[modelData]?.model
                            checked: bulk.workers.includes(modelData)
                            onClicked: bulk.choose(bulk.flip(bulk.workers, modelData))
                        }
                    }
                    Type { text: Skin.t("Select a whole route including reviewers"); caps: true }
                    Flow {
                        width: parent.width; spacing: 5
                        Repeater {
                            model: Object.keys(bulk.cfg.routes)
                            delegate: Button {
                                required property string modelData
                                text: "$" + modelData; objectName: "bulk-route-" + modelData
                                onClicked: bulk.choose(bulk.cfg.routes[modelData].members)
                            }
                        }
                    }
                    Check {
                        id: restricted; width: parent.width; visible: !revoke.checked
                        text: Skin.t("Also grant on existing restricted projects")
                    }
                    Check {
                        id: unverified; width: parent.width; visible: !revoke.checked
                        text: Skin.t("Allow destination pins with unverified account IDs")
                    }
                    Row {
                        visible: !revoke.checked; spacing: 6
                        Type { text: Skin.t("Save selection"); height: 31 }
                        Repeater {
                            model: ["work", "personal"]
                            delegate: Button {
                                required property string modelData
                                text: modelData; primary: bulk.saveAs === modelData
                                onClicked: bulk.saveAs = primary ? "" : modelData
                            }
                        }
                    }
                }
            }
        }
        Flickable {
            id: summary
            y: 48; width: parent.width; height: parent.height - 128
            visible: !!bulk.plan; clip: true; contentHeight: report.implicitHeight
            C.ScrollBar.vertical: C.ScrollBar {}
            Type {
                id: report; objectName: "bulk-report"
                width: parent.width - 18; text: bulk.plan?.summary || ""
                wrapMode: Text.Wrap; elide: Text.ElideNone; lineHeight: 1.25
            }
        }
        Type {
            y: parent.height - 77; width: parent.width; height: 40
            text: bulk.busy ? "Checking local settings…" : bulk.message
            color: bulk.error ? Skin.error : Skin.accent; wrapMode: Text.Wrap; showFull: true
        }
        Check {
            id: revoke; anchors.bottom: parent.bottom; visible: !bulk.plan
            text: Skin.t("Revoke selected access, including restricted projects"); objectName: "bulk-revoke"
        }
        Row {
            anchors.right: parent.right; anchors.bottom: parent.bottom; spacing: 8
            Button {
                visible: !bulk.plan && !!bulk.undoToken; text: Skin.t("Undo last batch"); objectName: "bulk-undo"
                onClicked: bulk.request("undoGrants", {token: bulk.undoToken})
            }
            Button {
                visible: !bulk.plan; text: Skin.t("Review changes"); objectName: "bulk-preview"; primary: true
                enabled: bulk.roots.length && (bulk.hosts.length || bulk.workers.length)
                onClicked: bulk.review()
            }
            Button { visible: !!bulk.plan; text: Skin.t("Back"); onClicked: bulk.plan = null }
            Button {
                visible: !!bulk.plan; enabled: !!bulk.plan?.token
                text: Skin.t("Apply batch"); objectName: "bulk-apply"; primary: true
                onClicked: bulk.request("applyGrants", {token: bulk.plan.token})
            }
        }
    }
}
