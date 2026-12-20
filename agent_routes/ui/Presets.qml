pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C

FocusScope {
    id: presets
    required property var app
    readonly property var cfg: app.cfg
    readonly property var routeIds: Object.keys(cfg?.routes || {})
    readonly property var targetIds: Object.keys(cfg?.targets || {})
    property bool shown: false
    property string mode: "export"
    property string exportKey: ""
    property string exportText: ""
    property string exportIssue: ""
    property var importPreview: null
    property var importRoles: []
    property var importBindings: []
    property string importIssue: ""
    readonly property bool canImport: !!importPreview?.ready && importRoles.length > 0
        && importBindings.length === importRoles.length && importBindings.every(id => !!id)
    property real reveal: shown ? 1 : 0
    Behavior on reveal { NumberAnimation { duration: 245; easing.type: Easing.OutCubic } }
    visible: reveal > 0
    enabled: shown
    focus: shown
    Keys.onEscapePressed: shown = false

    onCfgChanged: {
        invalidatePreview()
        if (shown && mode === "export") syncExport()
    }
    onShownChanged: {
        if (!shown) {
            invalidatePreview()
            exportIssue = ""
        }
    }

    function open(tab) {
        mode = tab === "import" ? "import" : "export"
        importInput.text = ""
        invalidatePreview()
        exportIssue = ""
        if (mode === "export") {
            syncExport()
        } else {
            exportKey = ""
            exportText = ""
        }
        form.contentY = 0
        shown = true
        forceActiveFocus()
    }

    function setMode(nextMode) {
        const normalized = nextMode === "import" ? "import" : "export"
        if (mode === normalized) return
        mode = normalized
        if (mode === "export") syncExport()
        form.contentY = 0
    }

    function syncExport() {
        const ids = routeIds
        if (!ids.length) {
            exportKey = ""
            exportText = ""
            exportIssue = ""
            return
        }
        const chosen = ids.includes(exportKey) ? exportKey : ids[0]
        selectExport(chosen)
    }

    function selectExport(key) {
        exportKey = key || ""
        exportIssue = ""
        if (!exportKey) {
            exportText = ""
            return
        }
        const text = app.bridge.exportPreset(exportKey)
        if (typeof text === "string" && text.length > 0) {
            exportText = text
        } else {
            exportText = ""
            exportIssue = "Could not export preset for $" + exportKey + "."
        }
    }

    function copyExport() {
        if (!exportText) return
        exportOutput.selectAll()
        exportOutput.copy()
        exportOutput.deselect()
        app.notify(Skin.t("Preset JSON copied"))
    }

    function invalidatePreview() {
        importPreview = null
        importRoles = []
        importBindings = []
        importIssue = ""
    }

    function pasteImport(replaceAll = false) {
        const text = app.bridge.pastePreset()
        if (!text) return
        importInput.forceActiveFocus()
        if (replaceAll) importInput.selectAll()
        const start = importInput.selectionStart
        importInput.remove(start, importInput.selectionEnd)
        importInput.insert(start, text)
        importInput.cursorPosition = start + text.length
    }

    function clearImport() {
        importInput.text = ""
        invalidatePreview()
    }

    // Qt calls the panel synchronously. A text or catalog edit clears all bindings.
    function previewImport(revealResult = false) {
        importIssue = ""
        const result = app.bridge.previewPreset(importInput.text, importBindings)
        // Qt exposes a QVariantList as a sequence, not a JS Array.
        const roles = Array.from(result.roles)
        if (!importRoles.length) {
            importRoles = roles
            importBindings = roles.map(() => "")
        }
        importPreview = result
        if (revealResult) Qt.callLater(() => {
            if (!importPreview) return
            importColumn.forceLayout()
            fields.forceLayout()
            const section = importRoles.length ? bindingSection : importPreviewBox
            const top = section.mapToItem(fields, 0, 0).y
            form.contentY = Math.max(0, Math.min(top, form.contentHeight - form.height))
        })
    }

    function setBinding(index, target) {
        const next = importBindings.slice()
        next[index] = target
        importBindings = next
        previewImport()
    }

    function applyImport() {
        if (!canImport) return
        importIssue = app.bridge.importPreset(importInput.text, importBindings)
        if (importIssue) {
            importPreview = null
            return
        }
        importInput.text = ""
        shown = false
        app.notify(Skin.t("Route created disabled. Enable it in Routes when ready."))
    }

    Rectangle {
        anchors.fill: parent; opacity: presets.reveal * .56; color: Skin.paper
        MouseArea { width: drawer.x; height: parent.height; onClicked: presets.shown = false }
    }

    Rectangle {
        id: drawer
        width: Math.min(500, Math.max(446, Math.round(parent.width * .56)))
        height: parent.height; color: Skin.rail
        x: parent.width - presets.reveal * width
        Rectangle { width: 1; height: parent.height; color: Skin.hair }

        Type {
            x: 25; y: 23; font.weight: Font.DemiBold; font.pixelSize: 21
            text: Skin.t("Route presets")
        }

        Row {
            id: modeTabs
            x: 25; y: 62; width: parent.width - 50; spacing: 6
            Button {
                objectName: "presets-tab-export"
                width: (modeTabs.width - 6) / 2
                text: Skin.t("Export")
                primary: presets.mode === "export"
                onClicked: presets.setMode("export")
            }
            Button {
                objectName: "presets-tab-import"
                width: (modeTabs.width - 6) / 2
                text: Skin.t("Import")
                primary: presets.mode === "import"
                onClicked: presets.setMode("import")
            }
        }

        Rectangle { x: 25; y: 104; width: parent.width - 50; height: 1; color: Skin.hair }

        Flickable {
            id: form
            objectName: "presets-form"
            x: 25; y: 116; width: parent.width - 35
            height: Math.max(50, warning.y - y - 12); clip: true
            boundsBehavior: Flickable.StopAtBounds
            contentHeight: fields.implicitHeight + 16
            C.ScrollBar.vertical: C.ScrollBar {}

            Column {
                id: fields
                objectName: "presets-fields"
                width: form.width - 15; spacing: 14

                Column {
                    id: exportColumn
                    visible: presets.mode === "export"
                    width: fields.width; spacing: 14

                    Rectangle {
                        width: exportColumn.width
                        height: exportWarning.implicitHeight + 18
                        radius: 8; color: Skin.paper
                        border.color: Skin.hair
                        Type {
                            id: exportWarning
                            objectName: "export-warning"
                            x: 10; y: 9; width: parent.width - 20
                            wrapMode: Text.Wrap; elide: Text.ElideNone
                            textFormat: Text.PlainText
                            font.pixelSize: 12; lineHeight: 1.32; color: Skin.quiet
                            text: Skin.t("Review the complete JSON before copying. Local integrations and project permissions are omitted, but the route ID and public instructions may contain private data.")
                        }
                    }

                    Column {
                        width: exportColumn.width; spacing: 7
                        Type { text: Skin.t("Saved route"); font.pixelSize: 12; color: Skin.quiet }
                        Type {
                            visible: !presets.routeIds.length
                            width: parent.width; color: Skin.quiet; font.pixelSize: 12
                            text: Skin.t("No saved routes available to export.")
                        }
                        Flow {
                            id: exportRouteFlow
                            width: parent.width; spacing: 5
                            visible: presets.routeIds.length > 0
                            Repeater {
                                model: presets.routeIds
                                delegate: Button {
                                    id: exportRouteBtn
                                    required property string modelData
                                    objectName: "export-route-" + exportRouteBtn.modelData
                                    text: "$" + exportRouteBtn.modelData
                                    hint: presets.cfg.routes?.[exportRouteBtn.modelData]?.name || ""
                                    primary: presets.exportKey === exportRouteBtn.modelData
                                    width: exportRouteFlow.width > 0 ? Math.min(implicitWidth, exportRouteFlow.width) : implicitWidth
                                    onClicked: presets.selectExport(exportRouteBtn.modelData)
                                }
                            }
                        }
                    }

                    Column {
                        width: exportColumn.width; spacing: 7
                        visible: presets.routeIds.length > 0
                        Type {
                            text: presets.exportKey
                                ? "Preset JSON · $" + presets.exportKey
                                : "Preset JSON"
                            font.pixelSize: 12; color: Skin.quiet
                        }
                        Rectangle {
                            width: parent.width
                            height: Math.max(180, exportOutput.implicitHeight + 20)
                            radius: 8; color: Skin.paper
                            border.color: presets.exportIssue ? Skin.error : Skin.hair
                            TextEdit {
                                id: exportOutput
                                objectName: "export-json"
                                x: 10; y: 10; width: parent.width - 20
                                readOnly: true; selectByMouse: true
                                textFormat: TextEdit.PlainText
                                wrapMode: TextEdit.Wrap
                                font.family: Skin.mono; font.pixelSize: 11
                                color: Skin.ink
                                selectionColor: Skin.accent; selectedTextColor: Skin.contrast
                                text: presets.exportText
                            }
                        }
                    }
                }

                Column {
                    id: importColumn
                    visible: presets.mode === "import"
                    width: fields.width; spacing: 14

                    Column {
                        width: importColumn.width; spacing: 7
                        Item {
                            width: parent.width; height: 28
                            Type {
                                anchors.verticalCenter: parent.verticalCenter
                                text: Skin.t("Preset JSON"); font.pixelSize: 12; color: Skin.quiet
                            }
                            Row {
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                spacing: 6
                                Button {
                                    objectName: "import-paste"
                                    text: Skin.t("Paste"); implicitHeight: 26; padding: 8
                                    onClicked: presets.pasteImport(true)
                                }
                                Button {
                                    objectName: "import-clear"
                                    text: Skin.t("Clear"); plain: true; implicitHeight: 26; padding: 8
                                    enabled: !!importInput.text
                                    onClicked: presets.clearImport()
                                }
                            }
                        }
                        Type {
                            width: parent.width; wrapMode: Text.Wrap; elide: Text.ElideNone
                            font.pixelSize: 12; lineHeight: 1.3; color: Skin.quiet
                            text: Skin.t("Paste preset JSON below. You can edit the route ID and public instructions here before previewing.")
                        }
                        Rectangle {
                            width: parent.width; height: 156
                            radius: 8; color: Skin.paper
                            border.color: importInput.activeFocus ? Skin.accent : Skin.hair
                            Flickable {
                                id: importScroll
                                anchors.fill: parent; anchors.margins: 8
                                clip: true
                                boundsBehavior: Flickable.StopAtBounds
                                contentWidth: width
                                contentHeight: Math.max(height, importInput.implicitHeight)
                                C.ScrollBar.vertical: C.ScrollBar {}
                                TextEdit {
                                    id: importInput
                                    objectName: "import-json"
                                    Accessible.name: Skin.t("Preset JSON")
                                    Keys.onPressed: event => {
                                        if (event.matches(StandardKey.Paste)) {
                                            event.accepted = true
                                            presets.pasteImport()
                                        }
                                    }
                                    width: importScroll.width - 10
                                    height: Math.max(importScroll.height, implicitHeight)
                                    textFormat: TextEdit.PlainText
                                    wrapMode: TextEdit.Wrap
                                    selectByMouse: true
                                    font.family: Skin.mono; font.pixelSize: 11
                                    color: Skin.ink
                                    selectionColor: Skin.accent; selectedTextColor: Skin.contrast
                                    onTextChanged: presets.invalidatePreview()
                                    onCursorRectangleChanged: {
                                        if (cursorRectangle.y < importScroll.contentY) {
                                            importScroll.contentY = cursorRectangle.y
                                        } else if (cursorRectangle.y + cursorRectangle.height > importScroll.contentY + importScroll.height) {
                                            importScroll.contentY = Math.max(0, cursorRectangle.y + cursorRectangle.height - importScroll.height)
                                        }
                                    }
                                }
                                Type {
                                    visible: !importInput.text && !importInput.activeFocus
                                    width: parent.width - 10
                                    mono: true; font.pixelSize: 11; color: Skin.muted
                                    text: "{\"version\": 1, \"id\": \"...\", ...}"
                                }
                            }
                        }
                        Row {
                            spacing: 8
                            Button {
                                objectName: "import-preview-button"
                                text: Skin.t("Preview")
                                enabled: !!importInput.text.trim()
                                onClicked: presets.previewImport(true)
                            }
                            Type {
                                anchors.verticalCenter: parent.verticalCenter
                                visible: presets.importPreview === null && !!importInput.text.trim()
                                font.pixelSize: 12; color: Skin.quiet
                                text: Skin.t("Preview required before importing.")
                            }
                        }
                    }

                    Column {
                        id: bindingSection
                        objectName: "import-bindings"
                        visible: presets.importRoles.length > 0
                        width: importColumn.width; spacing: 10
                        Type { text: Skin.t("Bind roles to local integrations"); font.pixelSize: 12; color: Skin.quiet }
                        Type {
                            visible: !presets.targetIds.length
                            width: parent.width; wrapMode: Text.Wrap; elide: Text.ElideNone
                            font.pixelSize: 12; color: Skin.error
                            text: Skin.t("No local integrations configured. Add an integration before importing.")
                        }
                        Repeater {
                            model: presets.importRoles
                            delegate: Column {
                                id: roleRow
                                required property int index
                                required property string modelData
                                readonly property string selectedId: presets.importBindings[roleRow.index] || ""
                                objectName: "import-role-" + roleRow.index
                                width: importColumn.width; spacing: 6
                                Type {
                                    width: parent.width; font.pixelSize: 12; font.weight: Font.Medium
                                    text: (roleRow.index + 1) + ". " + (Skin.roleLabel(roleRow.modelData) || "General")
                                }
                                Flow {
                                    id: bindingFlow
                                    width: parent.width; spacing: 5
                                    Button {
                                        objectName: "binding-role-" + roleRow.index + "-unbound"
                                        text: Skin.t("Unbound")
                                        implicitHeight: 28; padding: 8
                                        primary: roleRow.selectedId === ""
                                        onClicked: presets.setBinding(roleRow.index, "")
                                    }
                                    Repeater {
                                        model: presets.targetIds
                                        delegate: Button {
                                            id: targetBtn
                                            required property string modelData
                                            readonly property string targetName: presets.cfg.targets?.[targetBtn.modelData]?.name || ""
                                            objectName: "binding-role-" + roleRow.index + "-" + targetBtn.modelData
                                            text: targetBtn.targetName
                                                ? targetBtn.modelData + " · " + targetBtn.targetName
                                                : targetBtn.modelData
                                            hint: targetBtn.targetName
                                                ? targetBtn.targetName + " (" + targetBtn.modelData + ")"
                                                : targetBtn.modelData
                                            implicitHeight: 28; padding: 8
                                            width: bindingFlow.width > 0 ? Math.min(implicitWidth, bindingFlow.width) : implicitWidth
                                            primary: roleRow.selectedId === targetBtn.modelData
                                            onClicked: presets.setBinding(roleRow.index, targetBtn.modelData)
                                        }
                                    }
                                }
                            }
                        }
                    }

                    Rectangle {
                        id: importPreviewBox
                        objectName: "import-preview-result"
                        visible: presets.importPreview !== null
                        width: importColumn.width
                        height: importPreviewBody.implicitHeight + 20
                        radius: 8; color: Skin.paper
                        border.color: presets.canImport ? Skin.hair : Skin.error
                        Column {
                            id: importPreviewBody
                            x: 10; y: 10; width: parent.width - 20; spacing: 6
                            Type {
                                objectName: "import-preview-status"
                                text: presets.canImport ? "Ready to import" : "Cannot import yet"
                                color: presets.canImport ? Skin.accent : Skin.error
                                font.weight: Font.DemiBold; caps: true
                            }
                            Type {
                                objectName: "import-preview-summary"
                                width: parent.width
                                wrapMode: Text.Wrap; elide: Text.ElideNone
                                textFormat: Text.PlainText
                                mono: true; font.pixelSize: 11; lineHeight: 1.35
                                color: Skin.ink
                                text: presets.importPreview?.summary || ""
                            }
                        }
                    }

                    Type {
                        objectName: "import-enable-note"
                        width: importColumn.width
                        wrapMode: Text.Wrap; elide: Text.ElideNone
                        font.pixelSize: 12; lineHeight: 1.32; color: Skin.quiet
                        text: "Imported routes are always created disabled and do not change project permissions. To enable an imported route, open it in Routes and turn on \"Enable route in connected hosts\"."
                    }
                }
            }
        }

        Type {
            id: warning
            objectName: "presets-issue"
            x: 25; y: parent.height - height - 77; width: parent.width - 50
            wrapMode: Text.Wrap; elide: Text.ElideNone
            textFormat: Text.PlainText
            text: presets.mode === "export" ? presets.exportIssue : presets.importIssue
            color: Skin.error; font.pixelSize: 12
        }

        Row {
            anchors.right: parent.right; anchors.rightMargin: 25; y: parent.height - 55; spacing: 8
            Button {
                objectName: "presets-close"
                text: Skin.t("Close")
                onClicked: presets.shown = false
            }
            Button {
                objectName: "export-copy"
                visible: presets.mode === "export"
                text: Skin.t("Copy JSON")
                primary: true
                enabled: !!presets.exportText
                onClicked: presets.copyExport()
            }
            Button {
                objectName: "import-apply"
                visible: presets.mode === "import"
                text: Skin.t("Create disabled route")
                primary: true
                enabled: presets.canImport
                onClicked: presets.applyImport()
            }
        }
    }
}
