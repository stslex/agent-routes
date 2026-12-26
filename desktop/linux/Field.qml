import QtQuick
import QtQuick.Controls.Basic

TextField {
    id: field
    property bool inlineValue: false
    horizontalAlignment: inlineValue ? Text.AlignRight : Text.AlignLeft
    hoverEnabled: true
    implicitHeight: 32
    leftPadding: 10
    rightPadding: 10
    selectByMouse: true
    color: palette.windowText
    placeholderTextColor: palette.placeholderText
    background: Rectangle {
        visible: !field.inlineValue || field.hovered || field.activeFocus || !field.text
        radius: 9
        color: field.palette.base
        border.color: Qt.alpha(field.palette.windowText, field.activeFocus ? 0.56 : 0.12)
    }
}
