import QtQuick
import QtQuick.Controls.Basic

Glass {
    id: rail
    required property var app
    implicitWidth: 76
    implicitHeight: 8 + 65 * app.tabs.length
    radius: 23
    function step(delta) {
        app.page = (app.page + delta + items.count) % items.count;
        items.itemAt(app.page).forceActiveFocus(Qt.TabFocusReason);
    }
    Keys.onDownPressed: step(1)
    Keys.onRightPressed: step(1)
    Keys.onUpPressed: step(-1)
    Keys.onLeftPressed: step(-1)
    Glass {
        x: 4
        y: rail.app.page * 65 + 4
        width: 68
        height: 65
        radius: 19
        selected: true
        Behavior on y {
            enabled: rail.app.motion
            NumberAnimation { duration: 210; easing.type: Easing.InOutCubic }
        }
    }
    Repeater {
        id: items
        model: rail.app.tabs
        delegate: AbstractButton {
            id: tab
            required property int index
            required property string modelData
            readonly property bool current: index === rail.app.page
            x: 4
            y: 4 + index * 65
            width: 68
            height: 65
            activeFocusOnTab: current
            objectName: "tab-" + index
            Accessible.name: modelData
            Accessible.selected: current
            onClicked: rail.app.page = index
            ToolTip.visible: hovered
            ToolTip.text: modelData + " · " + rail.app.counts[index]
            ToolTip.delay: 500
            background: Rectangle {
                radius: 19
                color: Qt.alpha(rail.app.ink, tab.down ? 0.115 : tab.hovered ? 0.055 : 0)
                border.color: tab.visualFocus ? rail.app.accent : "transparent"
            }
            contentItem: Column {
                topPadding: 13
                spacing: 6
                Glyph {
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: 22
                    height: 22
                    symbol: ["running", "routes", "workflows", "targets", "usage", "settings"][tab.index]
                    tone: caption.color
                }
                Label {
                    id: caption
                    width: parent.width - 4
                    anchors.horizontalCenter: parent.horizontalCenter
                    text: tab.modelData
                    color: tab.current ? rail.app.ink : rail.app.quiet
                    font.pixelSize: 10
                    font.weight: tab.current ? Font.DemiBold : Font.Medium
                    fontSizeMode: Text.HorizontalFit
                    minimumPixelSize: 8
                    horizontalAlignment: Text.AlignHCenter
                }
            }
        }
    }
}
