pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C

Column {
    id: section
    required property var routeEditor
    property alias searchText: search.text
    readonly property var addable: {
        const query = searchText.trim().toLowerCase()
        const selected = new Set(routeEditor.members)
        return routeEditor.choices.filter(key => {
            if (selected.has(key)) return false
            const target = routeEditor.cfg.targets[key]
            return !query || key.includes(query) || (target?.name || "").toLowerCase().includes(query) ||
                section.summary(key).toLowerCase().includes(query) ||
                !!routeEditor.listings[key]?.choices?.some(choice =>
                    (choice.id + " " + (choice.name || "")).toLowerCase().includes(query))
        })
    }

    spacing: 6

    function nameFor(key) {
        const name = routeEditor.routeTarget(key)?.name || key
        return name === key ? name : name + " (" + key + ")"
    }

    function summary(key) {
        const role = routeEditor.reviewMode === "specialized" ? Skin.roleLabel(routeEditor.reviewRoles[key]) : ""
        return [routeEditor.memberModelSummary(key), role].filter(Boolean).join(" · ")
    }

    function openInspector(key) {
        routeEditor.inspectedMember = key
    }

    function moveMember(position, delta) {
        const key = routeEditor.members[position]
        routeEditor.move(position, delta)
        Qt.callLater(() => {
            if (!section.visible) return
            selectedRows.itemAt(routeEditor.members.indexOf(key))?.focusMove(delta)
        })
    }

    function removeMember(key, position) {
        routeEditor.toggle(key)
        Qt.callLater(() => {
            if (!section.visible) return
            const row = selectedRows.itemAt(Math.min(position, routeEditor.members.length - 1))
            if (row) row.focusInspect()
            else if (search.visible) search.forceActiveFocus()
        })
    }

    function addMember(key) {
        routeEditor.toggle(key)
        if (search.visible) search.forceActiveFocus()
    }

    Type {
        width: parent.width
        text: Skin.t("Integration order") + " · " + section.routeEditor.members.length + " " + Skin.t("selected")
        font.weight: Font.DemiBold
    }
    Type {
        visible: section.routeEditor.members.length === 0 && section.routeEditor.choices.length > 0
        width: parent.width; color: Skin.quiet; font.pixelSize: 12
        text: Skin.t("No integrations selected.")
    }
    Repeater {
        id: selectedRows
        model: section.visible ? section.routeEditor.members : []
        delegate: Column {
            id: row
            required property string modelData
            required property int index
            readonly property bool editable: !section.routeEditor.routeHostChoice ||
                section.routeEditor.reviewMode === "specialized"
            readonly property bool inspecting: editable && section.routeEditor.inspectedMember === modelData
            onHeightChanged: {
                if (inspecting && height > inspect.height) Qt.callLater(reveal)
            }
            function reveal() {
                if (!inspecting) return
                section.forceLayout()
                section.routeEditor.revealField(row)
            }
            width: section.width
            spacing: 4

            function focusMove(delta) {
                const button = delta < 0 ? up : down
                if (button.enabled) button.forceActiveFocus()
                else focusInspect()
            }

            function focusInspect() {
                if (editable) inspect.forceActiveFocus()
                else remove.forceActiveFocus()
            }

            Row {
                width: parent.width; spacing: 4
                C.AbstractButton {
                    id: inspect
                    objectName: "route-inspect-" + row.modelData
                    text: section.nameFor(row.modelData)
                    width: parent.width - duplicate.width - up.width - down.width - remove.width - 4 * parent.spacing
                    height: 45
                    padding: 8
                    focusPolicy: Qt.StrongFocus
                    Accessible.name: (row.index + 1) + " · " + text
                    Accessible.description: Skin.t("Inspect integration") + " · " + section.summary(row.modelData)
                    enabled: row.editable
                    Accessible.checkable: row.editable
                    Accessible.checked: row.inspecting
                    onClicked: {
                        if (row.inspecting) section.routeEditor.inspectedMember = ""
                        else section.openInspector(row.modelData)
                    }
                    background: Rectangle {
                        radius: 7
                        color: row.inspecting ? Skin.chosen : inspect.hovered ? Skin.hover : Skin.paper
                        border.color: inspect.visualFocus ? Skin.accent : Skin.hair
                    }
                    contentItem: Column {
                        spacing: 1
                        Type {
                            width: parent.width
                            text: (!row.editable ? "" : row.inspecting ? "⌄   " : "›   ") + (row.index + 1) + "   " + inspect.text
                            font.pixelSize: 12; font.weight: Font.DemiBold; showFull: true
                        }
                        Type {
                            width: parent.width
                            text: section.routeEditor.app.refreshing[section.routeEditor.sourceFor(row.modelData)] === true
                                ? Skin.t("Refreshing models…") : section.summary(row.modelData)
                            color: Skin.quiet; font.pixelSize: 11; showFull: true
                        }
                    }
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                }
                Button {
                    id: duplicate
                    objectName: "member-copy-" + row.modelData
                    text: "+"; hint: Skin.t("Add another copy for a different model")
                    padding: 4; width: 31; height: inspect.height
                    focusPolicy: Qt.StrongFocus
                    Accessible.name: hint + " · " + inspect.text
                    onClicked: section.routeEditor.duplicateMember(row.modelData)
                }
                Button {
                    id: up
                    objectName: "member-up-" + row.modelData
                    text: "↑"; hint: Skin.t("Move up"); padding: 4; width: 31; height: inspect.height
                    focusPolicy: Qt.StrongFocus
                    Accessible.name: hint + " · " + inspect.text
                    enabled: row.index > 0
                    onClicked: section.moveMember(row.index, -1)
                }
                Button {
                    id: down
                    objectName: "member-down-" + row.modelData
                    text: "↓"; hint: Skin.t("Move down"); padding: 4; width: 31; height: inspect.height
                    focusPolicy: Qt.StrongFocus
                    Accessible.name: hint + " · " + inspect.text
                    enabled: row.index + 1 < section.routeEditor.members.length
                    onClicked: section.moveMember(row.index, 1)
                }
                Button {
                    id: remove
                    objectName: "member-toggle-" + row.modelData
                    text: "×"; hint: Skin.t("Remove from route"); padding: 4; width: 31; height: inspect.height
                    focusPolicy: Qt.StrongFocus
                    Accessible.name: hint + " · " + inspect.text
                    onClicked: section.removeMember(row.modelData, row.index)
                }
            }
            Loader {
                id: inspectorLoader
                width: parent.width
                active: row.inspecting
                visible: active
                sourceComponent: RouteInspector {
                    routeEditor: section.routeEditor
                    memberId: row.modelData
                }
            }
        }
    }

    Type {
        visible: Object.keys(section.routeEditor.copies).length > 0
        width: parent.width; color: Skin.quiet; font.pixelSize: 12; wrapMode: Text.Wrap
        text: Skin.t("Copies will be saved as separate integrations without copying project grants.")
    }
    Column {
        objectName: "route-member-search"
        visible: section.routeEditor.choices.some(id => !section.routeEditor.members.includes(id))
        width: parent.width; topPadding: 8; spacing: 5
        Type { text: Skin.t("Add integrations"); font.weight: Font.DemiBold }
        C.TextField {
            id: search
            objectName: "route-member-search-input"
            width: parent.width; height: 35; leftPadding: 10; rightPadding: 10
            Accessible.name: Skin.t("Filter integrations")
            placeholderText: Skin.t("Search by name, ID or model")
            placeholderTextColor: Skin.muted; color: Skin.ink
            selectionColor: Skin.accent; selectedTextColor: Skin.contrast
            font.family: "Inter"; font.pixelSize: 13
            background: Rectangle {
                radius: 7; color: Skin.paper; border.color: search.activeFocus ? Skin.accent : Skin.hair
            }
            onAccepted: if (section.addable.length === 1) section.addMember(section.addable[0])
        }
    }
    Type {
        visible: !section.addable.length
        width: parent.width; color: Skin.quiet; font.pixelSize: 12
        text: Skin.t(!section.routeEditor.choices.length ? "No integrations configured."
            : section.searchText.trim() ? "No matching integrations." : "All integrations are in this route.")
    }
    Repeater {
        model: section.visible ? section.addable : []
        delegate: Button {
            id: add
            required property string modelData
            objectName: "member-toggle-" + modelData
            width: section.width
            text: section.nameFor(modelData) + " · " + section.summary(modelData)
            hint: text
            Accessible.name: Skin.t("Add to route") + " · " + text
            focusPolicy: Qt.StrongFocus
            onClicked: section.addMember(modelData)
            contentItem: Type {
                text: "+   " + add.text
                font.pixelSize: 12
            }
        }
    }
}
