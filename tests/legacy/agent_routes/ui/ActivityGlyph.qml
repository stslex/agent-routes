pragma ComponentBehavior: Bound
import QtQuick

// Vector marks use the host's ink. Only the small foreground layer moves.
Item {
    id: glyph
    required property color ink
    property string kind: "branch"
    property bool motion: false
    property real phase: 0
    readonly property real wave: (1 - Math.cos(phase * 2 * Math.PI)) / 2
    implicitWidth: 22
    implicitHeight: width
    NumberAnimation on phase {
        running: glyph.motion && glyph.visible
        from: 0; to: 1
        duration: glyph.kind === "mcp" ? 1350 : 1850
        loops: Animation.Infinite
    }
    component InkLayer: Canvas {
        required property bool marker
        width: 72
        height: 72
        anchors.centerIn: parent
        scale: glyph.width / width
        transformOrigin: Item.Center
        property color tint: glyph.ink
        property string symbol: glyph.kind
        onTintChanged: requestPaint()
        onSymbolChanged: requestPaint()
        onPaint: {
            const c = getContext("2d")
            c.reset()
            c.scale(3, 3)
            c.strokeStyle = tint
            c.fillStyle = tint
            c.lineWidth = glyph.width <= 14 ? 2.25 : 1.65
            c.lineJoin = "round"
            c.lineCap = "round"
            const line = function(...pts) {
                c.beginPath()
                c.moveTo(pts[0],pts[1])
                for (let i=2;i<pts.length;i+=2) c.lineTo(pts[i],pts[i+1])
                c.stroke()
            }
            const ring = function(x, y, r) {
                c.beginPath(); c.arc(x,y,r,0,Math.PI*2); c.stroke()
            }
            const dot = function(x, y, r) {
                c.beginPath(); c.arc(x,y,r,0,Math.PI*2); c.fill()
            }
            if (marker) {
                switch(symbol) {
                case "review": ring(15,13,4); line(18,16,22,20); break
                case "search": ring(10,10,6); line(14.5,14.5,20,20); break
                case "read": line(5,8,9,9); line(15,9,19,8); break
                case "write":
                case "edit": line(5,15,6,11,14,3,17,6,9,14,5,15); line(12,5,15,8); break
                case "mcp": dot(6,12,2); break
                case "execute": line(11,17,18,17); break
                case "branch": dot(12,17.8,2.4); break
                default: break
                }
                return
            }
            switch(symbol) {
            case "review":
                line(14,20,4,20,4,3,17,3,17,6)
                line(7.5,7,12.5,7); line(7.5,11,9,11); break
            case "search": break
            case "read":
                line(2,5,7,5,12,7,17,5,22,5,22,18,17,18,12,20,7,18,2,18,2,5)
                line(12,7,12,20); break
            case "write":
            case "edit": line(3,20,21,20); break
            case "mcp":
                line(6,5,2,5,2,19,6,19); line(18,5,22,5,22,19,18,19)
                c.globalAlpha = 0.4; line(6,12,18,12); break
            case "execute": line(4,6,10,12,4,18); break
            case "done": line(4,12,10,18,20,6); break
            case "failed":
            case "interrupted": ring(12,12,9); line(12,7,12,13); dot(12,17,1); break
            case "cancelled": ring(12,12,9); line(6,6,18,18); break
            case "branch":
                ring(5,5,2.8); ring(19,5,2.8); ring(12,19,2.8)
                c.beginPath(); c.moveTo(5,8); c.quadraticCurveTo(5,12.5,10,12.5)
                c.lineTo(14,12.5); c.quadraticCurveTo(19,12.5,19,8); c.stroke()
                line(12,12.5,12,16); break
            }
        }
    }
    InkLayer { marker: false }
    InkLayer {
        marker: true
        visible: glyph.kind !== "branch" || glyph.motion
        readonly property real d: glyph.motion ? glyph.wave : 0.35
        anchors.horizontalCenterOffset: glyph.width / 24 * ({
            mcp: 12*d, review: 2*d-1, search: 3*d-1.5, edit: 5*d, write: 5*d
        }[glyph.kind] || 0)
        anchors.verticalCenterOffset: glyph.width / 24 * ({
            read: 6*d, review: 4*d-2, search: 2*Math.sin(glyph.phase*2*Math.PI),
            edit: Math.sin(glyph.phase*8*Math.PI), write: Math.sin(glyph.phase*8*Math.PI)
        }[glyph.kind] || 0)
        opacity: !glyph.motion ? 1 : glyph.kind === "execute" ? 0.25 + 0.75*d
            : glyph.kind === "branch" ? d : 1
    }
}
