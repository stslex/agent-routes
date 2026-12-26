pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: appearance
    required property var app
    spacing: 8
    RowLayout {
        Layout.fillWidth: true
        Type { text: Skin.t("Language"); font.pixelSize: 15; font.weight: Font.DemiBold; Layout.fillWidth: true }
        WorkChecks {
            objectName: "settings-language"
            Layout.preferredWidth: 186
            Layout.fillWidth: false
            options: ["en", "ru"]
            values: [Skin.language]
            label: k => k === "ru" ? "Русский" : "English"
            onPicked: k => appearance.app.bridge.setLanguage(k)
        }
    }
    Type { text: Skin.t("Workflow colors"); font.pixelSize: 15; font.weight: Font.DemiBold }
    Flow {
        Layout.fillWidth: true
        spacing: 6
        Repeater {
            model: ["self", "native", "route"].concat(Object.keys(appearance.app.cfg.targets).sort().map(k => "target:" + k))
            delegate: Rectangle {
                id: role
                required property string modelData
                readonly property string name: modelData.startsWith("target:") ? modelData.slice(7) : Skin.label(modelData)
                height: 34; width: Math.min(appearance.width, caption.implicitWidth + 44)
                color: Skin.hover; radius: 8
                OwnerColorPicker {
                    x: 2; anchors.verticalCenter: parent.verticalCenter
                    owner: role.modelData; name: role.name; bridge: appearance.app.bridge
                }
                Type {
                    id: caption
                    x: 32; width: role.width - 44; height: parent.height
                    text: role.name; showFull: true
                }
            }
        }
    }
}
