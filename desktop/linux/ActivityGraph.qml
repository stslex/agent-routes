import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import "GraphLayout.js" as Graph

Rectangle {
    id: graph
    required property var app
    required property var entry
    required property var steps
    required property var run
    signal picked(string runID)
    readonly property var nodes: entry?.graph?.nodes || []
    readonly property var points: Graph.positions(nodes, entry?.layout || {})
    readonly property var indices: Graph.uniqueIndices(nodes)
    readonly property var edges: points.length === nodes.length ? Graph.connections(nodes, points, indices) : []
    readonly property var runs: {
        const byId = new Map(steps.map(r => [r.run_id, r]));
        // The latest batch may have accepted the original run after a retry.
        return new Map(steps.map(r => [r.step, byId.get(r.accepted_run) || r]));
    }
    readonly property real minX: points.length ? Math.min(...points.map(p => p[0])) : 0
    readonly property real minY: points.length ? Math.min(...points.map(p => p[1])) : 0
    readonly property real spanX: Math.max(136, ...points.map(p => p[0] - minX + 136))
    readonly property real spanY: Math.max(56, ...points.map(p => p[1] - minY + 56))
    readonly property real factor: Math.max(0.85, Math.min(1, (width - 72) / spanX, 298 / spanY))
    readonly property real insetX: Math.max(36, (width - spanX * factor) / 2) - minX * factor
    readonly property real insetY: 18 - minY * factor
    readonly property string selection: run.run_id || ""
    implicitHeight: Math.min(334, spanY * factor + 36)
    color: Qt.alpha(app.ink, 0.028)
    border.color: Qt.alpha(app.ink, 0.07)
    radius: 17
    function reveal() {
        const pos = points[indices.get(run.step)];
        if (!pos) return;
        const x = insetX + pos[0] * factor, y = insetY + pos[1] * factor;
        if (x < viewport.contentX || x + 136 * factor > viewport.contentX + width)
            viewport.contentX = Math.max(0, Math.min(viewport.contentWidth - width, x + 68 * factor - width / 2));
        if (y < viewport.contentY || y + 56 * factor > viewport.contentY + height)
            viewport.contentY = Math.max(0, Math.min(viewport.contentHeight - height, y + 28 * factor - height / 2));
    }
    onSelectionChanged: Qt.callLater(graph.reveal)
    onVisibleChanged: if (visible) Qt.callLater(graph.reveal)
    onWidthChanged: Qt.callLater(graph.reveal)
    Flickable {
        id: viewport
        anchors.fill: parent
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        contentWidth: Math.max(width, graph.spanX * graph.factor + 72)
        contentHeight: Math.max(height, graph.spanY * graph.factor + 36)
        ScrollBar.horizontal: ScrollBar {}
        ScrollBar.vertical: ScrollBar {}
        Canvas {
            x: viewport.contentX
            y: viewport.contentY
            width: viewport.width
            height: viewport.height
            property real dx: graph.insetX - x
            property real dy: graph.insetY - y
            property real factor: graph.factor
            property var edges: graph.edges
            property color ink: graph.app.quiet
            property int selected: graph.indices.get(graph.run.step) ?? -1
            onDxChanged: requestPaint()
            onDyChanged: requestPaint()
            onFactorChanged: requestPaint()
            onEdgesChanged: requestPaint()
            onSelectedChanged: requestPaint()
            onInkChanged: requestPaint()
            onPaint: {
                const c = getContext("2d");
                c.reset();
                c.translate(dx, dy);
                c.scale(factor, factor);
                Graph.drawEdges(c, edges, selected, graph.app.teal, ink, factor, dx, dy);
            }
        }
        Repeater {
            model: graph.nodes.length
            delegate: AbstractButton {
                id: card
                required property int index
                readonly property string key: graph.nodes[index]?.id || ""
                readonly property var row: graph.runs.get(key)
                readonly property bool chosen: key === graph.run.step
                readonly property var point: graph.points[index] || [0, 0]
                readonly property color tone: row ? graph.app.toneFor(row.state) : graph.app.quiet
                objectName: "activityNode-" + key
                x: graph.insetX + point[0] * graph.factor
                y: graph.insetY + point[1] * graph.factor
                transformOrigin: Item.TopLeft
                scale: graph.factor
                width: 136
                height: 56
                enabled: !!row
                onClicked: graph.picked(row.run_id)
                Accessible.name: key + " " + statusLabel.text
                Accessible.selected: chosen
                ToolTip.visible: hovered && title.truncated
                ToolTip.text: key
                background: Glass {
                    selected: card.chosen
                    edge: card.visualFocus || card.chosen ? graph.app.ink
                        : card.hovered || card.row?.state === "running" ? card.tone : graph.app.line
                    border.width: card.chosen ? 2 : 1
                    tint: Qt.alpha(card.tone, card.row?.state === "running" ? 0.15 : 0.03)
                }
                contentItem: RowLayout {
                    spacing: 6
                    Mark {
                        Layout.leftMargin: 8
                        implicitWidth: 26
                        symbol: card.row?.state || graph.nodes[card.index]?.phase || ""
                        tone: card.tone
                    }
                    ColumnLayout {
                        Layout.rightMargin: 7
                        spacing: 2
                        Label {
                            id: title
                            Layout.fillWidth: true
                            font.pixelSize: 12
                            font.weight: Font.DemiBold
                            text: card.key
                            elide: Text.ElideRight
                            textFormat: Text.PlainText
                        }
                        Label {
                            id: statusLabel
                            Layout.fillWidth: true
                            font.pixelSize: 11
                            color: card.tone
                            elide: Text.ElideRight
                            text: card.row ? graph.app.label(card.row.state) : graph.app.t("Not started", "Нет запуска")
                        }
                    }
                }
            }
        }
    }
}
