pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C

C.ComboBox {
    id: control
    property var label: value => String(value)
    property string emptyText: Skin.t("Choose…")
    implicitWidth: 154
    implicitHeight: 32
    leftPadding: 10
    rightPadding: 29
    focusPolicy: Qt.StrongFocus
    opacity: enabled ? 1 : .65
    displayText: currentIndex < 0 ? emptyText : label(model[currentIndex])
    contentItem: Type {
        text: control.displayText
        color: control.currentIndex < 0 ? Skin.quiet : Skin.ink
        showFull: true
    }
    indicator: Type {
        text: "▾"
        x: control.width - 21
        height: control.height
        color: Skin.quiet
    }
    background: Rectangle {
        radius: 7
        color: Skin.paper
        border.color: control.visualFocus || control.popup.visible ? Skin.accent : Skin.hair
    }
    delegate: C.ItemDelegate {
        id: entry
        required property int index
        required property var modelData
        width: list.width
        padding: 9
        implicitHeight: contentItem.implicitHeight + 18
        highlighted: control.highlightedIndex === index
        text: control.label(modelData)
        contentItem: Type {
            text: entry.text
            color: Skin.ink
            wrapMode: Text.Wrap
            elide: Text.ElideNone
            font.weight: entry.index === control.currentIndex ? Font.DemiBold : Font.Normal
        }
        background: Rectangle {
            radius: 6
            color: entry.highlighted ? Skin.chosen : entry.hovered ? Skin.hover : "transparent"
            Rectangle {
                visible: entry.index === control.currentIndex
                width: 3; height: parent.height - 14; y: 7; radius: 2; color: Skin.accent
            }
        }
    }
    popup: C.Popup {
        y: control.height + 3
        width: control.width
        margins: 8
        padding: 5
        implicitHeight: Math.min(list.contentHeight + 10, 300, (control.Window.height || 600) * .55)
        background: Rectangle { radius: 9; color: Skin.paper; border.color: Skin.hair }
        contentItem: ListView {
            id: list
            clip: true
            model: control.popup.visible ? control.delegateModel : null
            currentIndex: control.highlightedIndex
            highlightMoveDuration: 0
            boundsBehavior: Flickable.StopAtBounds
            C.ScrollIndicator.vertical: C.ScrollIndicator {}
        }
    }
}
