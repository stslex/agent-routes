import QtQuick

Rectangle {
    id: mark
    required property string symbol
    property color tone: palette.windowText
    implicitWidth: 32
    implicitHeight: implicitWidth
    radius: width * 0.32
    color: Qt.alpha(tone, 0.10)
    border.color: Qt.alpha(tone, 0.12)
    Glyph {
        anchors.centerIn: parent
        width: parent.width * 0.54
        height: width
        symbol: mark.symbol
        tone: mark.tone
    }
}
