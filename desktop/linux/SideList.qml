import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

ListView {
    id: list
    required property var app
    required property string selection
    signal chosen(string key)
    clip: true
    spacing: 4
    currentIndex: model.findIndex(row => row.key === selection)
    keyNavigationEnabled: false
    Keys.onDownPressed: if (currentIndex + 1 < count) chosen(model[currentIndex + 1].key)
    Keys.onUpPressed: if (currentIndex > 0) chosen(model[currentIndex - 1].key)
    highlightMoveDuration: app.motion ? 210 : 0
    highlightResizeDuration: 0
    highlight: Glass { selected: true }
    ScrollBar.vertical: ScrollBar {}
    delegate: AbstractButton {
        id: entry
        required property var modelData
        objectName: "library-" + modelData.key
        width: ListView.view.width
        height: 58
        onClicked: list.chosen(modelData.key)
        Accessible.name: modelData.title + " " + modelData.subtitle
        Accessible.selected: entry.ListView.isCurrentItem
        background: Rectangle {
            radius: 13
            color: entry.hovered ? Qt.alpha(list.app.ink, 0.045) : "transparent"
            border.color: entry.visualFocus ? list.app.accent : "transparent"
        }
        contentItem: RowLayout {
            spacing: 10
            Item { implicitWidth: 2 }
            Mark { symbol: entry.modelData.symbol; tone: list.app.toneFor(symbol) }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.rightMargin: 12
                spacing: 3
                Label {
                    Layout.fillWidth: true
                    elide: Text.ElideMiddle
                    textFormat: Text.PlainText
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                    text: entry.modelData.title
                }
                Label {
                    Layout.fillWidth: true
                    elide: Text.ElideMiddle
                    textFormat: Text.PlainText
                    font.pixelSize: 12
                    color: list.app.quiet
                    text: entry.modelData.subtitle
                }
            }
        }
    }
}
