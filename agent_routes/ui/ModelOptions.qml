pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C

// The empty ID means "follow the parent". Pinning today's default is a separate choice.
C.Control {
    id: picker
    required property var choices
    required property string selectedId
    property string inheritLabel: ""
    property bool included: true
    property var label: row => row.id + (row.name && row.name !== row.id ? "  ·  " + row.name : "") +
        (row.source === "hint" ? "  ·  " + Skin.t("unverified") : "")
    signal picked(string id)
    readonly property var rows: {
        const items = choices.slice()
        if (inheritLabel && selectedId && !items.some(c => c.id === selectedId))
            items.unshift({id:selectedId})
        if (inheritLabel) items.unshift({id:"", name:inheritLabel})
        return items
    }
    readonly property int count: rows.length
    readonly property int currentIndex: included ? rows.findIndex(c => c.id === selectedId) : -1
    visible: count > 0
    padding: 3
    topPadding: padding + (inheritLabel ? guidance.implicitHeight + 4 : 0)
    implicitWidth: 140
    implicitHeight: Math.min(count, 5) * 29 + topPadding + bottomPadding
    focusPolicy: Qt.StrongFocus
    Accessible.role: Accessible.List
    Accessible.name: Skin.t("Models")
    Accessible.description: {
        const selection = included ? selectedId || inheritLabel : ""
        return inheritLabel ? [selection, guidance.text].filter(Boolean).join(" · ") : selection
    }
    function choose(index) {
        if (index >= 0 && index < count) picked(rows[index].id)
    }
    Keys.onPressed: event => {
        if (event.key === Qt.Key_Home) choose(0)
        else if (event.key === Qt.Key_End) choose(count - 1)
        else return
        event.accepted = true
    }
    Keys.onDownPressed: choose(currentIndex + 1)
    Keys.onUpPressed: choose(currentIndex - 1)
    background: Rectangle {
        radius: 8
        color: Skin.paper
        border.color: picker.visualFocus ? Skin.accent : Skin.hair
    }
    Type {
        id: guidance
        visible: !!picker.inheritLabel
        x: picker.leftPadding + 8
        y: picker.padding + 2
        width: Math.max(0, picker.availableWidth - 16)
        text: picker.inheritLabel ? Skin.t("Automatic follows settings. Pin a model to keep using its ID.") : ""
        wrapMode: Text.Wrap
        elide: Text.ElideNone
        font.pixelSize: 11
        color: Skin.quiet
        Accessible.ignored: true
    }
    contentItem: ListView {
        id: list
        clip: true
        model: picker.rows
        currentIndex: picker.currentIndex
        highlightMoveDuration: 0
        boundsBehavior: Flickable.StopAtBounds
        interactive: picker.count > 5
        C.ScrollBar.vertical: C.ScrollBar {
            policy: list.interactive ? C.ScrollBar.AlwaysOn : C.ScrollBar.AlwaysOff
            contentItem: Rectangle { implicitWidth:4; radius:2; color:Skin.muted }
            background: Item {}
        }
        delegate: C.AbstractButton {
            id: row
            required property var modelData
            required property int index
            readonly property bool chosen: index === picker.currentIndex
            readonly property bool inherited: !!picker.inheritLabel && modelData.id === ""
            objectName: picker.objectName + "-" + (modelData.id || "inherit")
            width: list.width - (list.interactive ? 12 : 0)
            height: 29
            focusPolicy: Qt.NoFocus
            text: !picker.inheritLabel ? picker.label(modelData) :
                  inherited ? Skin.t("Auto") + " · " + modelData.name :
                  (chosen ? Skin.t("Pinned") : Skin.t("Pin")) + " · " + picker.label(modelData)
            Accessible.role: Accessible.ListItem
            Accessible.selected: chosen
            Accessible.description: picker.inheritLabel ? Skin.t(inherited
                ? "Follows the source as it changes." : "Pins this exact model ID.") : ""
            onClicked: {
                picker.forceActiveFocus(Qt.MouseFocusReason)
                picker.choose(index)
            }
            background: Rectangle {
                radius: 5
                color: row.chosen ? Skin.chosen : row.hovered ? Skin.hover : "transparent"
            }
            contentItem: Type {
                leftPadding: 8
                rightPadding: 5
                text: (row.chosen ? "✓  " : "    ") + (row.inherited ? "↳  " : "") + row.text
                elide: Text.ElideMiddle
                font.pixelSize: 12
                font.weight: row.inherited ? Font.DemiBold : Font.Normal
                color: Skin.ink
                showFull: true
            }
            HoverHandler { cursorShape: Qt.PointingHandCursor }
        }
    }
}
