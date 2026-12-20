pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C

C.AbstractButton {
    id: control
    required property var bridge
    required property string owner
    required property string name
    objectName: "color-" + owner
    implicitWidth: 28
    implicitHeight: 28
    readonly property int index: Skin.colorIndex(owner)
    Accessible.name: Skin.t("Change color") + " · " + name
    Accessible.description: Skin.t(Skin.colors[index]?.name || "")
    C.ToolTip.visible: hovered && !palettePopup.visible
    C.ToolTip.text: Accessible.name
    C.ToolTip.delay: 400
    onClicked: palettePopup.open()
    background: Rectangle {
        radius: 7
        color: control.hovered || control.visualFocus ? Skin.hair : "transparent"
        Rectangle {
            anchors.centerIn: parent
            width: 15; height: 15; radius: 8
            color: Skin.tint(control.owner)
        }
    }
    C.Popup {
        id: palettePopup
        y: control.height + 2
        margins: 10
        focus: true
        padding: 14
        background: Rectangle { radius: 11; color: Skin.paper; border.color: Skin.hair }
        contentItem: Column {
            spacing: 10
            Type { text: control.name; width: grid.width; font.weight: Font.DemiBold; showFull: true }
            Grid {
                id: grid
                columns: 5; spacing: 5
                Repeater {
                    model: Skin.colors
                    delegate: C.AbstractButton {
                        id: dot
                        required property int index
                        required property var modelData
                        width: 30; height: 30
                        objectName: control.objectName + "-" + index
                        Accessible.name: Skin.t(modelData.name)
                        Accessible.checkable: true
                        Accessible.checked: index === control.index
                        C.ToolTip.visible: hovered
                        C.ToolTip.text: Accessible.name
                        background: Rectangle {
                            radius: width / 2
                            color: Skin.swatch(dot.index)
                            border.color: dot.visualFocus || dot.hovered ? Skin.ink : "transparent"
                        }
                        contentItem: Type {
                            text: "✓"; visible: dot.index === control.index
                            horizontalAlignment: Text.AlignHCenter; color: Skin.paper
                        }
                        onClicked: { control.bridge.setOwnerColor(control.owner, index); palettePopup.close() }
                    }
                }
            }
            Button {
                width: grid.width
                text: Skin.t("Use default color")
                objectName: control.objectName + "-reset"
                onClicked: { control.bridge.setOwnerColor(control.owner, -1); palettePopup.close() }
            }
        }
    }
}
