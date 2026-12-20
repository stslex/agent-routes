pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C
import QtQuick.Layouts
import QtQuick.Shapes
import "WorkflowGeometry.js" as Geometry

ColumnLayout {
    id: board
    required property var view
    required property string language
    required property var tint

    spacing: 6
    property bool horizontal: false
    property bool pendingFit: false
    property point camera: Qt.point(0, 0)
    property string moving: ""
    property point position
    property point pointer
    property bool wiring: false
    // The editor replaces the whole document for each character. Compare only
    // geometry inputs so text and model changes never rebuild edge delegates.
    readonly property string topology: JSON.stringify({
        nodes: view.nodes.map(n => ({id: n.id, requires: n.requires})),
        layout: view.document.layout
    })
    readonly property var scene: {
        const data = JSON.parse(topology)
        return Geometry.layout(data.nodes, data.layout, horizontal)
    }
    readonly property string selectedKey: view.nodes[view.selected]?.id || ""
    onSelectedKeyChanged: {
        if (!selectedKey || !area || !area.visible) return
        const p = scene.positions[selectedKey], z = view.zoom
        if (!p) return
        const x = camera.x + p[0] * z, y = camera.y + p[1] * z
        if (x + Geometry.cardWidth * z <= 0 || y + Geometry.cardHeight * z <= 0
                || x >= area.width || y >= area.height) {
            camera = Qt.point(area.width / 2 - (p[0] + Geometry.cardWidth / 2) * z,
                              area.height / 2 - (p[1] + Geometry.cardHeight / 2) * z)
        }
    }
    readonly property real fitScale: scene.bounds.width > 0
        ? Math.min(1, area.width / scene.bounds.width, area.height / scene.bounds.height) : 1

    function tr(en, ru) { return language === "ru" ? ru : en }
    function countLabel(count) {
        if (language === "en") return count === 1 ? "1 agent" : count + " agents"
        const last = count % 10, tens = count % 100
        const noun = tens >= 11 && tens <= 14 ? "агентов"
            : last === 1 ? "агент" : last >= 2 && last <= 4 ? "агента" : "агентов"
        return count + " " + noun
    }
    function candidateLabel(count) {
        if (language === "en") return count === 1 ? "1 candidate" : count + " candidates"
        const last = count % 10, tens = count % 100
        const noun = tens >= 11 && tens <= 14 ? "кандидатов"
            : last === 1 ? "кандидат" : last >= 2 && last <= 4 ? "кандидата" : "кандидатов"
        return count + " " + noun
    }
    function optionalLabel() { return tr("Optional", "Необязательно") }
    function zoomAt(requested, at, world) {
        const old = view.zoom
        const next = Math.min(3, Math.max(Math.min(.04, fitScale || .04), requested))
        const anchor = world || Qt.point((at.x - camera.x) / old, (at.y - camera.y) / old)
        view.zoom = next
        camera = Qt.point(at.x - anchor.x * next, at.y - anchor.y * next)
    }
    function zoomBy(factor) {
        zoomAt(view.zoom * factor, Qt.point(area.width / 2, area.height / 2))
    }
    function fit() {
        if (area.width <= 0 || area.height <= 0) {
            pendingFit = true
            return
        }
        pendingFit = false
        const bounds = scene.bounds, scale = fitScale
        view.zoom = scale
        camera = Qt.point((area.width - bounds.width * scale) / 2 - bounds.x * scale,
            (area.height - bounds.height * scale) / 2 - bounds.y * scale)
    }
    // Open large graphs at a readable scale near the selected task. Explicit Fit
    // always gives a complete overview, even for a hundred steps.
    function showSelection() {
        fit()
        if (view.zoom >= .85 || !selectedKey || pendingFit) return
        const p = scene.positions[selectedKey], bounds = scene.bounds
        if (!p) return
        const z = .85
        function origin(size, start, span, center) {
            if (span * z <= size) return (size - span * z) / 2 - start * z
            return Math.min(-start * z, Math.max(size - (start + span) * z, size / 2 - center * z))
        }
        view.zoom = z
        camera = Qt.point(origin(area.width, bounds.x, bounds.width, p[0] + Geometry.cardWidth / 2),
                          origin(area.height, bounds.y, bounds.height, p[1] + Geometry.cardHeight / 2))
    }
    function arrange() {
        const d = view.copy()
        d.layout = {}
        view.edit(d)
        fit()
    }
    function cancelLink() {
        wiring = false
        view.source = ""
        view.replacing = ""
    }
    function connectAt(p) {
        const hit = Math.max(12, 9 / view.zoom)
        let nearest = hit * hit, destination = ""
        for (let i = view.nodes.length - 1; i >= 0; --i) {
            const key = view.nodes[i].id, port = scene.ports[key]
            const x = horizontal ? port.input : port.x
            const y = horizontal ? port.x : port.input
            const distance = (x - p.x) ** 2 + (y - p.y) ** 2
            // Equal distances follow paint order: selected, then later cards.
            if (distance < nearest || (distance === nearest && (!destination || key === selectedKey))) {
                destination = key
                nearest = distance
            }
        }
        if (destination) view.link(view.source, destination, view.replacing)
    }
    function wirePreview() {
        const port = scene.ports[view.source]
        if (!wiring || !port) return []
        const start = horizontal ? Qt.point(port.output, port.x) : Qt.point(port.x, port.output)
        const end = horizontal ? Qt.point(port.output + Geometry.stub, port.x)
            : Qt.point(port.x, port.output + Geometry.stub)
        return [start, end, pointer]
    }

    component Port: Item {
        id: port
        required property var nodeItem
        required property bool output
        readonly property bool armed: output ? board.view.source === nodeItem.key
            : !!board.view.source && board.view.source !== nodeItem.key
        width: 24
        height: 24
        x: (board.horizontal ? nodeItem.inset + (output ? Geometry.cardWidth : 0)
            : nodeItem.inset + Geometry.cardWidth / 2) - width / 2
        y: (board.horizontal ? nodeItem.inset + Geometry.cardHeight / 2
            : nodeItem.inset + (output ? Geometry.cardHeight : 0)) - height / 2
        objectName: (output ? "workflow-out-" : "workflow-in-") + nodeItem.key
        activeFocusOnTab: true
        Accessible.role: Accessible.Button
        Accessible.name: (output ? board.tr("Output", "Выход") : board.tr("Input", "Вход"))
            + " · " + nodeItem.key
        Accessible.onPressAction: activate()
        Keys.onReturnPressed: activate()
        Keys.onSpacePressed: activate()
        function activate() {
            if (output) {
                if (board.view.source !== nodeItem.key) board.view.replacing = ""
                board.view.source = nodeItem.key
            } else if (board.view.source) {
                board.view.link(board.view.source, nodeItem.key, board.view.replacing)
            } else {
                board.view.select(nodeItem.index)
            }
        }

        Rectangle {
            anchors.centerIn: parent
            width: 13
            height: 13
            radius: width / 2
            color: port.output ? Skin.accent : Skin.paper
            border.color: port.armed || port.activeFocus || wireMouse.containsMouse
                ? Skin.accent : Skin.quiet
            border.width: port.armed || port.activeFocus || wireMouse.containsMouse ? 2 : 1
            Rectangle {
                anchors.centerIn: parent
                width: 4
                height: 4
                radius: 2
                color: port.output ? Skin.contrast : Skin.accent
            }
        }
        MouseArea {
            id: wireMouse
            property point origin
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.CrossCursor
            onPressed: m => {
                if (!port.output) return
                port.activate()
                origin = mapToItem(area, m.x, m.y)
                board.pointer = mapToItem(plane, m.x, m.y)
                board.wiring = true
            }
            onPositionChanged: m => {
                if (pressed && port.output && board.wiring)
                    board.pointer = mapToItem(plane, m.x, m.y)
            }
            onCanceled: if (port.output) board.wiring = false
            onReleased: m => {
                if (!port.output || !board.wiring) return
                board.wiring = false
                const release = mapToItem(area, m.x, m.y)
                if (Math.hypot(release.x - origin.x, release.y - origin.y) >= 4)
                    board.connectAt(mapToItem(plane, m.x, m.y))
            }
            onClicked: if (!port.output) port.activate()
        }
    }

    Flow {
        Layout.fillWidth: true
        Layout.preferredWidth: 1
        spacing: 6

        Button {
            text: board.tr("+ Node", "+ Узел")
            objectName: "workflow-add"
            primary: true
            onClicked: board.view.addNode()
        }
        Row {
            spacing: 4
            Button {
                text: board.width < 700 ? "↶" : hint
                hint: board.tr("Undo", "Отменить")
                Accessible.name: hint
                enabled: board.view.past.length > 0
                onClicked: board.view.undo()
            }
            Button {
                text: board.width < 700 ? "↷" : hint
                hint: board.tr("Redo", "Повторить")
                Accessible.name: hint
                enabled: board.view.future.length > 0
                onClicked: board.view.redo()
            }
        }
        Select {
            objectName: "workflow-direction"
            width: board.language === "ru" ? 148 : 121
            model: [board.tr("Vertical", "Вертикально"), board.tr("Horizontal", "Горизонтально")]
            currentIndex: board.horizontal ? 1 : 0
            Accessible.name: board.tr("Layout direction", "Направление схемы")
            onActivated: index => {
                board.horizontal = index === 1
                board.fit()
            }
        }
        Button {
            objectName: "workflow-arrange"
            text: board.tr("Arrange", "Упорядочить")
            hint: board.tr("Arrange by dependency level and clear manual positions",
                "Расположить по уровням зависимостей и сбросить позиции узлов")
            onClicked: board.arrange()
        }
        Row {
            spacing: 4
            Button {
                text: "−"
                hint: board.tr("Zoom out", "Уменьшить масштаб")
                Accessible.name: hint
                onClicked: board.zoomBy(1 / 1.2)
            }
            Type {
                width: 43
                height: 31
                horizontalAlignment: Text.AlignHCenter
                text: Math.round(board.view.zoom * 100) + "%"
                Accessible.name: board.tr("Zoom ", "Масштаб ") + text
                mono: true
                color: Skin.quiet
            }
            Button {
                text: "+"
                hint: board.tr("Zoom in", "Увеличить масштаб")
                Accessible.name: hint
                onClicked: board.zoomBy(1.2)
            }
            Button {
                objectName: "workflow-fit"
                text: board.tr("Fit", "Вместить")
                hint: board.tr("Fit the workflow in view", "Показать всю схему")
                onClicked: board.fit()
            }
        }
    }

    Rectangle {
        id: area
        objectName: "workflow-viewport"
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.minimumHeight: 75
        radius: 11
        color: Skin.rail
        clip: true
        onWidthChanged: if (board.pendingFit) Qt.callLater(board.fit)
        onHeightChanged: if (board.pendingFit) Qt.callLater(board.fit)

        Canvas {
            id: grid
            anchors.fill: parent
            readonly property point offset: board.camera
            readonly property real zoom: board.view.zoom
            readonly property color ink: Skin.alpha(Skin.ink, Skin.dark ? .18 : .15)
            onWidthChanged: requestPaint()
            onHeightChanged: requestPaint()
            onOffsetChanged: requestPaint()
            onZoomChanged: requestPaint()
            onInkChanged: requestPaint()
            onPaint: {
                const ctx = getContext("2d")
                ctx.clearRect(0, 0, width, height)
                let step = 28 * zoom
                if (step <= 0) return
                while (step < 17) step *= 2
                ctx.beginPath()
                for (let x = (offset.x % step + step) % step; x < width; x += step) {
                    for (let y = (offset.y % step + step) % step; y < height; y += step)
                        ctx.rect(Math.round(x), Math.round(y), 1.3, 1.3)
                }
                ctx.fillStyle = ink
                ctx.fill()
            }
        }

        MouseArea {
            id: backdrop
            anchors.fill: parent
            acceptedButtons: Qt.LeftButton | Qt.MiddleButton
            cursorShape: pressed ? Qt.ClosedHandCursor : Qt.OpenHandCursor
            property point origin
            property point startCamera
            onPressed: m => {
                origin = Qt.point(m.x, m.y)
                startCamera = board.camera
            }
            onPositionChanged: m => {
                if (pressed && !pinch.active)
                    board.camera = Qt.point(startCamera.x + m.x - origin.x, startCamera.y + m.y - origin.y)
            }
        }

        PinchHandler {
            id: pinch
            target: null
            acceptedDevices: PointerDevice.TouchScreen | PointerDevice.TouchPad
            property point world
            property real startZoom
            function updateCamera() {
                if (active) board.zoomAt(startZoom * activeScale, centroid.position, world)
            }
            onActiveChanged: if (active) {
                startZoom = board.view.zoom
                world = Qt.point((centroid.position.x - board.camera.x) / startZoom,
                    (centroid.position.y - board.camera.y) / startZoom)
            }
            onScaleChanged: updateCamera()
            onTranslationChanged: updateCamera()
        }

        Type {
            anchors.centerIn: parent
            width: Math.max(0, parent.width - 30)
            visible: !board.view.nodes.length
            text: board.tr("Add a node to start the workflow", "Добавьте первый узел")
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap
            color: Skin.quiet
        }

        Item {
            id: plane
            x: board.camera.x
            y: board.camera.y
            width: (area.width - Math.min(0, x)) / board.view.zoom
            height: (area.height - Math.min(0, y)) / board.view.zoom
            scale: board.view.zoom
            transformOrigin: Item.TopLeft

            Repeater {
                model: board.scene.links
                delegate: Shape {
                    id: wireShape
                    required property var modelData
                    readonly property bool incident: modelData.from === board.selectedKey
                        || modelData.to === board.selectedKey
                    readonly property bool replacing: modelData.from === board.view.source
                        && modelData.to === board.view.replacing
                    readonly property var route: board.moving
                        && (modelData.from === board.moving || modelData.to === board.moving)
                        ? Geometry.movingShape(modelData, board.scene, board.moving, board.position)
                        : modelData.shape
                    readonly property color ink: incident ? Skin.accent : Qt.tint(Skin.rail, Skin.alpha(Skin.ink, .51))
                    opacity: replacing ? .42 : 1
                    z: incident ? 1 : 0
                    ShapePath {
                        strokeColor: wireShape.ink
                        strokeWidth: wireShape.incident ? 2.5 : 1.5
                        strokeStyle: wireShape.replacing ? ShapePath.DashLine : ShapePath.SolidLine
                        joinStyle: ShapePath.RoundJoin
                        capStyle: ShapePath.RoundCap
                        fillColor: "transparent"
                        PathPolyline { path: wireShape.route.points }
                    }
                    ShapePath {
                        strokeColor: wireShape.ink
                        strokeWidth: wireShape.incident ? 2.5 : 1.5
                        joinStyle: ShapePath.RoundJoin
                        capStyle: ShapePath.RoundCap
                        fillColor: "transparent"
                        PathPolyline { path: wireShape.route.arrow }
                    }
                }
            }

            Shape {
                z: 2
                visible: board.wiring
                ShapePath {
                    strokeColor: Skin.accent
                    strokeWidth: 2
                    strokeStyle: ShapePath.DashLine
                    fillColor: "transparent"
                    PathPolyline { path: board.wirePreview() }
                }
            }

            Repeater {
                model: board.view.nodes.length
                delegate: Item {
                    id: tile
                    required property int index
                    readonly property var modelData: board.view.nodes[index] || {id: "", phase: ""}
                    readonly property string key: modelData.id
                    readonly property int inset: 14
                    readonly property var saved: board.scene.positions[key] || [0, 0]
                    readonly property bool selected: board.view.selected === index
                    readonly property var integrations: Array.from(new Set(modelData.alternatives || []))
                    readonly property var owners: modelData.owners || []
                    readonly property bool team: modelData.phase === "review" && owners.includes("route")
                    readonly property int options: integrations.length + Number(owners.includes("native"))
                    readonly property string agents: !owners.includes("route") && !options ? ""
                        : team ? board.candidateLabel(options) : board.countLabel(options)
                    readonly property string outcome: modelData.outcome
                        || board.tr("Describe the result", "Опишите результат")
                    readonly property string pin: Object.values(modelData.models || {}).join(" / ")
                    readonly property string pinDetails: Object.entries(modelData.models || {})
                        .map(entry => entry[0] + " · " + entry[1]).join(", ")
                    width: Geometry.cardWidth + 2 * inset
                    height: Geometry.cardHeight + 2 * inset
                    x: (board.moving === key ? board.position.x : saved[0]) - inset
                    y: (board.moving === key ? board.position.y : saved[1]) - inset
                    z: board.moving === key ? 5 : selected ? 4 : 3

                    Rectangle {
                        id: card
                        objectName: "workflow-node-" + tile.key
                        x: tile.inset
                        y: tile.inset
                        width: Geometry.cardWidth
                        height: Geometry.cardHeight
                        radius: 10
                        color: Skin.paper
                        border.color: tile.modelData.optional ? "transparent"
                            : tile.selected || activeFocus ? Skin.accent : Skin.alpha(Skin.ink, .21)
                        border.width: tile.selected || activeFocus ? 2 : 1

                        activeFocusOnTab: true
                        Accessible.role: Accessible.Button
                        Accessible.name: tile.key
                        Accessible.description: [tile.outcome, Skin.label(tile.modelData.phase),
                            tile.owners.map(key => Skin.label(key)).join(", "),
                            tile.modelData.optional ? board.optionalLabel() : "",
                            tile.agents,
                            tile.integrations.join(", "), tile.pinDetails].filter(Boolean).join(" · ")
                        Accessible.onPressAction: board.view.select(tile.index)
                        Keys.onReturnPressed: board.view.select(tile.index)
                        Keys.onSpacePressed: board.view.select(tile.index)

                        Shape {
                            anchors.fill: parent
                            visible: !!tile.modelData.optional
                            ShapePath {
                                strokeColor: tile.selected || card.activeFocus ? Skin.accent : Skin.muted
                                strokeWidth: tile.selected || card.activeFocus ? 2 : 1
                                strokeStyle: ShapePath.DashLine
                                dashPattern: [3, 2]
                                fillColor: "transparent"
                                PathSvg {
                                    path: "M10 1 H206 Q215 1 215 10 V98 Q215 107 206 107 H10 Q1 107 1 98 V10 Q1 1 10 1 Z"
                                }
                            }
                        }

                        Item {
                            anchors.fill: parent
                            anchors.leftMargin: 13
                            anchors.rightMargin: 13
                            clip: true

                            RowLayout {
                                anchors.left: parent.left
                                anchors.right: parent.right
                                y: 9
                                height: 18
                                spacing: 5
                                Type {
                                    Layout.fillWidth: true
                                    text: tile.key
                                    font.pixelSize: 15
                                    font.weight: Font.DemiBold
                                    showFull: true
                                }
                                Type {
                                    visible: !!tile.modelData.optional
                                    text: board.optionalLabel()
                                    color: Skin.quiet
                                    font.pixelSize: 10
                                }
                            }
                            Type {
                                y: 29
                                width: parent.width
                                text: tile.outcome
                                color: tile.modelData.outcome ? Skin.ink : Skin.quiet
                                font.pixelSize: 12
                                wrapMode: Text.Wrap
                                maximumLineCount: 2
                                showFull: true
                            }
                            RowLayout {
                                y: 59
                                height: 15
                                width: parent.width
                                spacing: 6
                                Type {
                                    Layout.fillWidth: true
                                    text: Skin.label(tile.modelData.phase)
                                    color: Skin.quiet
                                    font.pixelSize: 11
                                    showFull: true
                                }
                                Type {
                                    Layout.maximumWidth: 112
                                    objectName: "workflow-agents-" + tile.key
                                    text: tile.agents
                                    color: Skin.quiet
                                    font.pixelSize: 11
                                    showFull: true
                                    Accessible.description: board.tr("Eligible agents", "Доступные исполнители")
                                }
                            }
                            Row {
                                id: ownerMarks
                                y: tile.pin ? 76 : 80
                                spacing: 6
                                Repeater {
                                    model: tile.owners
                                    delegate: Type {
                                        required property string modelData
                                        text: Skin.label(modelData)
                                        color: board.tint(modelData)
                                        font.pixelSize: 11
                                        font.weight: Font.DemiBold
                                    }
                                }
                            }
                            Type {
                                x: integrationMarks.x + integrationMarks.width + 5
                                y: ownerMarks.y
                                width: Math.max(0, parent.width - x)
                                text: tile.integrations.length === 1 ? tile.integrations[0] : ""
                                visible: !!text && width > 30
                                font.pixelSize: 11
                                color: Skin.quiet
                                showFull: true
                            }
                            Row {
                                id: integrationMarks
                                readonly property int capacity: Math.max(0,
                                    Math.floor((parent.width - x + spacing) / (7 + spacing)))
                                x: ownerMarks.width + (ownerMarks.width ? 8 : 0)
                                y: ownerMarks.y + 3
                                spacing: 4
                                Repeater {
                                    model: tile.integrations.slice(0, integrationMarks.capacity)
                                    delegate: Rectangle {
                                        required property string modelData
                                        width: 7
                                        height: 7
                                        radius: 3.5
                                        color: board.tint("target:" + modelData)
                                    }
                                }
                                HoverHandler { id: integrationsHover }
                                C.ToolTip.visible: integrationsHover.hovered && tile.integrations.length > 0
                                C.ToolTip.text: tile.integrations.join(", ")
                                C.ToolTip.delay: 450
                            }
                            Type {
                                y: 91
                                width: parent.width
                                visible: !!tile.pin
                                text: board.tr("Pinned", "Закреплено") + " · " + tile.pin
                                elide: Text.ElideMiddle
                                mono: true
                                font.pixelSize: 10
                                color: Skin.quiet
                                showFull: true
                                Accessible.name: board.tr("Pinned models", "Закреплённые модели")
                                    + " · " + tile.pinDetails
                            }
                        }

                        MouseArea {
                            id: drag
                            anchors.fill: parent
                            cursorShape: board.moving === tile.key ? Qt.ClosedHandCursor : Qt.OpenHandCursor
                            property point origin
                            property point offset
                            onPressed: m => {
                                origin = mapToItem(area, m.x, m.y)
                                offset = Qt.point(m.x, m.y)
                                card.forceActiveFocus(Qt.MouseFocusReason)
                                board.view.select(tile.index)
                            }
                            onPositionChanged: m => {
                                if (!pressed || pinch.active) return
                                const at = mapToItem(area, m.x, m.y)
                                if (board.moving !== tile.key && Math.hypot(at.x - origin.x, at.y - origin.y) < 4)
                                    return
                                const p = mapToItem(plane, m.x, m.y)
                                board.position = Qt.point(Math.min(Geometry.maxCoordinate, Math.max(0, p.x - offset.x)),
                                    Math.min(Geometry.maxCoordinate, Math.max(0, p.y - offset.y)))
                                board.moving = tile.key
                            }
                            onCanceled: if (board.moving === tile.key) board.moving = ""
                            onReleased: {
                                if (board.moving !== tile.key) return
                                const p = [Math.round(board.position.x), Math.round(board.position.y)]
                                board.moving = ""
                                if (!pinch.active && (p[0] !== tile.saved[0] || p[1] !== tile.saved[1])) {
                                    const d = board.view.copy()
                                    d.layout[tile.key] = p
                                    board.view.edit(d)
                                }
                            }
                        }
                    }

                    Port { nodeItem: tile; output: false }
                    Port { nodeItem: tile; output: true }
                }
            }
        }

        Rectangle {
            anchors.fill: parent
            radius: area.radius
            color: "transparent"
            border.color: Skin.hair
        }

        MouseArea {
            anchors.fill: parent
            acceptedButtons: Qt.NoButton
            onWheel: event => {
                const pixels = event.pixelDelta.x || event.pixelDelta.y
                if (event.modifiers & Qt.ControlModifier) {
                    const delta = event.angleDelta.y || event.pixelDelta.y * 3
                    board.zoomAt(board.view.zoom * Math.pow(1.2, delta / 120),
                        Qt.point(event.x, event.y))
                } else {
                    const d = pixels ? event.pixelDelta : event.angleDelta
                    const factor = pixels ? 1 : 1 / 3
                    board.camera = Qt.point(board.camera.x + d.x * factor, board.camera.y + d.y * factor)
                }
                event.accepted = true
            }
        }
    }

    RowLayout {
        Layout.fillWidth: true
        Type {
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Layout.preferredHeight: 25
            color: Skin.quiet
            font.pixelSize: 11
            showFull: true
            text: board.view.source
                ? board.tr("Choose an input for %1", "Выберите вход для узла %1").replace("%1", board.view.source)
                : board.tr("Drag to pan · Ctrl + scroll to zoom · Drag between ports to connect",
                    "Тяните за фон · Ctrl + прокрутка для масштаба · Соединяйте порты")
        }
        Button {
            text: board.tr("Cancel", "Отмена")
            implicitHeight: 25
            visible: !!board.view.source
            plain: true
            onClicked: board.cancelLink()
        }
    }
}
