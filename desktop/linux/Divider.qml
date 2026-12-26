import QtQuick

// The one-pixel split line also serves as a wider drag target.
Rectangle {
    id: divider
    property int preferred: 294
    property int minimum: 200
    property int maximum: 296
    property int remaining: 430
    readonly property int limit: Math.max(minimum, Math.min(maximum, parent.width - remaining))
    x: Math.min(preferred, limit)
    width: 1
    height: parent.height
    color: Qt.alpha(palette.windowText, drag.containsMouse || drag.pressed ? 0.36 : 0.15)
    z: 2
    MouseArea {
        id: drag
        anchors.fill: parent
        anchors.leftMargin: -3
        anchors.rightMargin: -3
        cursorShape: Qt.SplitHCursor
        hoverEnabled: true
        onPositionChanged: mouse => {
            if (pressed)
                divider.preferred = Math.max(divider.minimum, Math.min(divider.limit, mapToItem(divider.parent, mouse.x, 0).x));
        }
    }
}
