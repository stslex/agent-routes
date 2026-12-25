pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C

C.AbstractButton {
    id: button
    property bool primary: false
    property bool plain: false
    property bool danger: false
    property string hint: ""
    property bool mono: false
    padding: 10
    implicitWidth: Math.max(30, caption.implicitWidth + padding * 2)
    implicitHeight: 31
    scale: down ? .966 : 1
    opacity: enabled ? 1 : .4
    Behavior on scale { NumberAnimation { duration: 100 } }
    background: Rectangle {
        radius: 8
        color: button.primary ? Skin.accent : button.down ? Skin.chosen :
            button.hovered ? Skin.hair : button.plain ? "transparent" : Skin.hover
        border.color: button.visualFocus ? Skin.accent : button.primary || button.plain ? "transparent" : Skin.hair
        Behavior on color { ColorAnimation { duration: 140 } }
    }
    contentItem: Type {
        id: caption
        horizontalAlignment: Text.AlignHCenter
        text: button.text
        font.pixelSize: 12
        font.weight: Font.Medium
        mono: button.mono
        color: button.primary ? Skin.contrast : button.danger ? Skin.error : button.plain && !button.hovered ? Skin.quiet : Skin.ink
    }
    C.ToolTip.visible: hovered && !!hint
    C.ToolTip.text: hint
    C.ToolTip.delay: 450
    HoverHandler { cursorShape: Qt.PointingHandCursor }
}
