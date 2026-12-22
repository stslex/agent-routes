pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C

Rectangle {
    id: inspector
    required property var routeEditor
    required property string memberId
    readonly property string sourceId: routeEditor.sourceFor(memberId)
    readonly property var target: routeEditor.routeTarget(memberId)
    readonly property var listing: routeEditor.listings[sourceId]
    readonly property bool loading: routeEditor.app.refreshing[sourceId] === true
    readonly property string pinnedModel: routeEditor.memberModels[memberId] || ""
    readonly property var modelChoices: (listing?.choices || []).filter(choice => !!choice.id)
    readonly property bool usesHost: routeEditor.memberUsesHost(memberId)
    readonly property var efforts: routeEditor.memberEffort[memberId] || ({})
    readonly property string role: routeEditor.reviewRoles[memberId] || ""
    property bool manualModel: false
    readonly property bool showExactId: manualModel || !modelChoices.length
    readonly property string inheritedModel: target?.host_choice ? Skin.t("Host choice")
        : target?.model || Skin.t("Unbound model")

    objectName: "route-inspector-" + memberId
    implicitHeight: body.implicitHeight + 20
    height: implicitHeight
    radius: 8
    color: Skin.paper
    border.color: Skin.hair

    Column {
        id: body
        x: 10; y: 10; width: parent.width - 20; spacing: 9

        Column {
            visible: !inspector.routeEditor.routeHostChoice
            width: parent.width; spacing: 4
            Item {
                width: parent.width; height: modelMode.visible ? modelMode.height : 18
                Type { text: Skin.t("Model"); height: parent.height; font.weight: Font.DemiBold; font.pixelSize: 12 }
                Button {
                    id: modelMode
                    anchors.right: parent.right
                    visible: inspector.modelChoices.length > 0
                    plain: true
                    implicitHeight: 25
                    text: Skin.t(inspector.showExactId ? "Models" : "Enter an ID manually")
                    focusPolicy: Qt.StrongFocus
                    onClicked: {
                        inspector.manualModel = !inspector.manualModel
                        if (inspector.manualModel) exactId.forceActiveFocus()
                        else modelPicker.forceActiveFocus()
                    }
                }
            }
            Type {
                width: parent.width; color: Skin.quiet; font.pixelSize: 11; wrapMode: Text.Wrap
                visible: !!text
                text: inspector.loading ? Skin.t("Refreshing models…") : Skin.t(inspector.listing?.reason || "")
            }
            Select {
                id: modelPicker
                objectName: "route-model-" + inspector.memberId
                width: parent.width
                visible: !inspector.showExactId
                Accessible.name: Skin.t("Model")
                model: {
                    const ids = inspector.modelChoices.map(c => c.id)
                    if (inspector.pinnedModel && !ids.includes(inspector.pinnedModel))
                        ids.unshift(inspector.pinnedModel)
                    return [""].concat(ids)
                }
                currentIndex: model.indexOf(inspector.pinnedModel)
                label: id => id || Skin.t("From integration") + " · " + inspector.inheritedModel
                onActivated: i => inspector.routeEditor.setMemberModel(inspector.memberId, model[i])
            }
            Row {
                visible: inspector.showExactId
                width: parent.width; spacing: 5
                C.TextField {
                    id: exactId
                    objectName: "route-model-" + inspector.memberId + "-input"
                    width: parent.width - useIntegration.width - parent.spacing
                    height: useIntegration.height
                    text: inspector.pinnedModel
                    Accessible.name: Skin.t(inspector.target?.kind === "opencode" || inspector.target?.kind === "zai"
                        ? "Exact provider/model ID" : "Exact model ID")
                    placeholderText: Skin.t("From integration") + " · " + inspector.inheritedModel
                    placeholderTextColor: Skin.muted; color: Skin.ink
                    selectionColor: Skin.accent; selectedTextColor: Skin.contrast
                    font.family: "Inter"; font.pixelSize: 13
                    background: Rectangle {
                        radius: 7; color: Skin.rail
                        border.color: exactId.activeFocus ? Skin.accent : Skin.hair
                    }
                    onTextEdited: {
                        // Keep the field open if discovery completes mid-edit.
                        inspector.manualModel = true
                        inspector.routeEditor.setMemberModel(inspector.memberId, text)
                    }
                }
                Button {
                    id: useIntegration
                    objectName: inspector.showExactId ? "route-model-" + inspector.memberId + "-inherit" : ""
                    text: Skin.t("Use integration")
                    enabled: !!inspector.pinnedModel
                    focusPolicy: Qt.StrongFocus
                    onClicked: {
                        inspector.routeEditor.setMemberModel(inspector.memberId, "")
                        exactId.forceActiveFocus()
                    }
                }
            }
        }

        Type {
            visible: !inspector.usesHost && inspector.target?.kind === "zai"
            width: parent.width; color: Skin.quiet; font.pixelSize: 12
            text: Skin.t("Effort") + " · " + Skin.t("Model default")
        }

        Column {
            objectName: "route-effort-overrides"
            visible: !inspector.usesHost && !!inspector.target && inspector.target.kind !== "zai"
            width: parent.width; spacing: 4
            Item {
                objectName: "route-effort-" + inspector.memberId
                width: parent.width; height: resetEffort.visible ? resetEffort.height : 18
                Type { text: Skin.t("Effort"); height: parent.height; font.weight: Font.DemiBold; font.pixelSize: 12 }
                Button {
                    id: resetEffort
                    objectName: "clear-effort-" + inspector.memberId
                    anchors.right: parent.right
                    visible: Object.keys(inspector.efforts).length > 0
                    focusPolicy: Qt.StrongFocus
                    implicitHeight: 25; plain: true
                    text: Skin.t("Use integration efforts")
                    onClicked: {
                        const firstPhase = phaseControls.itemAt(0)
                        if (firstPhase) firstPhase.focusPicker()
                        inspector.routeEditor.clearMemberEffort(inspector.memberId)
                    }
                }
            }
            Row {
                id: phaseRow
                width: parent.width; spacing: 5
                Repeater {
                    id: phaseControls
                    model: inspector.routeEditor.phaseChoices
                    delegate: Column {
                        id: entry
                        required property var modelData
                        readonly property string phase: modelData[0]
                        readonly property string level: inspector.efforts[phase] || ""
                        readonly property var available: inspector.routeEditor.routeLevels(inspector.memberId)
                        readonly property string fallback: inspector.routeEditor.effectiveLevel(inspector.target, phase,
                            inspector.target?.kind, !!inspector.target?.codex_login)
                        width: (phaseRow.width - 2 * phaseRow.spacing) / 3; spacing: 3
                        function focusPicker() { picker.forceActiveFocus() }

                        Type {
                            width: parent.width
                            text: Skin.label(entry.phase); color: Skin.quiet; font.pixelSize: 11
                        }
                        Select {
                            id: picker
                            objectName: "route-level-" + inspector.memberId + "-" + entry.phase
                            width: parent.width
                            Accessible.name: Skin.label(entry.phase) + " · " + Skin.t("Effort")
                        Accessible.description: entry.level ? Skin.label(entry.level)
                            : Skin.t("From integration") + " · " + Skin.label(entry.fallback)
                            model: [""].concat(entry.available)
                            currentIndex: model.indexOf(entry.level)
                            label: value => value ? (Skin.language === "en" ? value : Skin.label(value))
                                : Skin.t("Use %1").arg(Skin.language === "en" ? entry.fallback : Skin.label(entry.fallback))
                            displayText: entry.available.includes(entry.level || entry.fallback)
                                ? label(entry.level) : Skin.t("Choose effort")
                            onActivated: i => inspector.routeEditor.setMemberEffort(inspector.memberId, entry.phase, model[i])
                        }
                    }
                }
            }
        }

        Column {
            visible: inspector.routeEditor.reviewMode === "specialized"
            width: parent.width; spacing: 4
            Type { text: Skin.t("Review role"); font.weight: Font.DemiBold; font.pixelSize: 12 }
            Grid {
                id: roleGrid
                width: parent.width; columns: 3; columnSpacing: 4; rowSpacing: 4
                Repeater {
                    model: inspector.routeEditor.roleChoices
                    delegate: Button {
                        required property string modelData
                        objectName: "member-role-" + inspector.memberId + "-" + (modelData || "general")
                        width: (roleGrid.width - 2 * roleGrid.columnSpacing) / 3
                        implicitHeight: 28; padding: 4
                        text: Skin.roleLabel(modelData) || Skin.t("General")
                        focusPolicy: Qt.StrongFocus
                        primary: inspector.role === modelData
                        onClicked: inspector.routeEditor.setRole(inspector.memberId, modelData)
                    }
                }
            }
        }
    }
}
