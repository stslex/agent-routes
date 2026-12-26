import QtQuick

// A solid base keeps labels legible on compositors without backdrop blur.
Rectangle {
    id: glass
    property bool selected: false
    property color tint: "transparent"
    property color edge: Qt.alpha(palette.windowText, selected ? 0.34 : 0.14)
    readonly property color base: Qt.tint(selected ? palette.midlight : palette.button, tint)
    radius: 13
    border.color: edge
    gradient: Gradient {
        orientation: Gradient.Horizontal
        GradientStop { position: 0; color: Qt.tint(glass.base, Qt.alpha("white", glass.selected ? 0.12 : 0.05)) }
        GradientStop { position: 0.26; color: glass.base }
        GradientStop { position: 0.86; color: Qt.darker(glass.base, 1.06) }
        GradientStop { position: 1; color: glass.base }
    }
}
