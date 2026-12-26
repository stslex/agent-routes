import QtQuick
import QtQuick.Controls.Basic

ComboBox {
    id: box
    property bool inlineValue: false
    // ComboBox resets currentIndex to zero when its model is replaced,
    // even if the selected row did not change (e.g. editing a step name).
    required property int selectedIndex
    function restoreSelection() {
        currentIndex = Qt.binding(() => box.selectedIndex);
    }
    onModelChanged: restoreSelection()
    Component.onCompleted: restoreSelection()
    implicitHeight: 32
    implicitWidth: 168
    opacity: enabled ? 1 : 0.5
    leftPadding: 12
    rightPadding: 27
    background: Glass {
        visible: !box.inlineValue || box.hovered || box.visualFocus || box.down
        radius: height / 2
        edge: Qt.alpha(box.palette.windowText, box.visualFocus ? 0.8 : box.hovered ? 0.3 : 0.12)
    }
    indicator: Glyph {
        x: box.width - 22
        y: (box.height - height) / 2
        width: 13
        height: 13
        symbol: "pick"
        tone: box.palette.windowText
    }
    contentItem: Label {
        horizontalAlignment: box.inlineValue ? Text.AlignRight : Text.AlignLeft
        color: box.inlineValue ? box.palette.mid : box.palette.windowText
        text: box.displayText
        textFormat: Text.PlainText
        font.pixelSize: 12
        font.weight: Font.Medium
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideMiddle
    }
    delegate: ItemDelegate {
        required property int index
        width: ListView.view.width
        height: 32
        highlighted: box.highlightedIndex === index
        contentItem: Label {
            text: box.textAt(index)
            textFormat: Text.PlainText
            elide: Text.ElideMiddle
            font.weight: box.currentIndex === index ? Font.DemiBold : Font.Normal
            verticalAlignment: Text.AlignVCenter
        }
        background: Rectangle {
            radius: 8
            color: parent.highlighted || parent.hovered ? box.palette.midlight : "transparent"
        }
    }
    popup: Popup {
        width: Math.max(box.width, 160)
        y: box.height + 3
        padding: 5
        margins: 10
        implicitHeight: Math.min(contentItem.implicitHeight + 10, 308)
        background: Glass {}
        contentItem: ListView {
            clip: true
            implicitHeight: contentHeight
            model: box.popup.visible ? box.delegateModel : null
            currentIndex: box.highlightedIndex
            ScrollBar.vertical: ScrollBar {}
        }
    }
}
