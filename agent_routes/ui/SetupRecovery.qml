pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

Rectangle {
    id: root
    required property var bridge
    color: Skin.base
    Binding { target: Skin; property: "palette"; value: root.bridge.colors }
    Binding { target: Skin; property: "language"; value: root.bridge.language }
    Binding { target: Skin; property: "strings"; value: root.bridge.interfaceData }
    SetupAssistant { id: setup; app: root }
    function openSetup() { setup.open() }
    ColumnLayout {
        anchors.centerIn: parent
        width: Math.min(440, parent.width - 48)
        spacing: 16
        Type { text: Skin.t("Could not read the saved settings."); font.pixelSize: 18 }
        WorkNote { text: Skin.t("Use the setup assistant to diagnose the problem. Restart Agent Routes after fixing the settings.") }
        Button {
            objectName: "setup-open"
            text: Skin.t("Open setup assistant")
            onClicked: root.openSetup()
        }
    }
}
