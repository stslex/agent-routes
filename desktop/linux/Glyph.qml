import QtQuick

Canvas {
    id: g
    property string symbol
    property color tone: palette.windowText
    implicitWidth: 20
    implicitHeight: 20
    onToneChanged: requestPaint()
    onSymbolChanged: requestPaint()
    onPaint: {
        const c = getContext("2d");
        c.reset();
        c.scale(width / 24, height / 24);
        c.strokeStyle = tone;
        c.fillStyle = tone;
        c.lineWidth = 1.9;
        c.lineCap = "round";
        c.lineJoin = "round";
        function path(...a) {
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
        case "running":
            for (let i = 0; i < 5; i++) {
                let h = [3, 7, 10, 6, 3][i];
                path(4 + i * 4, 12 - h, 4 + i * 4, 12 + h);
            }
            break;
        case "routes": case "workflow": case "lead":
            ring(12, 4, 2.5);
            ring(4, 18, 2.5);
            ring(20, 18, 2.5);
            path(10.5, 6.5, 5.5, 15.5);
            path(13.5, 6.5, 18.5, 15.5);
            path(7, 18, 17, 18);
            break;
        case "workflows":
            path(2, 7, 12, 2, 22, 7, 12, 12, 2, 7);
            path(2, 12, 12, 17, 22, 12);
            path(2, 17, 12, 22, 22, 17);
            break;
        case "targets":
            path(4, 8, 9, 8, 9, 4, 14, 4, 14, 8, 19, 8, 19, 13, 22, 13, 22, 17, 19, 17, 19, 21, 4, 21, 4, 17, 7, 17, 7, 13, 4, 13, 4, 8);
            break;
        case "usage":
            path(2,21,22,21);
            for (let j = 0; j < 3; ++j)
                c.fillRect(4 + 6*j, [11,3,7][j], 4, [7,15,11][j]);
            break;
        case "settings":
            ring(12, 12, 3);
            ring(12, 12, 8);
            for (let i = 0; i < 8; i++) {
                let a = i * Math.PI / 4;
                path(12 + 8 * Math.cos(a), 12 + 8 * Math.sin(a), 12 + 10.5 * Math.cos(a), 12 + 10.5 * Math.sin(a));
            }
            break;
        case "search": case "investigate": ring(10,10,7); path(15,15,21,21); break;
        case "pick": path(6,9,12,3,18,9); path(6,15,12,21,18,15); break;
        case "right": path(9,5,16,12,9,19); break;
        case "left": path(15,5,8,12,15,19); break;
        case "close": case "cancelled": path(6,6,18,18); path(6,18,18,6); break;
        case "folder": path(2,6,2,20,22,20,22,7,11,7,9,4,2,4,2,6); break;
        case "log": case "document":
            c.strokeRect(3,4,18,16);
            for(let i=8;i<=16;i+=4) path(7,i,17,i);
            break;
        case "failed": case "rejected": path(12,2,23,21,1,21,12,2); path(12,9,12,13); ring(12,17,0.5); break;
        case "queued": ring(12,12,9); path(12,6,12,12,16,14); break;
        case "interrupted": ring(12,12,9); path(10,9,10,15); path(14,9,14,15); break;
        case "skipped": ring(12,12,9); path(8,12,16,12); break;
        case "cancelling": case "stop": c.fillRect(5,5,14,14); break;
        case "plus": path(4,12,20,12); path(12,4,12,20); break;
        case "minus": path(4,12,20,12); break;
        case "delete": path(3,6,21,6); path(8,5,9,3,15,3,16,5); path(5,7,6,21,18,21,19,7); path(10,10,10,17); path(14,10,14,17); break;
        case "archive": c.strokeRect(2,4,20,4); path(4,9,4,20,20,20,20,9); path(10,12,14,12); break;
        case "edit": path(4,16,17,3,21,7,8,20,3,21,4,16); path(14,6,18,10); break;
        case "refresh": c.beginPath(); c.arc(12,12,8,0.2,5.4); c.stroke(); path(18,2,18,7,13,7); break;
        case "redo": case "undo":
            if (symbol === "redo") { c.translate(24,0); c.scale(-1,1); }
            path(9,4,3,10,9,16); c.beginPath(); c.moveTo(3,10); c.bezierCurveTo(16,10,20,10,21,20); c.stroke(); break;
        case "appearance": ring(12,12,9); c.beginPath(); c.arc(12,12,9,-Math.PI/2,Math.PI/2); c.fill(); break;
        case "clients": path(4,15,1,18,6,23,10,19); path(6,15,12,9,15,12,9,18,6,15); path(13,5,17,1,23,7,19,11); break;
        case "terminal": case "opencode": c.strokeRect(2,4,20,16); path(6,9,9,12,6,15); path(12,15,17,15); break;
        case "codex": case "implement": path(7,6,1,12,7,18); path(17,6,23,12,17,18); path(14,3,10,21); break;
        case "hermes": path(2,10,22,2,15,22,10,14,2,10); path(10,14,22,2); break;
        case "agy": path(10,2,12,10,20,12,12,14,10,22,8,14,1,12,8,10,10,2); path(19,1,19,7); path(16,4,22,4); break;
        case "zai": path(14,2,4,14,11,14,10,22,20,10,13,10,14,2); break;
        case "team": ring(9,8,4); ring(18,9,2.6); path(2,20,2,17,6,14,12,14,16,17,16,20,2,20); path(17,14,21,16,22,20,19,20); break;
        case "duplicate": c.strokeRect(3,3,13,13); c.fillStyle = g.palette.button; c.fillRect(8,8,13,13); c.strokeRect(8,8,13,13); break;
        case "fit": path(3,9,3,3,9,3); path(15,3,21,3,21,9); path(21,15,21,21,15,21); path(3,15,3,21,9,21); break;
        case "up": path(12,21,12,3); path(5,10,12,3,19,10); break;
        case "down": path(12,3,12,21); path(5,14,12,21,19,14); break;
        case "input": path(4,20,20,4); path(4,8,4,20,16,20); break;
        case "output": path(4,20,20,4); path(8,4,20,4,20,16); break;
        case "cost": ring(12,12,10); path(16,8,9,8,8,11,16,13,15,16,8,16); path(12,5,12,19); break;
        case "review": path(12,2,21,6,20,15,12,22,4,15,3,6,12,2); path(8,11,11,14,16,9); break;
        case "check": path(4,12,10,18,21,6); break;
        default: ring(12,12,9); path(7,12,11,16,17,9);
        }
    }
}
