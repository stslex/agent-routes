import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id: view
    required property var app
    required property string search
    property string selected: ""
    property string selectedRun: ""
    property string leader: ""
    property string status: ""
    function liveState(state) { return state === "running" || state === "queued" || state === "cancelling"; }
    function delegated(r) {
        return (r.workers || []).some(w => !w.lead && liveState(w.state));
    }
    function representative(rows) {
        return rows.find(delegated) || rows[0] || {};
    }
    readonly property var live: app.runs.filter(r => liveState(r.state))
    // Follow assignments from a lead. Once a user opens a live worker, keep
    // its journal selected through completion, even if the lead is still live.
    function selectGroup(row) {
        if (!row.invocation_id) return;
        selected = row.invocation_id;
        selectedRun = delegated(row) ? row.run_id : "";
    }
    function showLive() {
        if (!live.length) return;
        const latest = representative(live);
        app.clearSearch();
        leader = "";
        status = "";
        selectGroup(latest);
        history.positionViewAtIndex(history.currentIndex, ListView.Contain);
        details.contentItem.contentY = 0;
    }
    function lead(r) { return r.host || (r.legacy ? "0.x" : ""); }
    // Replacing a ComboBox model also resets its selection and open popup.
    readonly property string leadNames: JSON.stringify([...new Set(app.runs.map(lead))].filter(Boolean).sort())
    readonly property string stateNames: JSON.stringify([...new Set(app.runs.map(r => r.state))].filter(Boolean).sort())
    readonly property var leads: JSON.parse(leadNames)
    readonly property var states: JSON.parse(stateNames)
    onLeadsChanged: if (leader && !leads.includes(leader)) leader = ""
    onStatesChanged: if (status && !states.includes(status)) status = ""
    readonly property var groups: {
        let map = new Map();
        for (const r of app.runs) {
            const k = r.invocation_id;
            if (!map.has(k))
                map.set(k, []);
            map.get(k).push(r);
        }
        return [...map.values()].filter(rows => (!leader || lead(rows[0]) === leader)
            && (!status || rows.some(r => r.state === status))
            && (!search || rows.some(r => matches(r, search))));
    }
    function matches(r, query) {
        const fields = [title(r), r.workspace, lead(r), r.lead_model, r.workflow, r.workflow_reason,
            r.step, r.skip_reason, r.phase, r.state, app.label(r.state), r.run_id];
        for (const w of r.workers || []) {
            const d = w.recipient || {};
            fields.push(w.name, w.participant_id, w.integration, w.specialization, w.state,
                        d.model, d.effort, d.profile, d.provider, d.funding);
        }
        return fields.some(field => field && field.toLowerCase().includes(query));
    }
    readonly property var active: groups.find(g => g[0].invocation_id === selected) || groups[0] || []
    readonly property var head: representative(active)
    readonly property string invocation: head.invocation_id || ""
    readonly property var run: active.find(r => r.run_id === selectedRun) || head
    readonly property var steps: active.every(r => r.invocation_index > 0)
        ? active.slice().sort((a,b) => a.invocation_index - b.invocation_index) : active.slice().reverse()
    readonly property var passSteps: steps.filter(r => r.workflow === run.workflow &&
        (r.workflow_call_id || "") === (run.workflow_call_id || ""))
    readonly property var diagram: {
        if (!run.workflow || !run.step) return null;
        const entry = run.workflow_graph || app.cfg.workflows?.[run.workflow];
        const nodes = entry?.graph?.nodes || [];
        const check = run.workflow_graph ? [run] : passSteps;
        return nodes.length && check.every(r => nodes.some(n => n.id === r.step && n.phase === r.phase))
            ? entry : null;
    }
    function chooseRun(id) {
        selected = invocation;
        selectedRun = id;
    }
    // Keep delegates (and their mouse grabs) alive across progress updates.
    // A numeric model alone would retarget a held click after a reorder.
    component RunKeys: ListModel {
        required property var keys
        property var order: []
        property bool held: false
        onKeysChanged: sync()
        onHeldChanged: if (!held) Qt.callLater(sync)
        function sync() {
            if (held || (order.length === keys.length && keys.every((key, i) => order[i] === key))) return;
            if (count > keys.length) {
                const keep = new Set(keys);
                for (let i = count - 1; i >= 0; --i)
                    if (!keep.has(get(i).rowKey)) remove(i);
            }
            for (let i = 0; i < keys.length; ++i) {
                if (i < count && get(i).rowKey === keys[i]) continue;
                let found = i + 1;
                while (found < count && get(found).rowKey !== keys[i]) ++found;
                if (found < count)
                    move(found, i, 1);
                else
                    insert(i, {rowKey: keys[i]});
            }
            if (count > keys.length) remove(keys.length, count - keys.length);
            order = keys;
        }
    }
    readonly property var byInvocation: new Map(groups.map(g => [g[0].invocation_id, g]))
    readonly property var byRun: new Map(steps.map(r => [r.run_id, r]))
    function liveWorkers(rows) {
        const names = [];
        for (const row of rows)
            for (const w of row.workers || [])
                if (!w.lead && liveState(w.state))
                    names.push(w.name || w.recipient?.model || w.integration || row.step);
        return names.join(", ");
    }
    function stepLabel(r) {
        return [r.workflow, r.workflow_pass > 1 ? "#" + r.workflow_pass : "", r.step,
            r.attempt > 1 ? "#" + r.attempt : "", app.label(r.state)].filter(Boolean).join(" · ");
    }
    readonly property string stepNames: diagram ? JSON.stringify(steps.map(stepLabel)) : "[]"
    function isReturn(i) {
        const call = steps[i]?.workflow_call_id;
        return i > 1 && !!call && steps[i - 1].workflow_call_id !== call
            && steps.slice(0, i - 1).some(r => r.workflow_call_id === call);
    }
    property var events: []
    property string eventsRun: ""
    property double cursor: 0
    property int journalRequest: 0
    property bool journalBusy: false
    property bool journalAgain: false
    property var pageStarts: [0]
    property int eventCount: 0
    function title(r) {
        return [r.command_id ? "$" + r.command_id : "", r.title || r.step].filter(Boolean).join("  ·  ") || r.run_id || "";
    }
    function eventLabel(event) {
        const t = event.data || {};
        if (t.progress)
            return "#" + event.worker + "  ·  " + app.progressLabel(t.progress);
        const message = ({"result ready": "Результат готов", stopped: "Исполнитель остановлен",
            "lead in current session": "Ведущий в текущем чате",
            "supervisor unavailable": "Процесс управления недоступен",
            "could not persist the worker result.": "Не удалось записать результат исполнителя.",
            "antigravity did not return its model catalog. no prompt was sent.": "Antigravity не вернул список моделей. Задание не отправлено.",
            "could not open the acp session. no prompt was sent.": "Не удалось открыть сеанс ACP. Задание не отправлено.",
            "acp did not confirm the requested model, effort or mode. no prompt was sent.": "Клиент ACP не подтвердил модель, усилие или режим. Задание не отправлено.",
            "the acp request failed after submission. check the provider before retrying.": "Ошибка ACP при выполнении задания. Перед повтором проверьте провайдера.",
            "the acp client finished without a report.": "Клиент ACP завершил работу без отчёта.",
            "antigravity returned neither a report nor file changes.": "Antigravity завершил работу без отчёта и изменений файлов.",
            "antigravity returned a patch without a text report.": "Antigravity вернул патч без текстового отчёта.",
            "the acp client stopped before completing the report.": "Клиент ACP остановился до завершения отчёта.",
            "verify provider, assignment and input scope before retrying.": "Проверьте провайдера, назначение и область чтения перед повтором.",
            "timeout, check provider before retry": "Время истекло. Проверьте провайдера перед повтором."})[(t.message || "").toLowerCase()];
        return ["#" + event.worker, app.label(t.state), app.ru && message || t.message].filter(Boolean).join("  ·  ");
    }
    function refresh() {
        const id = run.run_id || "";
        if (eventsRun !== id) {
            events = [];
            eventsRun = id;
            eventCount = 0;
            cursor = 0;
            pageStarts = [0];
            journalRequest++;
            journalBusy = false;
            journalAgain = false;
        }
        if (visible && id && !run.legacy) {
            // Only a different run invalidates the response in flight.
            if (journalBusy) {
                journalAgain = true;
                return;
            }
            journalBusy = true;
            journalAgain = false;
            app.call("journal-" + (++journalRequest), {action: "events", run_id: id, after: cursor});
        }
    }
    onInvocationChanged: {
        selectedRun = "";
        if (details.contentItem) details.contentItem.contentY = 0;
    }
    // Progress counters can change several times without a journal entry.
    readonly property string journalKey: (run.run_id || "") + "/" +
        (run.event_cursor ?? JSON.stringify(run.workers || []))
    onJournalKeyChanged: refresh()
    onVisibleChanged: refresh()
    Connections {
        target: native
        function onReply(tag, data, message) {
            if (tag !== "journal-" + view.journalRequest)
                return;
            view.journalBusy = false;
            if (message)
                return;
            // The engine serves 200 events per response. Keep only the tail
            // and page offsets so a long run doesn't fill the UI with JSON.
            const batch = data.events;
            const remaining = view.pageStarts.length * 200 - view.eventCount;
            if (batch.length) {
                if (batch.length > remaining)
                    view.pageStarts = view.pageStarts.concat([remaining ? batch[remaining - 1].seq : view.cursor]);
                view.cursor = data.cursor;
                view.eventCount += batch.length;
                view.events = batch.slice(-6).reverse().concat(view.events).slice(0, 6);
            }
            if (batch.length === 200 || view.journalAgain)
                view.refresh();
        }
    }
    Divider { id: divider; preferred: 332; minimum: 232; maximum: 370; remaining: 448 }
    RowLayout {
        x: 12
        width: divider.x - 24
        height: 60
        spacing: 8
        Choice {
            Layout.fillWidth: true
            Layout.preferredWidth: 1
            model: [app.t("All leads", "Ведущий")].concat(view.leads)
            onActivated: view.leader = view.leads[currentIndex - 1] || ""
            selectedIndex: view.leads.indexOf(view.leader) + 1
        }
        Choice {
            Layout.fillWidth: true
            Layout.preferredWidth: 1
            model: [app.t("All states", "Статус")].concat(view.states.map(s => app.label(s)))
            onActivated: view.status = view.states[currentIndex - 1] || ""
            selectedIndex: view.states.indexOf(view.status) + 1
        }
    }
    ListView {
        id: history
        objectName: "activityHistory"
        x: 10
        y: 60
        width: divider.x - 20
        height: view.height - y - 10
        spacing: 4
        clip: true
        model: RunKeys { id: historyRows; keys: view.groups.map(g => g[0].invocation_id) }
        currentIndex: historyRows.order.indexOf(view.invocation)
        keyNavigationEnabled: false
        function selectAt(i) {
            const rows = view.byInvocation.get(historyRows.order[i]);
            if (rows) view.selectGroup(view.representative(rows));
        }
        Keys.onDownPressed: selectAt(currentIndex + 1)
        Keys.onUpPressed: selectAt(currentIndex - 1)
        highlightMoveDuration: app.motion ? 210 : 0
        highlightResizeDuration: 0
        highlight: Glass { selected: true }
        ScrollBar.vertical: ScrollBar {}
        delegate: AbstractButton {
            id: entry
            required property string rowKey
            readonly property var rows: view.byInvocation.get(rowKey) || []
            readonly property var row: view.representative(rows)
            objectName: "history-" + rowKey
            width: ListView.view.width
            height: 82
            onPressedChanged: historyRows.held = pressed
            onClicked: view.selectGroup(row)
            Accessible.name: view.title(row)
            Accessible.selected: entry.ListView.isCurrentItem
            background: Rectangle {
                radius: 13
                color: entry.hovered ? Qt.alpha(app.ink, 0.05) : "transparent"
                border.color: entry.visualFocus ? app.accent : "transparent"
            }
            contentItem: Item {
                Rectangle {
                    x: 12
                    y: 24
                    width: 3
                    height: 34
                    radius: 1.5
                    color: app.toneFor(entry.row.state)
                }
                ColumnLayout {
                    anchors.verticalCenter: parent.verticalCenter
                    x: 26
                    width: parent.width - x - 12
                    spacing: 5
                    Label {
                        Layout.fillWidth: true
                        elide: Text.ElideRight
                        font.weight: Font.DemiBold
                        font.pixelSize: 14
                        textFormat: Text.PlainText
                        text: view.title(entry.row)
                    }
                    Label {
                        Layout.fillWidth: true
                        elide: Text.ElideMiddle
                        textFormat: Text.PlainText
                        text: entry.row.workspace || ""
                        font.pixelSize: 12
                        color: app.quiet
                    }
                    RowLayout {
                        Label {
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                            text: view.liveWorkers(entry.rows) || view.lead(entry.row)
                            textFormat: Text.PlainText
                            color: app.quiet
                            font.pixelSize: 12
                        }
                        StateBadge { app: view.app; status: entry.row.state || "" }
                    }
                }
            }
        }
    }
    Column {
        visible: !view.active.length
        x: divider.x
        width: view.width - x
        anchors.verticalCenter: parent.verticalCenter
        spacing: 12
        Glyph { anchors.horizontalCenter: parent.horizontalCenter; symbol: "running"; tone: app.quiet; width: 46; height: 46 }
        Label {
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            color: app.quiet
            font.pixelSize: 18
            font.weight: Font.DemiBold
            wrapMode: Text.Wrap
            text: app.runs.length ? app.t("No matching runs", "Нет подходящих запусков") : app.t("Start a command in chat", "Запустите команду в чате")
        }
    }
    ScrollView {
        id: details
        visible: view.active.length > 0
        anchors.left: divider.right
        anchors.right: parent.right
        height: view.height
        contentWidth: availableWidth
        clip: true
        ColumnLayout {
            width: Math.max(1, details.availableWidth - 44)
            x: 22
            spacing: 17
            Item { implicitHeight: 5 }
            RowLayout {
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    textFormat: Text.PlainText
                    font.pixelSize: 20
                    font.weight: Font.DemiBold
                    text: view.title(view.head)
                }
                StateBadge { app: view.app; status: view.run.state || ""; pill: true }
            }
            RowLayout {
                spacing: 7
                Glyph { symbol: "folder"; tone: app.quiet; implicitWidth: 15; implicitHeight: 15 }
                Label {
                    objectName: "activityWorkspace"
                    Layout.fillWidth: true
                    elide: Text.ElideMiddle
                    color: app.quiet
                    font.pixelSize: 12
                    textFormat: Text.PlainText
                    text: view.run.workspace || ""
                }
                Label {
                    text: view.run.created ? new Date(view.run.created).toLocaleString(Qt.locale(app.ru ? "ru_RU" : "en_US"), "d MMM  hh:mm") : ""
                    color: app.quiet
                    font.pixelSize: 12
                }
            }
            RowLayout {
                visible: !!view.diagram
                Label {
                    text: view.run.workflow_graph ? app.t("Workflow", "Сценарий") : app.t("Current layout", "Текущая схема")
                    font.weight: Font.DemiBold
                }
                Choice {
                    Layout.fillWidth: true
                    model: JSON.parse(view.stepNames)
                    selectedIndex: view.steps.findIndex(r => r.run_id === view.run.run_id)
                    onActivated: index => view.chooseRun(view.steps[index].run_id)
                    enabled: view.steps.length > 1
                }
            }
            ActivityGraph {
                objectName: "activityGraph"
                Layout.fillWidth: true
                visible: !!view.diagram
                app: view.app
                entry: view.diagram
                run: view.run
                steps: view.passSteps.filter(r => nodes.some(n => n.id === r.step && n.phase === r.phase))
                onPicked: id => view.chooseRun(id)
            }
            ListView {
                id: strip
                Layout.fillWidth: true
                implicitHeight: 58
                orientation: ListView.Horizontal
                visible: !view.diagram && count > 1
                clip: true
                spacing: 22
                model: RunKeys { id: stepRows; keys: view.diagram ? [] : view.steps.map(r => r.run_id) }
                currentIndex: stepRows.order.indexOf(view.run.run_id)
                highlightMoveDuration: 0
                ScrollBar.horizontal: ScrollBar {}
                delegate: AbstractButton {
                    id: step
                    required property int index
                    required property string rowKey
                    readonly property var modelData: view.byRun.get(rowKey) || ({})
                    readonly property bool returning: view.isReturn(index)
                    readonly property bool activeStep: modelData.run_id === view.run.run_id
                    objectName: "runStep-" + index
                    width: stepLabel.implicitWidth + 26
                    height: 49
                    onPressedChanged: stepRows.held = pressed
                    onClicked: if (modelData.run_id) view.chooseRun(rowKey)
                    Accessible.selected: activeStep
                    Glyph {
                        visible: step.index > 0
                        x: -17; y: (parent.height - height) / 2
                        width: 12; height: 12
                        symbol: "right"
                        tone: app.quiet
                    }
                    background: Glass {
                        selected: step.activeStep
                        edge: step.visualFocus ? app.accent : selected ? Qt.alpha(app.ink, 0.42) : app.line
                    }
                    contentItem: Item {
                        Column {
                            id: stepLabel
                            anchors.centerIn: parent
                            spacing: 3
                            Row {
                                spacing: 6
                                Glyph {
                                    width: 14; height: 14
                                    symbol: step.returning ? "undo" : (step.modelData.state || "")
                                    tone: app.toneFor(step.modelData.state)
                                }
                                Label {
                                    text: (step.returning ? app.t("Resume ", "Возврат · ") : "")
                                        + (step.modelData.workflow || app.label(step.modelData.phase))
                                        + (step.modelData.workflow_pass > 1 ? " · " + step.modelData.workflow_pass : "")
                                    font.pixelSize: 12
                                    font.weight: Font.DemiBold
                                }
                            }
                            Label {
                                color: app.quiet
                                font.family: "monospace"
                                font.pixelSize: 11
                                text: (step.modelData.step || "") + (step.modelData.attempt > 1 ? " · #" + step.modelData.attempt : "")
                            }
                        }
                    }
                }
            }
            Label {
                visible: !view.diagram && view.active.length === 1 && (view.run.sequence || []).length > 1
                text: (view.run.sequence || []).join(" → ")
                Layout.fillWidth: true
                wrapMode: Text.Wrap
            }
            RowLayout {
                Label {
                    Layout.fillWidth: true
                    wrapMode: Text.Wrap
                    font.weight: Font.DemiBold
                    text: [view.run.legacy ? "0.x" : "", view.run.workflow, view.run.step, app.label(view.run.phase),
                        view.run.attempt ? "#" + view.run.attempt : ""].filter(Boolean).join("   ·   ")
                }
                ActionButton {
                    objectName: "openLog"
                    property string pressedRun
                    visible: !view.run.legacy && !view.run.skip_reason
                    symbol: "log"
                    compact: true
                    text: app.t("Log", "Журнал")
                    onPressed: pressedRun = view.eventsRun
                    onClicked: if (pressedRun && pressedRun === view.eventsRun) app.openLog()
                }
            }
            Label {
                visible: !!text
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                color: app.quiet
                textFormat: Text.PlainText
                text: view.run.workflow_reason || ""
            }
            Label {
                objectName: "skipReason"
                visible: !!view.run.skip_reason
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                text: app.t("Reason for skipping", "Причина пропуска") + " · " + (view.run.skip_reason || "")
            }
            AgentMap { id: agents; visible: !view.run.skip_reason; Layout.fillWidth: true; app: view.app; run: view.run; compact: !!view.diagram }
            Label {
                readonly property var scope: view.run.read_scope || ({})
                readonly property var paths: (scope.files || []).concat(scope.full_snapshot ? [app.t("Filtered snapshot", "Отфильтрованный снимок")] : [], scope.diff ? ["diff"] : [])
                visible: !!view.run.read_scope
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                font.pixelSize: 12
                textFormat: Text.PlainText
                text: app.t("Read", "Чтение") + " · " + (paths.join(", ") || app.t("No files", "Без файлов"))
            }
            Label {
                text: app.t("Latest events", "Последние события")
                font.weight: Font.DemiBold
                visible: view.events.length > 0
            }
            Repeater {
                model: view.events
                delegate: Label {
                    required property var modelData
                    Layout.fillWidth: true
                    color: app.quiet
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    text: view.eventLabel(modelData)
                }
            }
            Item { implicitHeight: 5 }
        }
    }
}
