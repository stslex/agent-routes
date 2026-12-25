pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C
import QtQuick.Layouts

C.Popup {
    id: guide
    objectName: "setup-assistant"
    required property var app
    property var options: ({})
    property var scenario: null
    property string issue: ""
    property bool copied: false
    readonly property var states: ({
        installed: "MCP installed", available: "MCP not installed", missing: "Not detected",
        disabled: "Disabled", conflict: "Check config", managed: "Managed"
    })
    parent: C.Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(738, app.width - 36)
    height: Math.min(500, app.height - 32)
    modal: true
    focus: true
    closePolicy: C.Popup.CloseOnEscape
    padding: 24
    background: Rectangle { radius: 16; color: Skin.base; border.color: Skin.hair }
    C.Overlay.modal: Rectangle { color: "#740b1017" }

    function reload() {
        options = app.bridge.setupOptions()
        issue = options.error || ""
        if (!options.summaryAvailable) summary.checked = false
        host.currentIndex = 0
        project.currentIndex = 0
    }
    function generate(item) {
        const selected = summary.checked ? project.model[project.currentIndex] || "" : ""
        const response = app.bridge.setupPrompt(item.id, host.model[host.currentIndex]?.id || "",
                                                selected, summary.checked)
        issue = response.error || ""
        if (issue) return
        scenario = item
        prompt.text = response.text
        prompt.cursorPosition = 0
        prompt.forceActiveFocus()
    }
    function resetPrompt() {
        scenario = null
        prompt.clear()
        copied = false
        issue = ""
    }
    onAboutToShow: {
        summary.checked = true
        reload()
    }
    onOpened: app.bridge.setupShown()
    onClosed: {
        resetPrompt()
        options = ({})
    }

    contentItem: ColumnLayout {
        spacing: 13
        RowLayout {
            Layout.fillWidth: true
            Type {
                Layout.fillWidth: true
                text: guide.scenario ? Skin.t(guide.scenario.title) : Skin.t("Setup assistant")
                font.pixelSize: 23; font.weight: Font.DemiBold; font.letterSpacing: -.4
            }
            WorkChecks {
                visible: !guide.scenario
                objectName: "setup-language"
                Layout.preferredWidth: 160; Layout.fillWidth: false
                options: ["en", "ru"]
                values: [Skin.language]
                label: k => k === "ru" ? "Русский" : "English"
                onPicked: k => guide.app.bridge.setLanguage(k)
            }
        }
        WorkNote {
            text: Skin.t(guide.scenario ? "Edit the prompt, then copy it into your AI chat."
                                         : "Build a prompt for your AI assistant. You decide what to copy and send.")
            font.pixelSize: 13
        }

        ColumnLayout {
            visible: !guide.scenario && !guide.issue
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 10
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    Type { text: Skin.t("Leading host"); font.weight: Font.Medium }
                    Select {
                        id: host
                        objectName: "setup-host"
                        Accessible.name: Skin.t("Leading host")
                        Layout.fillWidth: true
                        model: [null].concat(guide.options.hosts || [])
                        label: row => row ? row.name + " · " + Skin.t(guide.states[row.state] || "Unknown")
                                          : Skin.t("Help me choose")
                    }
                }
                ColumnLayout {
                    visible: !!guide.options.projects?.length
                    enabled: summary.checked
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    Type { text: Skin.t("Project"); font.weight: Font.Medium }
                    Select {
                        id: project
                        objectName: "setup-project"
                        Accessible.name: Skin.t("Project")
                        Layout.fillWidth: true
                        model: [""].concat(guide.options.projects || [])
                        label: value => value || Skin.t("No specific project")
                    }
                }
            }
            C.CheckBox {
                id: summary
                objectName: "setup-summary"
                Layout.fillWidth: true
                enabled: !!guide.options.summaryAvailable
                checked: true
                text: Skin.t("Include local summary")
                leftPadding: 0
                contentItem: Column {
                    leftPadding: summary.indicator.width + 7
                    spacing: 2
                    Type { text: summary.text; font.weight: Font.Medium }
                    WorkNote {
                        width: parent.width - parent.leftPadding
                        text: Skin.t(guide.options.summaryAvailable
                                     ? "Host status, counts and access settings. No paths, credentials or project files."
                                     : "Saved settings could not be read. You can still create a prompt without a summary.")
                    }
                }
            }
            GridLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                columns: 2
                columnSpacing: 10
                rowSpacing: 10
                Repeater {
                    model: guide.options.scenarios || []
                    delegate: C.AbstractButton {
                        id: card
                        required property var modelData
                        objectName: "setup-" + modelData.id
                        text: Skin.t(modelData.title)
                        Accessible.description: Skin.t(modelData.detail)
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        Layout.preferredWidth: 1
                        Layout.preferredHeight: 1
                        padding: 14
                        onClicked: guide.generate(modelData)
                        background: Rectangle {
                            radius: 11
                            color: card.hovered || card.visualFocus ? Skin.chosen : Skin.paper
                            border.color: card.visualFocus || card.hovered ? Skin.accent : Skin.hair
                        }
                        contentItem: RowLayout {
                            spacing: 11
                            Mark {
                                Layout.preferredWidth: 20; Layout.preferredHeight: 20
                                icon: ({setup: 4, routes: 2, workflow: 1, mcp: 5})[card.modelData.id]
                                ink: Skin.accent
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 4
                                Type {
                                    Layout.fillWidth: true
                                    text: card.text; font.pixelSize: 14; font.weight: Font.DemiBold
                                    wrapMode: Text.Wrap; elide: Text.ElideNone
                                }
                                WorkNote { text: Skin.t(card.modelData.detail) }
                            }
                            Type { text: "›"; color: Skin.accent; font.pixelSize: 19 }
                        }
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                    }
                }
            }
        }
        ColumnLayout {
            visible: !!guide.issue
            Layout.fillHeight: true
            WorkNote { text: Skin.t(guide.issue); color: Skin.error }
            Button { text: Skin.t("Try again"); onClicked: guide.reload() }
        }
        C.ScrollView {
            id: scroll
            visible: !!guide.scenario
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: availableWidth
            clip: true
            background: Rectangle { radius: 9; color: Skin.paper; border.color: Skin.hair }
            C.TextArea {
                id: prompt
                objectName: "setup-prompt"
                Accessible.name: Skin.t("Setup assistant")
                padding: 14; rightPadding: 22
                color: Skin.ink
                font.pixelSize: 14
                selectionColor: Skin.accent; selectedTextColor: Skin.contrast
                wrapMode: TextEdit.Wrap
                textFormat: TextEdit.PlainText
                selectByMouse: true
                background: null
                onTextChanged: guide.copied = false
            }
        }
        RowLayout {
            Layout.fillWidth: true
            Button {
                objectName: "setup-back"
                visible: !!guide.scenario
                text: Skin.t("Back")
                onClicked: guide.resetPrompt()
            }
            Item { Layout.fillWidth: true }
            Type { text: "✓  " + Skin.t("Copied"); visible: guide.copied; color: Skin.accent }
            Button {
                objectName: "setup-close"
                text: Skin.t(guide.scenario ? "Close" : "Not now")
                onClicked: guide.close()
            }
            Button {
                objectName: "setup-copy"
                text: Skin.t("Copy prompt"); primary: true
                visible: !!guide.scenario
                enabled: !!prompt.text.trim()
                onClicked: {
                    guide.app.bridge.copyTemplate(prompt.text)
                    guide.copied = true
                }
            }
        }
    }
}
