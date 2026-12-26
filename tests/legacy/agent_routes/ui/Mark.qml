pragma ComponentBehavior: Bound
import QtQuick

// Navigation symbols share one 20-unit grid.
Canvas {
    id: mark
    required property int icon
    property color ink: Skin.quiet
    implicitWidth: 18; implicitHeight: width
    onInkChanged: requestPaint()
    onIconChanged: requestPaint()
    onPaint: {
        const c = getContext("2d")
        c.reset()
        c.scale(width/20,height/20)
        c.strokeStyle = ink
        c.lineWidth = 1.55
        c.lineJoin = "round"
        c.lineCap = "round"
        const line = function(...pts) {
            c.beginPath(); c.moveTo(pts[0],pts[1])
            for(let i=2;i<pts.length;i+=2) c.lineTo(pts[i],pts[i+1])
            c.stroke()
        }
        const ring = function(x,y,r) {
            c.beginPath(); c.arc(x,y,r,0,Math.PI*2); c.stroke()
        }
        switch(icon) {
        case 0: line(1,10,5,10,8,3,12,17,15,10,19,10); break
        case 1:
            ring(5,4,2.1); ring(5,16,2.1); ring(15,4,2.1)
            line(5,6.1,5,13.9)
            c.beginPath(); c.moveTo(15,6.1); c.bezierCurveTo(15,13,5,7,5,14); c.stroke()
            break
        case 2:
            line(6,7,13,14,10,17,6,17,3,14,3,10,6,7)
            line(9,4,16,11,18,9,18,5,15,2,11,2,9,4)
            line(7,8,9,6); line(12,13,14,11); break
        case 3: line(2,5,2,16,18,16,18,6,10,6,8,4,2,4,2,5); break
        case 5:
            line(2,3,18,3,18,14,2,14,2,3)
            line(6,17,14,17); line(10,14,10,17)
            line(5,6,8,8.5,5,11); line(10,11,14,11); break
        case 4:
            for(let j=0;j<3;j++) {
                const y = 4+6*j, x = j===1 ? 13 : 7
                line(2,y,x-2,y); ring(x,y,1.9); line(x+2,y,18,y)
            }
        }
    }
}
