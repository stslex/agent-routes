import QtQuick
import QtQuick.Controls.Basic

Rectangle {
    id: badge
    required property var app
    required property string status
    property bool pill: false
    readonly property color ink: app.toneFor(status)
    color: Qt.alpha(ink, pill ? 0.1 : 0)
    radius: height / 2
    implicitWidth: row.implicitWidth + (pill ? 22 : 0)
    implicitHeight: row.implicitHeight + (pill ? 12 : 0)
    Row {
        id: row
        anchors.centerIn: parent
        spacing: 5
        Glyph {
            anchors.verticalCenter: parent.verticalCenter
            width: badge.pill ? 16 : 13
            height: width
            symbol: badge.status
            tone: badge.ink
        }
        Label {
            text: badge.app.label(badge.status)
            font.pixelSize: badge.pill ? 13 : 11
            font.weight: Font.DemiBold
            color: badge.ink
        }
    }
}
