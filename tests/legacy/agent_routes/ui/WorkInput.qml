import QtQuick
import QtQuick.Controls.Basic as C
import QtQuick.Layouts

C.TextField {
    id: input
    Layout.fillWidth: true
    implicitWidth: 105
    implicitHeight: 32
    leftPadding: 9
    rightPadding: 9
    Accessible.name: placeholderText
    placeholderTextColor: Skin.muted
    color: Skin.ink
    selectionColor: Skin.accent
    selectedTextColor: Skin.contrast
    font.family: "Inter"
    font.pixelSize: 13
    background: Rectangle {
        radius: 7; color: Skin.paper
        border.color: input.activeFocus ? Skin.accent : Skin.hair
    }
}
