import QtQuick

Canvas {
    id: g
    property int symbol: 0
    property color tone
    implicitWidth: 20
    implicitHeight: 20
    onToneChanged: requestPaint()
    onSymbolChanged: requestPaint()
    onPaint: {
        let c = getContext("2d");
        c.reset();
        c.scale(width / 24, height / 24);
        c.strokeStyle = tone;
        c.lineWidth = 1.9;
        c.lineCap = "round";
        c.lineJoin = "round";
        function path(a) {
            c.beginPath();
            c.moveTo(a[0], a[1]);
            for (let i = 2; i < a.length; i += 2)
                c.lineTo(a[i], a[i + 1]);
            c.stroke();
        }
        function ring(x, y, r) {
            c.beginPath();
            c.arc(x, y, r, 0, Math.PI * 2);
            c.stroke();
        }
        switch (symbol) {
        case 0:
            for (let i = 0; i < 5; i++) {
                let h = [3, 7, 10, 6, 3][i];
                path([4 + i * 4, 12 - h, 4 + i * 4, 12 + h]);
            }
            break;
        case 1:
        case 5:
            ring(4, 5, 2.6);
            ring(19, 4, 2.6);
            ring(10, 19, 2.6);
            path([4, 8, 10, 16, 10, 11, 15, 11, 19, 7]);
            break;
        case 2:
            path([2, 7, 12, 2, 22, 7, 12, 12, 2, 7]);
            path([2, 12, 12, 17, 22, 12]);
            path([2, 17, 12, 22, 22, 17]);
            break;
        case 3:
            path([4, 8, 9, 8, 9, 4, 14, 4, 14, 8, 19, 8, 19, 13, 22, 13, 22, 17, 19, 17, 19, 21, 4, 21, 4, 17, 7, 17, 7, 13, 4, 13, 4, 8]);
            break;
        case 4:
            ring(12, 12, 3);
            ring(12, 12, 8);
            for (let i = 0; i < 8; i++) {
                let a = i * Math.PI / 4;
                path([12 + 8 * Math.cos(a), 12 + 8 * Math.sin(a), 12 + 10.5 * Math.cos(a), 12 + 10.5 * Math.sin(a)]);
            }
            break;
        default:
            ring(12, 12, 9);
            path([7, 12, 11, 16, 17, 9]);
        }
    }
}
