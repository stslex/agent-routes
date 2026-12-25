pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C
import QtQuick.Layouts

ColumnLayout {
    id: panel
    objectName: "workflow-node-panel"
    required property var view
    property int section: 0
    readonly property var node: view.node
    readonly property var others: view.nodes.filter(n => n.id !== node?.id).map(n => n.id)
    readonly property var childrenIds: view.nodes.filter(n => n.requires.includes(node?.id)).map(n => n.id)
    function set(key, value) { view.change(key, value) }
    function list(value) { return value.split(",").map(x => x.trim()).filter(Boolean) }
    spacing: 9

    component Heading: Type {
        Layout.fillWidth: true
        Layout.topMargin: 5
        font.weight: Font.DemiBold
    }
    component Prose: C.TextArea {
        id: prose
        required property string field
        objectName: "workflow-" + field
        Layout.fillWidth: true; implicitWidth: 100
        Layout.minimumHeight: 52
        wrapMode: TextEdit.Wrap; textFormat: TextEdit.PlainText
        color: Skin.ink; placeholderTextColor: Skin.muted
        selectionColor: Skin.accent; selectedTextColor: Skin.contrast
        padding: 8; font.pixelSize: 13
        text: panel.node?.[field] || ""
        onTextChanged: if (activeFocus && panel.node && text !== panel.node[field]) panel.set(field, text)
        background: Rectangle { radius: 7; color: Skin.paper; border.color: prose.activeFocus ? Skin.accent : Skin.hair }
    }

    RowLayout {
        Type { text: Skin.t("Node settings"); font.pixelSize: 15; font.weight: Font.DemiBold; Layout.fillWidth: true }
        Button {
            text: Skin.t("Remove"); danger: true; enabled: !!panel.node
            onClicked: panel.set("id", null)
        }
    }
    Select {
        objectName: "workflow-node-select"
        Layout.fillWidth: true; model: panel.view.nodes.map(n => n.id)
        currentIndex: panel.view.selected; emptyText: Skin.t("Select a node")
        onActivated: i => panel.view.select(i)
    }
    RowLayout {
        visible: !!panel.node
        Repeater {
            model: ["Task", "Agents", "Links"]
            delegate: Button {
                required property string modelData
                required property int index
                objectName: "workflow-section-" + index
                Layout.fillWidth: true; Layout.preferredWidth: index === 1 ? 120 : 85
                padding: 5
                text: Skin.t(modelData)
                primary: panel.section === index
                Accessible.checkable: true; Accessible.checked: primary
                onClicked: panel.section = index
            }
        }
    }
    WorkNote { visible: !panel.node; text: Skin.t("Select a card to edit its task, agents and links.") }
    C.ScrollView {
        id: scroll
        Layout.fillWidth: true; Layout.fillHeight: true
        clip: true
        contentWidth: availableWidth
        visible: !!panel.node
        Connections {
            target: panel.view
            function onSelectedChanged() { scroll.contentItem.contentY = 0 }
        }
        Connections {
            target: panel
            function onSectionChanged() { scroll.contentItem.contentY = 0 }
        }
        ColumnLayout {
            width: scroll.availableWidth - 12
            spacing: 8
            ColumnLayout {
                visible: panel.section === 0
                Layout.fillWidth: true; spacing: 7
                GridLayout {
                    columns: 2; columnSpacing: 10
                    Layout.fillWidth: true
                    Heading { text: Skin.t("Node ID") }
                    Heading { text: Skin.t("Phase") }
                    WorkInput {
                        objectName: "workflow-node-id"
                        text: panel.node?.id || ""
                        placeholderText: Skin.t("Unique ID")
                        onEditingFinished: if (panel.node && text !== panel.node.id) {
                            panel.set("id", text)
                            text = Qt.binding(() => panel.node?.id || "")
                        }
                    }
                    Select {
                        objectName: "workflow-phase"
                        model: panel.view.phases
                        label: k => Skin.label(k)
                        Layout.fillWidth: true
                        currentIndex: model.indexOf(panel.node?.phase)
                        onActivated: i => panel.set("phase", model[i])
                    }
                }
                WorkChecks {
                    objectName: "workflow-optional"
                    options: ["Required", "Optional"]; values: [panel.node?.optional ? "Optional" : "Required"]
                    label: k => Skin.t(k)
                    onPicked: k => panel.set("optional", k === "Optional")
                }
                Heading { text: Skin.t("Expected result") }
                Prose { field: "outcome"; placeholderText: Skin.t("What should this node deliver?") }
                Heading { text: Skin.t("Acceptance criteria") }
                Prose { field: "acceptance"; placeholderText: Skin.t("What evidence is required?") }
                Heading { text: Skin.t("File access") }
                WorkNote { text: Skin.t("Relative paths separated by commas. Read hints do not limit visibility.") }
                WorkNote { text: Skin.t("Read hints") }
                WorkInput {
                    placeholderText: "shared/src, docs"; text: panel.node?.reads.join(", ") || ""
                    onEditingFinished: if (panel.node) panel.set("reads", panel.list(text))
                }
                WorkNote { visible: pathMode.visible || writes.visible; text: Skin.t("Patch paths") }
                WorkChecks {
                    id: pathMode
                    objectName: "workflow-path-mode"
                    visible: panel.node?.phase === "implement"
                    options: ["Fixed paths", "Host chooses paths"]
                    values: [panel.node?.host_paths ? "Host chooses paths" : "Fixed paths"]
                    label: k => Skin.t(k)
                    onPicked: k => panel.set("host_paths", k === "Host chooses paths")
                }
                WorkNote {
                    visible: pathMode.visible && !!panel.node?.host_paths
                    text: Skin.t("The host selects files or folders for each task before preview. Parallel edits must use different paths.")
                }
                WorkInput {
                    id: writes; visible: (pathMode.visible && !panel.node?.host_paths) || !!panel.node?.writes.length
                    placeholderText: "shared/src/commonMain"; text: panel.node?.writes.join(", ") || ""
                    onEditingFinished: if (panel.node) panel.set("writes", panel.list(text))
                }
                WorkNote {
                    visible: writes.visible && panel.node?.phase !== "implement"
                    text: Skin.t("Clear patch paths or choose Implementation.")
                }
                Button {
                    visible: panel.node?.phase === "review" && !panel.node?.reviews
                    text: Skin.t("Select the reviewed step in Links")
                    onClicked: panel.section = 2
                }
            }

            ColumnLayout {
                visible: panel.section === 1; Layout.fillWidth: true; spacing: 8
                Heading { text: Skin.t("Who can run this step?") }
                Repeater {
                    model: ["self", "native", "route"]
                    delegate: RowLayout {
                        id: role
                        required property string modelData
                        required property int index
                        Layout.fillWidth: true
                        OwnerColorPicker {
                            owner: role.modelData; name: Skin.label(owner); bridge: panel.view.app.bridge
                        }
                        Button {
                            objectName: "workflow-owners-" + role.modelData
                            primary: !!panel.node?.owners.includes(role.modelData)
                            text: (primary ? "✓ " : "") + Skin.label(role.modelData)
                            Layout.preferredWidth: 108
                            Accessible.checkable: true; Accessible.checked: primary
                            onClicked: panel.set("owners", panel.view.toggle(panel.node.owners, role.modelData))
                        }
                        WorkNote {
                            text: Skin.t(["The host handles the task directly.",
                                          "The host delegates read-only work to a subagent.",
                                          "Use an integration from an approved route."][role.index])
                        }
                    }
                }
                WorkNote { visible: !panel.node?.owners.length; text: Skin.t("Choose at least one executor.") }
                WorkNote {
                    visible: panel.node?.phase === "implement" && panel.node?.owners.includes("native")
                    text: Skin.t("Subagents cannot write files.")
                }
                Rectangle { height: 1; Layout.fillWidth: true; color: Skin.hair }
                Heading { text: Skin.t("Route candidates") + "   " + (panel.node?.alternatives.length ?? 0) }
                WorkNote {
                    text: panel.node?.phase === "review" ? Skin.t("Choose reviewers for manual review. Mandatory review requires the full route.") :
                          Skin.t("Choose a model to add an alternative. One agent runs this step.")
                }
                WorkNote {
                    visible: !!panel.node?.owners.includes("route") && !panel.node?.alternatives.length
                    text: Skin.t("Select at least one integration.")
                }
                Repeater {
                    model: panel.section === 1 ? Array.from(new Set(panel.view.targets.concat(panel.node?.alternatives || []))) : []
                    delegate: WorkflowModels {
                        required property string modelData
                        view: panel.view; key: modelData
                        included: !!panel.node?.alternatives.includes(key)
                        pinned: panel.node?.models?.[key] || ""
                        onToggle: {
                            if (included) panel.set("alternatives", panel.view.toggle(panel.node.alternatives, key))
                            else panel.view.pinModel(key, "")
                        }
                        onPicked: id => panel.view.pinModel(key, id)
                    }
                }
                Button { text: Skin.t("+ Integration"); onClicked: panel.view.editSettings("targets", "") }
                Heading { visible: !!panel.node?.owners.includes("route"); text: Skin.t("Effort") }
                WorkChecks {
                    visible: !!panel.node?.owners.includes("route")
                    options: ["inherit", "fixed", "choose"]; values: [panel.node?.effort]
                    label: k => Skin.label(k)
                    onPicked: k => { if (k !== panel.node.effort) panel.set("effort", k) }
                }
                WorkChecks {
                    visible: !!panel.node?.owners.includes("route") && panel.node?.effort !== "inherit"
                    options: panel.view.levels; values: panel.node?.levels || []
                    label: k => Skin.label(k)
                    onPicked: k => panel.set("levels", panel.node.effort === "fixed" ? [k] : panel.view.toggle(values, k))
                }
            }

            ColumnLayout {
                visible: panel.section === 2; Layout.fillWidth: true; spacing: 8
                Heading { visible: review.visible; text: Skin.t("Review of") }
                Select {
                    id: review; visible: panel.node?.phase === "review"
                    Layout.fillWidth: true; model: panel.others
                    currentIndex: model.indexOf(panel.node?.reviews)
                    onActivated: i => panel.set("reviews", model[i])
                }
                Heading { text: Skin.t("Prerequisites") }
                WorkNote { text: Skin.t("This step waits for accepted results from the selected nodes.") }
                WorkNote { visible: !panel.others.length; text: Skin.t("Add another node to connect it.") }
                WorkChecks {
                    objectName: "workflow-dependencies"
                    options: panel.others; values: panel.node?.requires || []
                    onPicked: k => panel.set("requires", panel.view.toggle(values, k))
                }
                Repeater {
                    model: panel.node?.requires || []
                    delegate: RowLayout {
                        id: link
                        required property string modelData
                        Layout.fillWidth: true
                        Type {
                            text: link.modelData; Layout.fillWidth: true
                            showFull: true
                        }
                        Button {
                            text: Skin.t("Reconnect")
                            onClicked: {
                                panel.view.source = link.modelData
                                panel.view.replacing = panel.node.id
                            }
                        }
                        Button {
                            text: Skin.t("Delete link")
                            onClicked: panel.view.unlink(link.modelData, panel.node.id)
                        }
                    }
                }
                Heading { text: Skin.t("Next steps") }
                WorkNote { visible: !panel.childrenIds.length; text: Skin.t("No outgoing links") }
                WorkChecks {
                    options: panel.childrenIds; values: []
                    onPicked: k => panel.view.select(panel.view.nodes.findIndex(n => n.id === k))
                }
            }
        }
    }
    Item { visible: !panel.node; Layout.fillHeight: true }
}
