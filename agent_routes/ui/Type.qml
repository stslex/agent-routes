import QtQuick
import QtQuick.Controls.Basic as C

Text {
    id: label
    property bool showFull: false
    HoverHandler { id: hover; enabled: label.showFull && label.truncated }
    C.ToolTip.visible: hover.hovered
    C.ToolTip.delay: 400
    C.ToolTip.text: showFull && truncated ? "<p>" + text.replace(/&/g, "&amp;")
        .replace(/</g,"&lt;").replace(/>/g,"&gt;") + "</p>" : ""
    property bool mono: false
    property bool caps: false
    color: caps ? Skin.quiet : Skin.ink
    textFormat: Text.PlainText
    font.family: mono || caps ? Skin.mono : "Inter"
    font.pixelSize: caps ? 10 : mono ? 11 : 13
    font.capitalization: caps ? Font.AllUppercase : Font.MixedCase
    font.letterSpacing: caps ? 1 : 0
    elide: Text.ElideRight
    verticalAlignment: Text.AlignVCenter
}
