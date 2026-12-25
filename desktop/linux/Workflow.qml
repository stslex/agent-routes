import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id: flow
    required property var app
    required property var editor
    readonly property var graph: editor.draft?.graph || ({
            nodes: [],
            workflows: []
        })
    readonly property var nodes: graph.nodes || []
    property int current: 0
    onNodesChanged: if (current >= nodes.length)
        current = 0
    readonly property var node: nodes[current] || ({})
    readonly property bool multi: graph.kind === "multi"
    readonly property var layouts: editor.draft?.layout || ({})
    readonly property var phases: ["investigate", "implement", "review"]
    function put(k, v) {
        editor.change("graph", Object.assign({}, graph, {
            [k]: v
        }));
    }
    function update(k, v) {
        if (!nodes[current])
            return;
        let rows = nodes.slice();
        rows[current] = Object.assign({}, node, {
            [k]: v
        });
        let edited = rows[current];
        if (edited.phase !== "implement") {
            edited.writes = [];
            edited.host_paths = false;
        } else if (edited.host_paths)
            edited.writes = [];
        if (edited.reviews && (edited.phase !== "review" || !(edited.requires || []).includes(edited.reviews)))
            edited.reviews = null;
        put("nodes", rows);
    }
    function pos(i) {
        return layouts[nodes[i]?.id] || [18 + i % 3 * 165, 15 + Math.floor(i / 3) * 85];
    }
    function add() {
        let n = nodes.length + 1;
        while (nodes.some(row => row.id === "step-" + n))
            n++;
        put("nodes", nodes.concat([
            {
                id: "step-" + n,
                phase: "investigate",
                participants: [],
                routes: [],
                requires: [],
                independent: true
            }
        ]));
        current = nodes.length - 1;
    }
    function rename(id) {
        if (!nodes[current])
            return;
        let old = node.id;
        if (id !== null && (!id || old === id || nodes.some(n => n.id === id)))
            return;
        let rows = JSON.parse(JSON.stringify(nodes));
        if (id === null)
            rows.splice(current, 1);
        else
            rows[current].id = id;
        for (let n of rows) {
            n.requires = (n.requires || []).map(k => k === old ? id : k).filter(k => k !== null);
            if (n.reviews === old)
                n.reviews = id;
        }
        let layout = Object.assign({}, layouts);
        delete layout[old];
        if (id !== null && layouts[old])
            layout[id] = layouts[old];
        editor.changeFields({
            graph: Object.assign({}, graph, {
                nodes: rows
            }),
            layout: layout
        });
    }
    function split(s) {
        return s.split(",").map(k => k.trim()).filter(Boolean);
    }
    RowLayout {
        ComboBox {
            model: [app.t("Workflow", "Сценарий"), app.t("Multi-workflow", "Набор сценариев")]
            currentIndex: flow.multi ? 1 : 0
            enabled: !flow.nodes.length && !flow.graph.workflows.length
            onActivated: flow.put("kind", currentIndex ? "multi" : "workflow")
        }
        CheckBox {
            text: app.t("Install command", "Команда")
            checked: !!editor.draft?.installed
            onClicked: editor.change("installed", checked)
        }
        Item {
            Layout.fillWidth: true
        }
        ToolButton {
            text: "↶"
            enabled: editor.undo.length > 0
            onClicked: {
                editor.redo = editor.redo.concat([editor.draft]);
                editor.draft = editor.undo[editor.undo.length - 1];
                editor.undo = editor.undo.slice(0, -1);
            }
        }
        ToolButton {
            text: "↷"
            enabled: editor.redo.length > 0
            onClicked: {
                editor.undo = editor.undo.concat([editor.draft]);
                editor.draft = editor.redo[editor.redo.length - 1];
                editor.redo = editor.redo.slice(0, -1);
            }
        }
        Button {
            text: app.t("Check", "Проверить")
            onClicked: app.call("check", {
                graph: flow.graph
            })
        }
    }
    TextField {
        Layout.fillWidth: true
        placeholderText: app.t("Description visible to the lead", "Описание для ведущего")
        text: flow.graph.description || ""
        onTextEdited: flow.put("description", text)
    }
    RowLayout {
        Label {
            text: app.t("Parallel limit", "Параллельно")
        }
        SpinBox {
            from: 0
            to: 100
            value: flow.graph.limit || 0
            onValueModified: flow.put("limit", value || null)
        }
        Label {
            text: app.t("Call limit", "Вызовы")
        }
        SpinBox {
            from: 0
            to: 10000
            value: flow.graph.calls || 0
            onValueModified: flow.put("calls", value || null)
        }
    }
    Repeater {
        model: editor.draft?.variants || []
        delegate: RowLayout {
            required property int index
            required property var modelData
            Button {
                text: app.t("Inspect variant", "Вариант") + " " + (index + 1)
                onClicked: app.showText(text, JSON.stringify(modelData, null, 2))
            }
            Button {
                text: app.t("Keep this one", "Оставить этот")
                onClicked: {
                    editor.change("graph", modelData);
                    editor.change("variants", []);
                }
            }
        }
    }
    Repeater {
        model: flow.multi ? Object.keys(app.cfg.workflows).filter(k => k !== editor.key && app.cfg.workflows[k].graph.kind === "workflow") : []
        delegate: CheckBox {
            required property string modelData
            text: "$" + modelData + " · " + app.cfg.workflows[modelData].name
            checked: flow.graph.workflows.includes(modelData)
            onClicked: flow.put("workflows", checked ? flow.graph.workflows.concat([modelData]) : flow.graph.workflows.filter(k => k !== modelData))
        }
    }
    RowLayout {
        visible: !flow.multi
        Button {
            text: app.t("+ Step", "+ Шаг")
            onClicked: flow.add()
        }
        Button {
            text: app.t("Remove step", "Удалить шаг")
            enabled: !!flow.node.id
            onClicked: {
                flow.rename(null);
                flow.current = 0;
            }
        }
    }
    Flickable {
        id: canvas
        Layout.fillWidth: true
        implicitHeight: 184
        visible: !flow.multi && flow.nodes.length
        clip: true
        contentWidth: Math.max(width, ...flow.nodes.map((n, i) => flow.pos(i)[0] + 230))
        contentHeight: Math.max(height, ...flow.nodes.map((n, i) => flow.pos(i)[1] + 125))
        ScrollBar.horizontal: ScrollBar {}
        ScrollBar.vertical: ScrollBar {}
        Canvas {
            id: wires
            width: canvas.contentWidth
            height: canvas.contentHeight
            property var points: flow.nodes.map((n, i) => [flow.pos(i), n.requires])
            onPointsChanged: requestPaint()
            onPaint: {
                let c = getContext("2d");
                c.reset();
                c.strokeStyle = app.quiet;
                c.lineWidth = 1.6;
                for (let [to, parents] of points)
                    for (let k of parents || []) {
                        let i = flow.nodes.findIndex(n => n.id === k);
                        if (i < 0)
                            continue;
                        let from = flow.pos(i);
                        c.beginPath();
                        c.moveTo(from[0] + 68, from[1] + 28);
                        c.lineTo(to[0] + 68, to[1] + 28);
                        c.stroke();
                    }
            }
        }
        Repeater {
            model: flow.nodes
            delegate: Rectangle {
                id: step
                required property int index
                required property var modelData
                x: flow.pos(index)[0]
                y: flow.pos(index)[1]
                width: 136
                height: 56
                radius: 12
                color: flow.current === index ? app.chosen : app.group
                border.color: flow.current === index ? app.accent : app.line
                Column {
                    anchors.centerIn: parent
                    width: 120
                    Label {
                        width: parent.width
                        elide: Text.ElideRight
                        font.bold: true
                        text: step.modelData.id
                    }
                    Label {
                        color: app.quiet
                        text: step.modelData.phase
                    }
                }
                MouseArea {
                    anchors.fill: parent
                    drag.target: step
                    drag.minimumX: 0
                    drag.minimumY: 0
                    preventStealing: true
                    onPressed: flow.current = step.index
                    onReleased: if (drag.active)
                        editor.change("layout", Object.assign({}, flow.layouts, {
                            [step.modelData.id]: [Math.round(step.x), Math.round(step.y)]
                        }))
                }
            }
        }
    }
    ColumnLayout {
        visible: !!flow.node.id
        RowLayout {
            TextField {
                Layout.fillWidth: true
                text: flow.node.id || ""
                onEditingFinished: flow.rename(text)
            }
            ComboBox {
                model: flow.phases
                currentIndex: model.indexOf(flow.node.phase)
                onActivated: flow.update("phase", currentText)
            }
            CheckBox {
                text: app.t("Lead", "Ведущий")
                checked: !!flow.node.lead
                onClicked: flow.update("lead", checked)
            }
        }
        Label {
            visible: !!flow.node.legacy_native
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            color: app.accent
            text: app.t("Legacy native step · assign an executor", "Старый шаг native · назначьте исполнителя")
        }
        TextField {
            Layout.fillWidth: true
            text: flow.node.outcome || ""
            placeholderText: app.t("Expected result", "Результат")
            onTextEdited: flow.update("outcome", text)
        }
        TextField {
            Layout.fillWidth: true
            text: flow.node.acceptance || ""
            placeholderText: app.t("Acceptance criteria", "Критерии приёмки")
            onTextEdited: flow.update("acceptance", text)
        }
        Flow {
            Layout.fillWidth: true
            spacing: 4
            Repeater {
                model: flow.nodes.map(n => n.id).filter(k => k !== flow.node.id)
                delegate: CheckBox {
                    required property string modelData
                    text: app.t("After ", "После ") + modelData
                    checked: (flow.node.requires || []).includes(modelData)
                    onClicked: flow.update("requires", checked ? (flow.node.requires || []).concat([modelData]) : flow.node.requires.filter(k => k !== modelData))
                }
            }
        }
        Flow {
            Layout.fillWidth: true
            spacing: 4
            Repeater {
                model: Object.keys(app.cfg.routes)
                delegate: CheckBox {
                    required property string modelData
                    text: "$" + modelData
                    checked: (flow.node.routes || []).includes(modelData)
                    onClicked: flow.update("routes", checked ? (flow.node.routes || []).concat([modelData]) : flow.node.routes.filter(k => k !== modelData))
                }
            }
        }
        TextField {
            Layout.fillWidth: true
            text: (flow.node.reads || []).join(", ")
            placeholderText: app.t("Read paths, separated by commas", "Чтение, пути через запятую")
            onEditingFinished: if (text !== (flow.node.reads || []).join(", "))
                flow.update("reads", flow.split(text))
        }
        CheckBox {
            visible: flow.node.phase === "implement"
            text: app.t("Lead chooses patch paths", "Ведущий выбирает пути патча")
            checked: !!flow.node.host_paths
            onClicked: flow.update("host_paths", checked)
        }
        TextField {
            visible: flow.node.phase === "implement" && !flow.node.host_paths
            Layout.fillWidth: true
            text: (flow.node.writes || []).join(", ")
            placeholderText: app.t("Patch paths", "Пути для патча")
            onEditingFinished: if (text !== (flow.node.writes || []).join(", "))
                flow.update("writes", flow.split(text))
        }
        CheckBox {
            visible: flow.node.phase === "review"
            text: app.t("Independent review", "Независимая проверка")
            checked: flow.node.independent !== false
            onClicked: flow.update("independent", checked)
        }
        RowLayout {
            visible: flow.node.phase === "review" && !!flow.node.requires?.length
            Label {
                text: app.t("Review input", "Шаг для проверки")
            }
            ComboBox {
                Layout.fillWidth: true
                model: [app.t("None", "Нет")].concat(flow.node.requires || [])
                currentIndex: flow.node.reviews ? model.indexOf(flow.node.reviews) : 0
                onActivated: flow.update("reviews", currentIndex ? currentText : null)
            }
        }
        Participants {
            Layout.fillWidth: true
            app: flow.app
            rows: flow.node.participants || []
            onEdited: result => flow.update("participants", result)
        }
    }
}
