import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Switch {
    id: toggle
    Layout.fillWidth: true
    implicitHeight: Math.max(30, contentItem.implicitHeight)
    padding: 0
    rightPadding: 49
    opacity: enabled ? 1 : 0.5
    indicator: Rectangle {
        x: toggle.width - width
        y: (toggle.height - height) / 2
        width: 39; height: 23; radius: 12
        color: toggle.checked ? toggle.palette.highlight : toggle.palette.midlight
        border.color: toggle.visualFocus ? toggle.palette.windowText : Qt.alpha(toggle.palette.windowText, 0.2)
        Rectangle {
            x: 2 + 16 * toggle.visualPosition
            y: 2; width: 19; height: 19; radius: 10
            color: toggle.checked ? toggle.palette.highlightedText : toggle.palette.base
            border.color: Qt.alpha(toggle.palette.windowText, 0.12)
        }
    }
    contentItem: Label {
        text: toggle.text
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        verticalAlignment: Text.AlignVCenter
    }
}
