import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Dialog {
    id: sheet
    required property var app
    property string confirmText
    modal: true
    anchors.centerIn: Overlay.overlay
    padding: 18
    background: Rectangle { radius: 19; color: sheet.app.surface; border.color: sheet.app.line }
    header: Item {
        implicitHeight: 65
        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 18
            anchors.rightMargin: 18
            Label {
                Layout.fillWidth: true
                elide: Text.ElideMiddle
                textFormat: Text.PlainText
                text: sheet.title
                font.pixelSize: 18
                font.weight: Font.DemiBold
            }
            ActionButton {
                visible: !sheet.confirmText
                iconOnly: true
                symbol: "close"
                text: sheet.app.t("Close", "Закрыть")
                onClicked: sheet.reject()
            }
        }
        Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: sheet.app.line }
    }
    footer: RowLayout {
        visible: !!sheet.confirmText
        spacing: 10
        Item { Layout.fillWidth: true }
        ActionButton {
            objectName: "cancelDialog"
            Layout.bottomMargin: 16
            text: sheet.app.t("Cancel", "Отмена")
            onClicked: sheet.reject()
        }
        ActionButton {
            objectName: "confirmDialog"
            Layout.bottomMargin: 16
            Layout.rightMargin: 18
            destructive: true
            text: sheet.confirmText
            onClicked: sheet.accept()
        }
    }
}
