import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ScrollView {
    id: view
    required property var editor
    signal remove()
    readonly property var app: editor.app
    readonly property var graph: editor.draft?.graph || ({})
    readonly property bool multi: graph.kind === "multi"
    readonly property var items: (multi ? graph.workflows : graph.nodes) || []
    contentWidth: availableWidth
    clip: true
    ColumnLayout {
        width: Math.max(1, view.availableWidth - 44)
        x: 22
        spacing: 18
        visible: !!view.editor.original
        Item { implicitHeight: 4 }
        GridLayout {
            columns: view.width < 570 ? 1 : 2
            rowSpacing: 12
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 7
                Label {
                    Layout.fillWidth: true
                    color: view.app.quiet
                    font.pixelSize: 12
                    elide: Text.ElideMiddle
                    text: (view.multi ? view.app.t("Workflow set", "Набор сценариев") : view.app.t("Workflow", "Сценарий")) + "   " + view.editor.current.subtitle
                }
                Label {
                    Layout.fillWidth: true
                    font.pixelSize: 20
                    font.weight: Font.DemiBold
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    text: view.editor.current.title
                }
                Label {
                    visible: !view.editor.draft?.installed
                    color: view.app.quiet
                    font.pixelSize: 12
                    text: view.app.t("Command not installed", "Команда не установлена")
                }
            }
            RowLayout {
                spacing: 10
                ActionButton {
                    symbol: "delete"
                    destructive: true
                    text: view.app.t("Delete","Удалить")
                    onClicked: view.remove()
                }
                ActionButton {
                    objectName: "editWorkflow"
                    symbol: "edit"
                    prominent: true
                    text: view.app.t("Edit","Редактировать")
                    onClicked: {
                        view.app.clearSearch();
                        view.editor.editingWorkflow = true;
                    }
                }
            }
        }
        Label {
            text: view.graph.description || ""
            visible: !!text
            Layout.fillWidth: true
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        Label {
            visible: !!view.editor.draft?.variants?.length
            text: view.app.t("Choose a variant in the editor", "Выберите вариант в редакторе")
            color: view.app.caution
        }
        Label {
            text: (view.multi ? view.app.t("Included workflows", "В наборе") : view.app.t("Steps", "Шаги")) + "   " + view.items.length
            font.weight: Font.DemiBold
        }
        FormGroup {
            visible: view.items.length > 0
            Repeater {
                model: view.items
                delegate: AbstractButton {
                    id: step
                    required property var modelData
                    readonly property var entry: view.multi ? view.editor.entries[modelData] : modelData
                    readonly property bool available: !!entry && entry.graph?.kind === "workflow" && !entry.variants?.length
                    Layout.fillWidth: true
                    implicitHeight: 50
                    enabled: view.multi && available
                    onClicked: view.editor.select(modelData)
                    background: Rectangle {
                        radius: 13
                        color: step.hovered || step.visualFocus ? view.app.chosen : "transparent"
                    }
                    contentItem: RowLayout {
                        spacing: 12
                        Mark { symbol: view.multi ? "workflow" : step.entry?.phase || "investigate"; tone: view.app.toneFor(symbol) }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 4
                            Label {
                                Layout.fillWidth: true
                                elide: Text.ElideMiddle
                                textFormat: Text.PlainText
                                text: view.multi ? step.entry?.name || step.modelData : step.entry?.id || view.app.t("Missing ID", "Нет ID")
                                font.pixelSize: 14
                                font.weight: Font.Medium
                            }
                            Label {
                                Layout.fillWidth: true
                                visible: !!text
                                textFormat: Text.PlainText
                                text: view.multi ? view.editor.descriptor(step.modelData, step.entry || {}).subtitle : step.entry?.outcome || ""
                                font.pixelSize: 12
                                color: view.app.quiet
                                elide: Text.ElideMiddle
                            }
                        }
                        Label {
                            color: view.app.quiet
                            text: view.multi ? (step.available ? "›" : view.app.t("Unavailable", "Недоступен")) : view.app.label(step.entry?.phase)
                        }
                    }
                }
            }
        }
    }
    Label {
        visible: !view.editor.original
        anchors.centerIn: parent
        color: view.app.quiet
        text: view.app.t("No workflows", "Нет сценариев")
    }
}
