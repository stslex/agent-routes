import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

import "GraphLayout.js" as Graph
import "Draft.js" as Draft

Item {
    id: flow
    required property var app
    required property var editor
    readonly property var graph: editor.draft?.graph || ({
            nodes: [],
            workflows: []
        })
    readonly property var nodes: graph.nodes || []
    property int current: -1
    onNodesChanged: if (current >= nodes.length) current = -1
    onCurrentChanged: if (inspector.contentItem) inspector.contentItem.contentY = 0
    readonly property var node: nodes[current] || ({})
    readonly property var policy: app.teamPolicies[editor.original || editor.key]
    readonly property bool delegated: Array.isArray(policy) && (!!node.routes?.length || !!node.participants?.length)
    readonly property var indices: Graph.uniqueIndices(nodes)
    readonly property var stepTitles: nodes.map((n, i) => indices.has(n.id) ? n.id
        : (i + 1) + " · " + (n.id || app.t("Missing ID", "Нет ID")))
    // Keep delegates alive while a field is edited or a checkbox is toggled.
    readonly property string dependencyIDs: JSON.stringify([...new Set(
        nodes.map(n => n.id).filter(k => k !== node.id).concat(node.requires || []))])
    readonly property string routeIDs: JSON.stringify([...new Set(
        Object.keys(app.cfg.routes).concat(node.routes || []))])
    readonly property var blocked: Graph.descendants(nodes, node.id)
    readonly property var cycles: JSON.parse(dependencyIDs).filter(id =>
        blocked.has(id) && !(node.requires || []).includes(id))
    readonly property bool multi: graph.kind === "multi"
    readonly property bool limitsValid: graphLimits.valid
    readonly property var allowedWorkflows: multi ? Object.keys(app.cfg.workflows).filter(k =>
        k !== editor.original && k !== editor.key && app.cfg.workflows[k].graph.kind === "workflow" && !app.cfg.workflows[k].variants?.length) : []
    // Keep the Repeater model (and keyboard focus) until the ordered IDs change.
    readonly property string workflowChoiceIds: JSON.stringify(
        multi ? [...new Set(allowedWorkflows.concat(graph.workflows || []))] : [])
    readonly property var workflowChoices: JSON.parse(workflowChoiceIds)
    readonly property var layouts: editor.draft?.layout || ({})
    readonly property var positions: Graph.positions(nodes, layouts)
    function portableLayout() { return Graph.portableLayout(nodes, layouts, positions); }
    property var motion: null
    function choose(index) {
        if (!commitID())
            return false;
        current = index;
        return true;
    }
    function canLink(source, target) {
        const row = nodes[target];
        return !!row && !!nodes[source] && indices.has(nodes[source].id) && indices.has(row.id)
            && !(row.requires || []).includes(nodes[source].id)
            && !(target === current ? blocked : Graph.descendants(nodes, row.id)).has(nodes[source].id);
    }
    function link(source, target) {
        if (!commitID() || !canLink(source, target)) return;
        current = target;
        update("requires", (node.requires || []).concat([nodes[source].id]));
    }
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
        if (edited.legacy_native && (edited.lead || edited.routes?.length || edited.participants?.length))
            edited.legacy_native = false;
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
        const key = nodes[i]?.id;
        if (motion && motion.key === key)
            return motion.point;
        return positions[i] || [17,12];
    }
    function finishMove() {
        if (!motion)
            return;
        const move = motion;
        motion = null;
        const index = nodes.findIndex(n => n.id === move.key);
        if (index >= 0 && (pos(index)[0] !== move.point[0] || pos(index)[1] !== move.point[1]))
            editor.change("layout", Object.assign(Graph.serialize(nodes, positions), {[move.key]: move.point}));
    }
    function add() {
        if (nodes.length >= 100 || !commitID())
            return;
        let n = nodes.length + 1;
        while (nodes.some(row => row.id === "step-" + n))
            n++;
        const next = Graph.serialize(nodes, positions);
        const point = [17,12];
        while (!Graph.fits(point, positions)) point[1] += 86;
        next["step-" + n] = point;
        const rows = nodes.concat([
            {
                id: "step-" + n,
                phase: "investigate",
                participants: [],
                routes: [],
                requires: [],
                independent: true
            }
        ]);
        editor.changeFields({graph: Object.assign({}, graph, {nodes:rows}), layout:next});
        current = nodes.length - 1;
    }
    function commitID() {
        if (!editor.rename)
            return true;
        if (!editor.validID)
            return false;
        return renameStep(editor.rename.index, editor.rename.text);
    }
    function removeCurrent() {
        if (!nodes[current]) return;
        editor.rename = null;
        renameStep(current, null);
        current = -1;
    }
    function renameStep(index, id) {
        if (!nodes[index])
            return false;
        const old = nodes[index].id;
        editor.rename = null;
        const rows = nodes.map(n => Object.assign({}, n));
        if (id === null)
            rows.splice(index, 1);
        else
            rows[index].id = id;
        // An imported draft may repeat an ID. References and the stored
        // position still belong to the remaining owner of the old key.
        const layout = Object.assign({}, layouts);
        if (!rows.some(n => n.id === old)) {
            for (const n of rows) {
                n.requires = (n.requires || []).map(k => k === old ? id : k).filter(k => k !== null);
                if (n.reviews === old)
                    n.reviews = id;
            }
            delete layout[old];
            if (id !== null && layouts[old])
                layout[id] = layouts[old];
        }
        editor.changeFields({
            graph: Object.assign({}, graph, {
                nodes: rows
            }),
            layout: layout
        });
        return true;
    }
    function normalizedGraph() {
        return Object.assign({}, graph, {
            nodes: nodes.map(n => {
                let copy = Object.assign({}, n);
                if (n.participants?.length)
                    copy.participants = Draft.participants(n.participants);
                for (let k of ["reads", "writes"])
                    if (copy[k])
                        copy[k] = Draft.paths(copy[k]);
                return copy;
            })
        });
    }
    function keepVariant(value) {
        editor.rename = null;
        editor.changeFields({graph: value, variants: []});
        current = -1;
    }
    component Paths: ColumnLayout {
        id: paths
        required property string field
        required property string title
        readonly property var values: flow.node[field] || []
        Layout.fillWidth: true
        RowLayout {
            Label { text: paths.title; Layout.fillWidth: true; wrapMode: Text.Wrap }
            ActionButton {
                text: flow.app.t("Add path", "Добавить путь")
                objectName: "add-" + paths.field
                iconOnly: true
                symbol: "plus"
                onClicked: {
                    flow.update(paths.field, paths.values.concat([Draft.edit(null, "")]));
                    rows.itemAt(rows.count - 1)?.input.forceActiveFocus();
                }
            }
        }
        Repeater {
            id: rows
            model: paths.values.length
            delegate: RowLayout {
                id: pathRow
                required property int index
                property alias input: input
                Field {
                    id: input
                    objectName: paths.field + "-" + pathRow.index
                    Layout.fillWidth: true
                    Layout.minimumWidth: 1
                    Accessible.name: paths.title + " " + (pathRow.index + 1)
                    text: Draft.text(paths.values[pathRow.index])
                    placeholderText: "src"
                    onTextEdited: {
                        const next = paths.values.slice();
                        next[pathRow.index] = Draft.edit(next[pathRow.index], text);
                        flow.update(paths.field, next);
                    }
                }
                ActionButton {
                    text: flow.app.t("Remove path", "Убрать путь")
                    iconOnly: true
                    destructive: true
                    symbol: "minus"
                    onClicked: flow.update(paths.field, paths.values.filter((_, i) => i !== pathRow.index))
                }
            }
        }
    }
    component StepText: TextArea {
        id: field
        required property string title
        Layout.fillWidth: true
        Layout.minimumWidth: 1
        Accessible.name: title
        wrapMode: TextEdit.Wrap
        selectByMouse: true
        padding: 5
        topPadding: caption.implicitHeight + 10
        implicitHeight: Math.max(20, contentHeight) + topPadding + bottomPadding
        onCursorRectangleChanged: if (activeFocus) Qt.callLater(revealCursor)
        onActiveFocusChanged: if (activeFocus) Qt.callLater(revealCursor)
        function revealCursor() {
            if (!activeFocus || !visible) return;
            const viewport = inspector.contentItem;
            const top = mapToItem(inspector, 0, cursorRectangle.y).y;
            const bottom = top + cursorRectangle.height;
            const shift = Math.min(0, top - 8) + Math.max(0, bottom + 8 - viewport.height);
            if (shift)
                viewport.contentY = Math.max(0, Math.min(viewport.contentHeight - viewport.height, viewport.contentY + shift));
        }
        background: Rectangle {
            radius: 8
            color: field.activeFocus || field.hovered || !field.text ? field.palette.base : "transparent"
            border.color: field.activeFocus ? field.palette.mid : "transparent"
        }
        Label {
            id: caption
            x: 5; y: 5
            font.pixelSize: 12
            color: field.palette.mid
            text: field.title
        }
    }
    Divider { id: divider; preferred: 360; minimum: 308; maximum: 400; remaining: 350 }
    Rectangle {
        width: divider.x
        height: parent.height
        color: Qt.alpha(app.ink, 0.022)
    }
    RowLayout {
        x: 14
        height: 52
        width: divider.x - 28
        Glyph {
            visible: flow.multi
            symbol: "settings"
            implicitWidth: 16; implicitHeight: 16
        }
        Label {
            visible: flow.multi
            font.weight: Font.DemiBold
            text: app.t("Set settings","Параметры набора")
        }
        Choice {
            id: selector
            objectName: "stepSelector"
            Layout.fillWidth: true
            visible: !flow.multi
            model: [app.t("Workflow settings","Параметры сценария")].concat(flow.stepTitles)
            selectedIndex: flow.current + 1
            onActivated: {
                if (!flow.choose(currentIndex - 1))
                    restoreSelection();
            }
        }
        ActionButton {
            visible: flow.current >= 0
            text: app.t("Workflow settings","Параметры сценария")
            symbol: "settings"; iconOnly: true
            onClicked: flow.choose(-1)
        }
    }
    Rectangle { width: parent.width; height: 1; y: 52; color: app.line }
    ScrollView {
        id: inspector
        objectName: "stepInspector"
        y: 53
        height: flow.height - y - 10
        width: divider.x
        contentWidth: availableWidth
        clip: true
        ColumnLayout {
            x: 14
            width: Math.max(1, inspector.availableWidth - 28)
            spacing: 12
            Item { implicitHeight: 2 }
            ColumnLayout {
                visible: flow.current < 0
                Layout.fillWidth: true
                spacing: 12
                EntryFields { editor: flow.editor }
                FormGroup {
                    StepText {
                        title: app.t("Description","Описание")
                        text: flow.graph.description || ""
                        onTextEdited: flow.put("description", text)
                    }
                    Toggle {
                        text: app.t("Install command", "Установить команду")
                        checked: !!editor.draft?.installed
                        onClicked: editor.change("installed", checked)
                    }
                }
                Label { text: app.t("Limits","Ограничения"); font.weight: Font.DemiBold }
                Limits { id: graphLimits; app: flow.app; document: flow.graph; onEdited: (key, value) => flow.put(key, value) }
                Repeater {
                    model: editor.draft?.variants || []
                    delegate: RowLayout {
                        id: variant
                        required property int index
                        required property var modelData
                        ActionButton {
                            text: app.t("Variant", "Вариант") + " " + (variant.index + 1)
                            compact: true; symbol: "log"
                            onClicked: app.showText(text, JSON.stringify(variant.modelData, null, 2))
                        }
                        ActionButton {
                            text: app.t("Choose", "Выбрать")
                            compact: true; symbol: "check"
                            onClicked: flow.keepVariant(variant.modelData)
                        }
                    }
                }
            }
            ColumnLayout {
                visible: flow.current >= 0 && flow.current < flow.nodes.length
                Layout.fillWidth: true
                spacing: 12
                FormGroup {
                    RowLayout {
                        Label { text: "ID" }
                        Field {
                            inlineValue: true
                            Layout.fillWidth: true
                            Layout.minimumWidth: 1
                            objectName: "stepID"
                            text: editor.rename?.index === flow.current ? editor.rename.text : flow.node.id || ""
                            onTextEdited: editor.rename = text === flow.node.id ? null : {index: flow.current, source: flow.node.id, text: text}
                            onAccepted: flow.commitID()
                            onActiveFocusChanged: if (!activeFocus) flow.commitID()
                        }
                    }
                    Label {
                        visible: !editor.validID || (!editor.rename && !flow.indices.has(flow.node.id))
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        color: app.caution
                        text: app.t("Use a unique ID starting with a–z, then a–z, 0–9 or -, up to 40 characters.",
                                    "Укажите уникальный ID до 40 символов. Начните с a–z, далее допустимы a–z, 0–9 и дефис.")
                    }
                    RowLayout {
                        Label { text: app.t("Phase","Этап") }
                        Choice {
                            inlineValue: true
                            Layout.fillWidth: true
                            model: flow.phases.map(k => app.label(k))
                            selectedIndex: flow.phases.indexOf(flow.node.phase)
                            onActivated: flow.update("phase", flow.phases[currentIndex])
                        }
                    }
                    Label {
                        Layout.fillWidth: true
                        color: app.quiet
                        font.pixelSize: 12
                        wrapMode: Text.Wrap
                        text: flow.node.phase === "implement"
                            ? app.t("Participants prepare changes in separate copies. The lead reviews and applies them.",
                                    "Участники готовят правки в отдельных копиях. Ведущий проверяет и применяет их.")
                            : flow.node.phase === "review"
                            ? app.t("Check the result against the acceptance criteria. Add a dependency to select a step for review.",
                                    "Сверьте результат с критериями приёмки. Добавьте зависимость, чтобы выбрать шаг для ревью.")
                            : app.t("Participants inspect the selected files and report their findings.",
                                    "Участники изучают выбранные файлы и сообщают результаты.")
                    }
                    StepText {
                        objectName: "stepOutcome"
                        title: app.t("Expected result", "Результат")
                        text: flow.node.outcome || ""
                        onTextEdited: flow.update("outcome", text)
                    }
                    StepText {
                        objectName: "stepAcceptance"
                        title: app.t("Acceptance criteria", "Критерии приёмки")
                        text: flow.node.acceptance || ""
                        onTextEdited: flow.update("acceptance", text)
                    }
                    Toggle {
                        visible: flow.node.phase === "review"
                        text: app.t("Independent review", "Независимая проверка")
                        checked: flow.node.independent !== false
                        onClicked: flow.update("independent", checked)
                    }
                }
                Label {
                    visible: after.visible
                    text: app.t("Run after", "Запустить после")
                    font.weight: Font.DemiBold
                }
                FormGroup {
                    id: after
                    spacing: 5
                    inset: 10
                    visible: flow.nodes.length > 1 || !!flow.node.requires?.length
                    Repeater {
                        model: JSON.parse(flow.dependencyIDs)
                        delegate: AbstractButton {
                            id: dependency
                            required property string modelData
                            objectName: "requires-" + modelData
                            readonly property bool included: (flow.node.requires || []).includes(modelData)
                            readonly property bool missing: modelData === flow.node.id || !flow.indices.has(modelData) || !flow.indices.has(flow.node.id)
                            readonly property bool cycle: flow.blocked.has(modelData)
                            Layout.fillWidth: true
                            implicitHeight: 36
                            horizontalPadding: 10
                            text: (modelData || app.t("Missing ID", "Нет ID")) + (missing ? app.t(" · Invalid reference"," · Ошибочная ссылка")
                                : cycle ? app.t(" · Circular dependency", " · Циклическая зависимость") : "")
                            visible: included || !cycle
                            checkable: true
                            checked: included
                            enabled: included || (!missing && !cycle)
                            Accessible.role: Accessible.CheckBox
                            Accessible.name: text
                            onClicked: flow.update("requires", checked ? (flow.node.requires || []).concat([modelData]) : flow.node.requires.filter(k => k !== modelData))
                            background: Glass {
                                visible: selected || dependency.hovered || dependency.visualFocus
                                selected: dependency.included
                                edge: dependency.visualFocus ? app.ink : app.line
                            }
                            contentItem: RowLayout {
                                spacing: 9
                                Glyph {
                                    implicitWidth: 16; implicitHeight: 16
                                    symbol: dependency.included ? "completed" : "plus"
                                    tone: dependency.included ? app.ink : app.quiet
                                }
                                Label {
                                    Layout.fillWidth: true
                                    text: dependency.text
                                    textFormat: Text.PlainText
                                    elide: Text.ElideMiddle
                                    color: dependency.missing || dependency.cycle ? app.caution : app.ink
                                }
                                Glyph {
                                    implicitWidth: 14; implicitHeight: 14
                                    visible: dependency.included
                                    symbol: "close"
                                    tone: app.quiet
                                }
                            }
                        }
                    }
                    ActionButton {
                        id: showCycles
                        objectName: "showCycles"
                        visible: flow.cycles.length > 0
                        compact: true
                        checkable: true
                        symbol: checked ? "down" : "right"
                        text: app.t("Would create a cycle", "Создадут цикл") + " · " + flow.cycles.length
                    }
                    Label {
                        visible: showCycles.visible && showCycles.checked
                        Layout.fillWidth: true
                        color: app.quiet
                        font.pixelSize: 12
                        wrapMode: Text.Wrap
                        textFormat: Text.PlainText
                        text: app.t("These steps already depend on this step, directly or indirectly.",
                                    "Эти шаги уже зависят от текущего напрямую или через другие шаги.") + "\n" + flow.cycles.join("\n")
                    }
                    Label {
                        visible: reviewInput.visible
                        text: app.t("Review input", "Шаг для проверки")
                    }
                    Choice {
                        id: reviewInput
                        visible: flow.node.phase === "review" && !!flow.node.requires?.length
                        Layout.fillWidth: true
                        model: [app.t("None", "Нет")].concat(flow.node.requires || [])
                        selectedIndex: flow.node.reviews ? model.indexOf(flow.node.reviews) : 0
                        onActivated: flow.update("reviews", currentIndex ? currentText : null)
                    }
                }
                Label { text: app.t("Lead and routes","Ведущий и маршруты"); font.weight: Font.DemiBold }
                FormGroup {
                    Label {
                        visible: !!flow.node.legacy_native && !flow.node.lead && !flow.node.routes?.length && !flow.node.participants?.length
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        color: app.caution
                        text: app.t("Legacy native step · assign an executor", "Старый шаг native · назначьте исполнителя")
                    }
                    Label {
                        visible: flow.delegated
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        text: app.t("Assign this step to the team. The lead needs your approval to take over.",
                                    "Шаг выполняет команда. Перехват ведущим требует вашего согласия.")
                    }
                    Toggle {
                        visible: !flow.delegated || (flow.node.phase !== "review" && flow.policy.includes(flow.node.id))
                        text: flow.delegated ? app.t("Allow skipping with a reason", "Разрешить пропуск с объяснением")
                                             : app.t("Lead in chat","Ведущий в чате")
                        checked: !!flow.node.lead
                        onClicked: flow.update("lead", checked)
                    }
                    Repeater {
                        model: JSON.parse(flow.routeIDs)
                        delegate: Toggle {
                            required property string modelData
                            readonly property bool included: (flow.node.routes || []).includes(modelData)
                            readonly property bool available: !!app.cfg.routes[modelData]?.enabled
                            text: "$" + modelData + (available ? "" : app.t(" · Unavailable", " · Недоступен"))
                            checked: included
                            enabled: included || available
                            onClicked: flow.update("routes", checked ? (flow.node.routes || []).concat([modelData]) : flow.node.routes.filter(k => k !== modelData))
                        }
                    }
                }
                Participants {
                    app: flow.app
                    rows: flow.node.participants || []
                    phase: flow.node.phase || ""
                    onEdited: result => flow.update("participants", result)
                }
                Label { text: app.t("Files","Файлы"); font.weight: Font.DemiBold }
                FormGroup {
                    Toggle {
                        objectName: "projectWithDiff"
                        text: app.t("Require project and full diff", "Весь проект и полный diff")
                        checked: !!flow.node.project_with_diff
                        enabled: checked || !(flow.node.reads || []).length
                        onClicked: flow.update("project_with_diff", checked)
                    }
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        color: app.quiet
                        font.pixelSize: 12
                        visible: !!flow.node.project_with_diff || !!flow.node.reads?.length
                        text: flow.node.project_with_diff
                            ? app.t("Each worker needs a filtered project copy and diff. Its provider may receive their contents. Edit permissions are separate.",
                                    "Каждому исполнителю нужны отфильтрованная копия проекта и diff. Их содержимое может получить провайдер. Права на правки задаются отдельно.")
                            : app.t("Remove the read paths to select the whole project.", "Для доступа ко всему проекту уберите пути чтения.")
                    }
                    Paths {
                        visible: !flow.node.project_with_diff
                        field: "reads"
                        title: app.t("Files to read", "Доступно для чтения")
                    }
                    Toggle {
                        visible: flow.node.phase === "implement"
                        text: app.t("Lead chooses patch paths", "Ведущий выбирает пути патча")
                        checked: !!flow.node.host_paths
                        onClicked: flow.update("host_paths", checked)
                    }
                    Paths {
                        visible: flow.node.phase === "implement" && !flow.node.host_paths
                        field: "writes"
                        title: app.t("Allowed changes", "Где разрешены правки")
                    }
                    Label {
                        visible: flow.node.phase === "implement" && !flow.node.host_paths
                            && !!(flow.node.routes?.length || flow.node.participants?.length)
                            && !(flow.node.writes || []).some(path => Draft.text(path).trim())
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        color: app.caution
                        text: app.t("Add a path or let the lead choose.", "Добавьте путь или поручите выбор ведущему.")
                    }
                    Label {
                        Layout.fillWidth: true
                        wrapMode: Text.Wrap
                        color: app.quiet
                        font.pixelSize: 12
                        text: app.t("Enter one project-relative path per field, without wildcards or a trailing slash.",
                                    "По одному пути от корня проекта в каждом поле, без масок и / в конце.")
                    }
                }
                ActionButton {
                    text: app.t("Remove step","Удалить шаг")
                    symbol: "delete"; destructive: true
                    onClicked: flow.removeCurrent()
                }
            }
            Item { implicitHeight: 6 }
        }
    }
    RowLayout {
        id: tools
        x: divider.x + 14
        width: flow.width - x - 14
        height: 52
        spacing: 8
        Label {
            Layout.fillWidth: true
            elide: Text.ElideRight
            font.weight: Font.DemiBold
            text: flow.multi ? app.t("Available workflows","Доступные сценарии") : app.t("Steps","Шаги") + "  " + flow.nodes.length
        }
        ActionButton {
            text: app.t("Validate", "Проверить")
            symbol: "completed"
            iconOnly: tools.width < 395
            enabled: editor.validID && flow.limitsValid
            onClicked: if (flow.commitID()) app.call("check", {graph: flow.normalizedGraph()})
        }
        ActionButton {
            visible: !flow.multi
            symbol: "plus"
            text: app.t("Add step", "Добавить шаг")
            enabled: editor.validID && flow.nodes.length < 100
            onClicked: flow.add()
        }
    }
    GraphCanvas {
        visible: !flow.multi
        workflow: flow
        x: divider.x + 1
        y: 53
        width: parent.width - x
        height: parent.height - y - 4
    }
    ScrollView {
        id: setView
        visible: flow.multi
        x: divider.x + 1; y: 53
        width: parent.width - x; height: parent.height - y - 8
        contentWidth: availableWidth
        clip: true
        ColumnLayout {
            x: 18
            width: Math.max(1, setView.availableWidth - 36)
            spacing: 12
            Item { implicitHeight: 6 }
            Label {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                color: app.quiet
                text: app.t("The lead can switch workflows, resume an unfinished step, or start a new pass as results come in.",
                            "Ведущий может менять сценарии, возвращаться к незавершённым шагам и запускать сценарий повторно.")
            }
            Label {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                font.weight: Font.DemiBold
                text: flow.allowedWorkflows.length ? app.t("Selected", "Выбрано") + "  "
                    + (flow.graph.workflows || []).filter(k => flow.allowedWorkflows.includes(k)).length + " / " + flow.allowedWorkflows.length
                    : app.t("No available workflows", "Нет доступных сценариев")
            }
            Repeater {
                model: flow.workflowChoices
                delegate: AbstractButton {
                    id: option
                    required property string modelData
                    readonly property bool available: flow.allowedWorkflows.includes(modelData)
                    readonly property var entry: app.cfg.workflows[modelData]
                    readonly property string commandLabel: flow.editor.descriptor(modelData, entry || {}).subtitle
                    readonly property string description: available ? (entry?.graph?.description || "")
                        : app.t("Unavailable · click to remove", "Недоступен · нажмите, чтобы убрать")
                    objectName: "workflow-" + modelData
                    Layout.fillWidth: true
                    implicitHeight: contentItem.implicitHeight + 26
                    padding: 13
                    text: entry?.name || modelData
                    checkable: true
                    Accessible.role: Accessible.CheckBox
                    Accessible.description: description
                    checked: (flow.graph.workflows || []).includes(modelData)
                    onClicked: flow.put("workflows", checked ? (flow.graph.workflows || []).concat([modelData]) : (flow.graph.workflows || []).filter(k => k !== modelData))
                    background: Glass {
                        radius: 16
                        selected: option.checked
                        tint: Qt.alpha(app.ink, option.hovered ? 0.06 : 0)
                        edge: option.visualFocus ? app.accent : Qt.alpha(app.ink, selected ? 0.32 : 0.12)
                    }
                    contentItem: RowLayout {
                        spacing: 12
                        Mark { symbol: "workflow" }
                        ColumnLayout {
                            spacing: 4
                            Layout.fillWidth: true
                            Label {
                                Layout.fillWidth: true
                                text: option.text
                                textFormat: Text.PlainText
                                font.pixelSize: 14
                                font.weight: Font.DemiBold
                                elide: Text.ElideRight
                            }
                            Label {
                                Layout.fillWidth: true
                                visible: !!text
                                text: option.description
                                textFormat: Text.PlainText
                                color: option.available ? app.quiet : app.caution
                                wrapMode: Text.Wrap
                                maximumLineCount: 3
                                elide: Text.ElideRight
                            }
                            Label {
                                Layout.fillWidth: true
                                font.pixelSize: 12
                                textFormat: Text.PlainText
                                elide: Text.ElideMiddle
                                color: app.quiet
                                text: option.commandLabel + (option.available
                                    ? app.t("   Steps · ", "   Шаги · ") + (option.entry?.graph?.nodes?.length || 0) : "")
                            }
                        }
                        Rectangle {
                            implicitWidth: 22; implicitHeight: 22
                            radius: 11
                            border.color: option.checked ? app.accent : app.quiet
                            color: option.checked ? app.accent : "transparent"
                            Glyph {
                                anchors.centerIn: parent
                                visible: option.checked
                                width: 15; height: 15
                                tone: app.surface
                                symbol: "check"
                            }
                        }
                    }
                }
            }
        }
    }
}
