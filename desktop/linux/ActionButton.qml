import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

AbstractButton {
    id: action
    property string symbol
    property bool compact: false
    property bool iconOnly: false
    property bool prominent: false
    property bool destructive: false
    readonly property color ink: destructive ? palette.brightText : palette.windowText
    implicitHeight: iconOnly || compact ? 32 : 36
    implicitWidth: iconOnly ? 32 : row.implicitWidth + (compact ? 20 : 28)
    opacity: enabled ? 1 : 0.48
    Accessible.name: text
    ToolTip.visible: hovered && iconOnly
    ToolTip.text: text
    ToolTip.delay: 450
    background: Glass {
        radius: height / 2
        selected: action.prominent || action.checked
        tint: Qt.alpha(action.ink, action.down ? 0.13 : action.hovered || action.destructive ? 0.07 : 0)
        edge: Qt.alpha(action.ink, action.visualFocus ? 0.8 : action.destructive || action.hovered ? 0.34 : selected ? 0.22 : 0.11)
    }
    contentItem: Item {
        RowLayout {
            id: row
            anchors.centerIn: parent
            spacing: 6
            Glyph {
                visible: !!action.symbol
                symbol: action.symbol
                tone: action.ink
                implicitWidth: action.iconOnly ? 16 : 14
                implicitHeight: implicitWidth
            }
            Label {
                visible: !action.iconOnly
                color: action.ink
                font.pixelSize: action.compact ? 12 : 13
                font.weight: action.prominent ? Font.DemiBold : Font.Medium
                text: action.text
                textFormat: Text.PlainText
            }
        }
    }
}
