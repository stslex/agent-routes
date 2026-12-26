import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "GraphLayout.js" as Graph

Item {
    id: graph
    objectName: "graphCanvas"
    required property var workflow
    readonly property var app: workflow.app
    readonly property var nodes: workflow.nodes
    readonly property var points: nodes.map((n,i) => workflow.pos(i))
    readonly property var edges: nodes.length === points.length ? Graph.connections(nodes, points, workflow.indices) : []
    readonly property real leftBound: Math.min(0, ...workflow.positions.map(p => p[0]))
    readonly property real topBound: Math.min(0, ...workflow.positions.map(p => p[1]))
    readonly property real extentX: Math.max(136, ...workflow.positions.map(p => p[0] + 136 - leftBound))
    readonly property real extentY: Math.max(56, ...workflow.positions.map(p => p[1] + 56 - topBound))
    readonly property real fit: Math.min(2, Math.max(1, width - 56) / extentX, Math.max(1, height - 110) / extentY)
    readonly property real minimumZoom: Math.min(0.25, fit)
    property real zoom: 0
    readonly property real factor: zoom || (nodes.length > 1 ? Math.min(1.4, Math.max(0.5, fit)) : 1)
    property point pinned
    property bool fixedOrigin: false
    property var preview: null
    function resetView(scale) {
        fixedOrigin = false;
        zoom = scale;
        viewport.contentX = viewport.contentY = 0;
    }
    function zoomTo(scale) {
        const selected = points[workflow.current];
        const cx = width / 2, cy = (height - 54) / 2;
        const x = selected ? selected[0] + 68 : (viewport.contentX + cx - drawing.x) / factor;
        const y = selected ? selected[1] + 28 : (viewport.contentY + cy - drawing.y) / factor;
        fixedOrigin = false;
        zoom = Math.min(2, Math.max(minimumZoom, scale));
        viewport.contentX = Math.max(0, Math.min(viewport.contentWidth - width, drawing.x + x * factor - cx));
        viewport.contentY = Math.max(0, Math.min(viewport.contentHeight - height, drawing.y + y * factor - cy));
    }
    function arrange() {
        if (!workflow.commitID()) return;
        workflow.editor.change("layout", Graph.serialize(nodes, Graph.vertical(nodes)));
        resetView(0);
        Qt.callLater(graph.reveal);
    }
    Keys.onPressed: event => {
        if (event.key === Qt.Key_Delete || event.key === Qt.Key_Backspace)
            workflow.removeCurrent();
        else if (event.matches(StandardKey.Undo))
            workflow.editor.undoChange();
        else if (event.matches(StandardKey.Redo))
            workflow.editor.redoChange();
        else
            return;
        event.accepted = true;
    }
    onWidthChanged: fixedOrigin = false
    onHeightChanged: fixedOrigin = false
    Connections {
        target: graph.workflow.editor
        function onOriginalChanged() { graph.resetView(0); }
    }
    Connections {
        target: graph.workflow
        function onCurrentChanged() {
            if (graph.workflow.current >= 0)
                Qt.callLater(graph.reveal);
        }
    }
    function reveal() {
        const p = points[workflow.current];
        if (!p || workflow.motion || preview) return;
        const x = drawing.x + p[0] * factor, y = drawing.y + p[1] * factor;
        const dx = x - viewport.contentX, dy = y - viewport.contentY;
        if (dx < 0 || dx + 136 * factor > width)
            viewport.contentX = Math.max(0, Math.min(viewport.contentWidth - width, x + 68 * factor - width / 2));
        if (dy < 0 || dy + 56 * factor > height - 58)
            viewport.contentY = Math.max(0, Math.min(viewport.contentHeight - height, y + 28 * factor - height / 2));
    }
    Canvas {
        id: grid
        anchors.fill: parent
        property color ink: graph.app.quiet
        onInkChanged: requestPaint()
        onPaint: {
            const c = getContext("2d");
            c.reset();
            c.fillStyle = Qt.alpha(ink, 0.18);
            for (let x = 10; x < width; x += 20)
                for (let y = 10; y < height; y += 20)
                    c.fillRect(x,y,1.5,1.5);
        }
    }
    Flickable {
        id: viewport
        anchors.fill: parent
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        contentWidth: Math.max(width, drawing.x + (graph.leftBound + graph.extentX) * graph.factor + 28)
        contentHeight: Math.max(height, drawing.y + (graph.topBound + graph.extentY) * graph.factor + 82)
        ScrollBar.horizontal: ScrollBar {}
        ScrollBar.vertical: ScrollBar {}
        MouseArea {
            x: viewport.contentX
            y: viewport.contentY
            width: viewport.width
            height: viewport.height
            onClicked: {
                graph.forceActiveFocus();
                graph.workflow.choose(-1);
            }
        }
        WheelHandler {
            acceptedModifiers: Qt.ControlModifier
            onWheel: event => graph.zoomTo(graph.factor + Math.sign(event.angleDelta.y) * 0.15)
        }
        Item {
            id: drawing
            readonly property real minX: 28 - graph.leftBound * graph.factor
            readonly property real minY: 28 - graph.topBound * graph.factor
            x: graph.fixedOrigin ? Math.max(minX, graph.pinned.x)
                : minX + Math.max(0, (graph.width - 56 - graph.extentX * graph.factor) / 2)
            y: graph.fixedOrigin ? Math.max(minY, graph.pinned.y)
                : minY + Math.max(0, (graph.height - 110 - graph.extentY * graph.factor) / 2)
            scale: graph.factor
            transformOrigin: Item.TopLeft
            width: graph.extentX
            height: graph.extentY
            Repeater {
                model: graph.nodes.length
                delegate: Glass {
                    id: step
                    required property int index
                    readonly property var row: graph.nodes[index] || ({})
                    readonly property bool addressable: graph.workflow.indices.has(row.id)
                    objectName: "step-" + index
                    x: graph.workflow.pos(index)[0]
                    y: graph.workflow.pos(index)[1]
                    width: 136
                    height: 56
                    radius: 13
                    selected: graph.workflow.current === index
                    edge: selected || drag.containsMouse ? graph.app.accent : graph.app.line
                    z: selected ? 2 : 1
                    RowLayout {
                        anchors.fill: parent
                        anchors.margins: 7
                        spacing: 6
                        Mark { implicitWidth: 26; symbol: step.row.phase || "investigate"; tone: graph.app.toneFor(symbol) }
                        ColumnLayout {
                            spacing: 2
                            Label {
                                id: stepTitle
                                Layout.fillWidth: true
                                elide: Text.ElideRight
                                font.pixelSize: 12
                                fontSizeMode: Text.HorizontalFit
                                minimumPixelSize: 10
                                font.weight: Font.DemiBold
                                text: graph.workflow.stepTitles[step.index] || ""
                                textFormat: Text.PlainText
                            }
                            Label {
                                id: stepPhase
                                Layout.fillWidth: true
                                elide: Text.ElideRight
                                color: graph.app.quiet
                                font.pixelSize: 11
                                fontSizeMode: Text.HorizontalFit
                                minimumPixelSize: 9
                                text: graph.app.label(step.row.phase)
                            }
                        }
                    }
                    MouseArea {
                        id: drag
                        anchors.fill: parent
                        hoverEnabled: true
                        preventStealing: true
                        ToolTip.visible: containsMouse && !pressed && (stepTitle.truncated || stepPhase.truncated || graph.factor < 0.85)
                        ToolTip.delay: 450
                        ToolTip.text: stepTitle.text + " · " + stepPhase.text
                        cursorShape: !step.addressable ? Qt.PointingHandCursor : pressed ? Qt.ClosedHandCursor : Qt.OpenHandCursor
                        property point offset
                        property bool wasSelected
                        onPressed: mouse => {
                            graph.forceActiveFocus();
                            wasSelected = graph.workflow.current === step.index;
                            if (!graph.workflow.choose(step.index)) {
                                mouse.accepted = false;
                                return;
                            }
                            offset = Qt.point(mouse.x, mouse.y);
                        }
                        onPositionChanged: mouse => {
                            if (!pressed || !step.addressable) return;
                            // Freeze scale and centering until an explicit fit or arrange.
                            graph.zoom = graph.factor;
                            graph.pinned = Qt.point(drawing.x, drawing.y);
                            graph.fixedOrigin = true;
                            const at = mapToItem(drawing, mouse.x, mouse.y);
                            graph.workflow.motion = {key:step.row.id,
                                point:[Math.round(at.x - offset.x), Math.round(at.y - offset.y)]};
                        }
                        onCanceled: graph.workflow.motion = null
                        onReleased: {
                            if (!graph.workflow.motion && wasSelected)
                                graph.workflow.choose(-1);
                            graph.workflow.finishMove();
                        }
                    }
                    AbstractButton {
                        x: parent.width - 16
                        y: -8
                        width: 23
                        height: 23
                        visible: step.selected && !graph.workflow.motion && !graph.preview
                        Accessible.name: graph.app.t("Remove step","Удалить шаг")
                        onClicked: graph.workflow.removeCurrent()
                        background: Glass { radius: 12 }
                        Glyph { anchors.centerIn: parent; width: 13; height: 13; symbol: "delete"; tone: graph.app.critical }
                    }
                    Rectangle {
                        x: 60; y: 48; width: 16; height: 16; radius: 8
                        color: graph.app.group
                        border.color: step.addressable ? graph.app.quiet : graph.app.caution
                        Glyph {
                            anchors.centerIn: parent; width: 11; height: 11
                            symbol: step.addressable ? "plus" : "failed"
                            tone: step.addressable ? graph.app.ink : graph.app.caution
                        }
                        MouseArea {
                            anchors.fill: parent
                            preventStealing: true
                            hoverEnabled: true
                            cursorShape: step.addressable ? Qt.CrossCursor : Qt.PointingHandCursor
                            ToolTip.visible: containsMouse && !pressed
                            ToolTip.text: step.addressable ? graph.app.t("Drag to the next step","Перетащите на следующий шаг")
                                : graph.app.t("Set a unique step ID first", "Сначала укажите уникальный ID шага")
                            onPressed: mouse => { mouse.accepted = graph.workflow.choose(step.index); }
                            onPositionChanged: mouse => {
                                if (pressed && step.addressable)
                                    graph.preview = {from:step.index, to:mapToItem(drawing, mouse.x, mouse.y)};
                            }
                            onCanceled: graph.preview = null
                            onReleased: mouse => {
                                graph.preview = null;
                                if (!step.addressable) return;
                                const p = mapToItem(drawing, mouse.x, mouse.y);
                                const target = graph.points.findIndex(q => p.x >= q[0] && p.x <= q[0] + 136 && p.y >= q[1] && p.y <= q[1] + 56);
                                if (target >= 0 && target !== step.index) {
                                    if (!graph.workflow.indices.has(graph.nodes[target].id))
                                        graph.app.notify(graph.app.t("Set a unique step ID first", "Сначала укажите уникальный ID шага"));
                                    else if (graph.workflow.canLink(step.index, target))
                                        graph.workflow.link(step.index, target);
                                    else
                                        graph.app.notify(graph.app.t("Duplicate or circular dependency", "Повторная или циклическая зависимость"));
                                }
                            }
                        }
                    }
                }
            }
        }
        Repeater {
            // Show removal handles only for links touching the selected step.
            model: graph.workflow.current < 0 || graph.workflow.motion || graph.preview || graph.factor < 0.5 ? []
                : graph.edges.filter(edge => edge.from === graph.workflow.current || edge.to === graph.workflow.current)
            delegate: AbstractButton {
                id: unlink
                required property var modelData
                x: drawing.x + modelData.handle[0] * graph.factor - width / 2
                y: drawing.y + modelData.handle[1] * graph.factor - height / 2
                width: 20; height: 20
                objectName: "unlink-" + modelData.from + "-" + modelData.to
                Accessible.name: graph.app.t("Remove dependency", "Убрать зависимость")
                onClicked: {
                    const from = modelData.from, to = modelData.to;
                    if (!graph.workflow.choose(to)) return;
                    const id = graph.nodes[from].id;
                    graph.workflow.update("requires", graph.nodes[to].requires.filter(k => k !== id));
                }
                background: Glass { radius: 10 }
                Glyph { anchors.centerIn: parent; width: 13; height: 13; symbol: "close"; tone: unlink.hovered ? graph.app.critical : graph.app.quiet }
            }
        }
        // Paint just the viewport, including for large imported coordinates.
        Canvas {
            x: viewport.contentX
            y: viewport.contentY
            z: -1
            width: viewport.width
            height: viewport.height
            property var edges: graph.edges
            property int selection: graph.workflow.current
            property var preview: graph.preview
            property color ink: graph.app.quiet
            property real dx: drawing.x - x
            property real dy: drawing.y - y
            property real factor: graph.factor
            onDxChanged: requestPaint()
            onDyChanged: requestPaint()
            onEdgesChanged: requestPaint()
            onSelectionChanged: requestPaint()
            onPreviewChanged: requestPaint()
            onInkChanged: requestPaint()
            onFactorChanged: requestPaint()
            onPaint: {
                const c = getContext("2d");
                c.reset();
                c.translate(dx,dy);
                c.scale(factor,factor);
                c.lineWidth = 1.6;
                c.strokeStyle = Qt.alpha(ink, 0.8);
                function link(a, x, y) {
                    const startX = a[0] + 68, startY = a[1] + 56;
                    const h = Math.max(24, Math.abs(y - startY) * 0.5);
                    c.beginPath();
                    c.moveTo(startX, startY);
                    c.bezierCurveTo(startX,startY + h,x,y - h,x,y - 2);
                    c.stroke();
                    c.beginPath();
                    c.moveTo(x - 4, y - 7);
                    c.lineTo(x, y - 2);
                    c.lineTo(x + 4, y - 7);
                    c.stroke();
                }
                for (const edge of edges) {
                    c.save();
                    if (edge.horizontal)
                        c.setTransform(0, factor, factor, 0, dx, dy);
                    const active = edge.from === selection || edge.to === selection;
                    c.strokeStyle = active ? graph.app.accent : Qt.alpha(ink, 0.8);
                    c.lineWidth = (active ? 2 : 1.4) / Math.max(0.35, factor);
                    c.beginPath();
                    c.moveTo(edge.x, edge.start);
                    if (edge.lane === null) {
                        c.bezierCurveTo(edge.x, edge.mid, edge.tip, edge.mid, edge.tip, edge.end);
                    } else {
                        const bend = edge.sign * Math.min(38, Math.abs(edge.end - edge.start) / 3);
                        c.bezierCurveTo(edge.x, edge.start + bend * 0.7, edge.lane, edge.start + bend * 0.3,
                                        edge.lane, edge.start + bend);
                        c.lineTo(edge.lane, edge.end - bend);
                        c.bezierCurveTo(edge.lane, edge.end - bend * 0.3, edge.tip, edge.end - bend * 0.7,
                                        edge.tip, edge.end);
                    }
                    const size = Math.max(5 / Math.max(0.35, factor), 6);
                    c.moveTo(edge.tip - size * 0.6, edge.end - size * edge.sign);
                    c.lineTo(edge.tip, edge.end);
                    c.lineTo(edge.tip + size * 0.6, edge.end - size * edge.sign);
                    c.stroke();
                    c.restore();
                }
                if (preview && graph.points[preview.from])
                    link(graph.points[preview.from], preview.to.x, preview.to.y);
            }
        }
    }
    Label {
        anchors.centerIn: parent
        visible: !graph.nodes.length
        text: graph.app.t("Add a step to begin", "Добавьте шаг, чтобы начать")
        color: graph.app.quiet
    }
    Glass {
        visible: graph.nodes.length > 0
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: 14
        height: 40
        width: controls.implicitWidth + 8
        radius: 20
        Row {
            id: controls
            anchors.centerIn: parent
            spacing: 4
            ActionButton {
                text: graph.app.t("Zoom out", "Уменьшить")
                symbol: "minus"; iconOnly: true
                enabled: graph.factor > graph.minimumZoom
                onClicked: graph.zoomTo(graph.factor - 0.15)
            }
            ActionButton {
                objectName: "resetZoom"
                compact: true
                text: (graph.factor < 0.01 ? "<1" : Math.round(graph.factor * 100)) + "%"
                onClicked: graph.zoomTo(1)
            }
            ActionButton {
                text: graph.app.t("Zoom in", "Увеличить")
                symbol: "plus"; iconOnly: true
                enabled: graph.factor < 2
                onClicked: graph.zoomTo(graph.factor + 0.15)
            }
            ActionButton {
                objectName: "fitWorkflow"
                text: graph.app.t("Fit workflow","Вписать в окно")
                symbol: "fit"; iconOnly: true
                onClicked: graph.resetView(Qt.binding(() => graph.fit))
            }
            ActionButton {
                text: graph.app.t("Arrange top to bottom", "Расположить сверху вниз")
                symbol: "down"; iconOnly: true
                enabled: graph.workflow.editor.validID
                onClicked: graph.arrange()
            }
        }
    }
}
