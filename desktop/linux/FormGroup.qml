import QtQuick
import QtQuick.Layouts

Rectangle {
    id: card
    default property alias fields: column.data
    property int inset: 14
    property alias spacing: column.spacing
    Layout.fillWidth: true
    implicitHeight: column.implicitHeight + inset * 2
    radius: 17
    color: palette.window
    border.color: Qt.alpha(palette.windowText, 0.07)
    ColumnLayout {
        id: column
        x: card.inset
        y: card.inset
        width: Math.max(1, card.width - 2 * card.inset)
        spacing: 10
    }
}
