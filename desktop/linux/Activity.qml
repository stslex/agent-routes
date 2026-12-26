import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

Item {
    id: view
    required property var app
    property string selected: ""
    property string leader: ""
    property string status: ""
    readonly property var leads: [...new Set(app.runs.map(r => r.host || "Legacy"))]
    readonly property var states: [...new Set(app.runs.map(r => r.state))]
    onLeadsChanged: if (leader && !leads.includes(leader))
        leader = ""
    onStatesChanged: if (status && !states.includes(status))
        status = ""
    readonly property var groups: {
        let map = new Map();
        for (let r of app.runs) {
            let k = r.invocation_id;
            if (!map.has(k))
                map.set(k, []);
            map.get(k).push(r);
        }
        return [...map.values()].filter(rows => (!leader || (rows[0].host || "Legacy") === leader) && (!status || rows.some(r => r.state === status)) && (!app.search || JSON.stringify(rows).toLowerCase().includes(app.search)));
    }
    readonly property var active: groups.find(g => g[0].invocation_id === selected) || groups[0] || []
    readonly property var head: active[0] || ({})
    property var events: []
    property string eventsRun: ""
    function title(r) {
        return (r.command_id ? "$" + r.command_id + "   " : "") + (r.title || r.step || r.run_id || "");
    }
    function colorFor(s) {
        return ["running", "queued"].includes(s) ? app.accent : s === "completed" || s === "accepted" ? (app.dark ? "#60dea0" : "#137543") : s === "failed" ? (app.dark ? "#ff828b" : "#c42739") : app.quiet;
    }
    function eventLabel(event) {
        let w = head.workers?.[event.worker - 1] || {};
        let t = event.data;
        return [Qt.formatTime(new Date(event.time), "hh:mm:ss"), w.name || w.integration, stateLabel(t.state), String(t.message).toLowerCase() === "result ready" ? app.t("Result ready", "Результат готов") : t.message].filter(Boolean).join("   ·   ");
    }
    function stateLabel(s) {
        return app.ru ? ({
                implement: "Реализация",
                investigate: "Исследование",
                review: "Проверка",
                accepted: "Принято",
                rejected: "Отклонено",
                running: "В работе",
                completed: "Готово",
                failed: "Ошибка",
                cancelled: "Отменено",
                queued: "В очереди",
                interrupted: "Прервано",
                cancelling: "Отмена"
            })[s] || s : s;
    }
    function refresh() {
        const run = head.run_id || "";
        if (eventsRun !== run) {
            events = [];
            eventsRun = run;
        }
        if (visible && run)
            app.call("journal-" + head.run_id, {
                action: "events",
                run_id: head.run_id
            });
    }
    onHeadChanged: refresh()
    onVisibleChanged: refresh()
    Connections {
        target: native
        function onReply(tag, data, message) {
            if (!message && view.eventsRun && tag === "journal-" + view.eventsRun)
                view.events = data.events.slice(-6).reverse();
        }
    }
    ColumnLayout {
        id: sidebar
        width: Math.min(390, view.width * 0.37)
        height: view.height
        spacing: 10
        RowLayout {
            Layout.margins: 12
            Layout.bottomMargin: 0
            ComboBox {
                Layout.fillWidth: true
                Layout.preferredWidth: 1
                model: [app.t("All leads", "Ведущий")].concat(view.leads)
                onActivated: view.leader = view.leads[currentIndex - 1] || ""
                currentIndex: view.leads.indexOf(view.leader) + 1
            }
            ComboBox {
                Layout.fillWidth: true
                Layout.preferredWidth: 1
                model: [app.t("All states", "Статус")].concat(view.states.map(view.stateLabel))
                onActivated: view.status = view.states[currentIndex - 1] || ""
                currentIndex: view.states.indexOf(view.status) + 1
            }
        }
        ListView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.margins: 9
            spacing: 4
            clip: true
            model: view.groups
            delegate: AbstractButton {
                id: entry
                required property var modelData
                property var row: modelData[0]
                width: ListView.view.width
                height: 86
                onClicked: view.selected = row.invocation_id
                background: Rectangle {
                    radius: 12
                    color: view.head.invocation_id === entry.row.invocation_id ? app.chosen : entry.hovered ? app.group : "transparent"
                }
                contentItem: ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 11
                    RowLayout {
                        Label {
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                            font.bold: true
                            textFormat: Text.PlainText
                            text: view.title(entry.row)
                        }
                        Label {
                            color: app.quiet
                            text: entry.row.created ? Qt.formatTime(new Date(entry.row.created), "hh:mm") : ""
                            font.pixelSize: 12
                        }
                    }
                    Label {
                        Layout.fillWidth: true
                        color: app.quiet
                        elide: Text.ElideMiddle
                        textFormat: Text.PlainText
                        text: entry.row.workspace || ""
                    }
                    RowLayout {
                        Label {
                            font.weight: Font.DemiBold
                            color: app.accent
                            text: entry.row.host || "Legacy"
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                        }
                        Label {
                            color: view.colorFor(entry.row.state)
                            text: "●  " + view.stateLabel(entry.row.state)
                        }
                    }
                }
            }
        }
        Button {
            Layout.margins: 12
            text: app.t("Usage", "Расходы")
            onClicked: app.call("analytics")
        }
    }
    Rectangle {
        id: divider
        anchors.left: sidebar.right
        width: 1
        height: view.height
        color: app.line
    }
    Label {
        visible: !view.active.length
        anchors.left: divider.right
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        horizontalAlignment: Text.AlignHCenter
        color: app.quiet
        text: app.runs.length ? app.t("No matches", "Ничего не найдено") : app.t("Start a command in your chat", "Запустите команду в чате")
    }
    ScrollView {
        visible: view.active.length > 0
        anchors.left: divider.right
        anchors.right: parent.right
        height: view.height
        contentWidth: availableWidth
        clip: true
        ColumnLayout {
            width: Math.max(1, parent.width - 44)
            x: 22
            spacing: 13
            Item {
                implicitHeight: 5
            }
            Label {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                textFormat: Text.PlainText
                font.pixelSize: 23
                font.bold: true
                text: view.title(view.head)
            }
            Label {
                Layout.fillWidth: true
                elide: Text.ElideMiddle
                color: app.quiet
                textFormat: Text.PlainText
                text: view.head.workspace || ""
            }
            Rectangle {
                Layout.fillWidth: true
                implicitHeight: 50
                radius: 12
                color: app.chosen
                Label {
                    anchors.fill: parent
                    anchors.margins: 14
                    elide: Text.ElideRight
                    color: app.accent
                    font.weight: Font.DemiBold
                    text: [app.t("Lead", "Ведущий"), view.head.host || "Legacy", view.head.lead_model].filter(Boolean).join("   ·   ")
                }
            }
            Repeater {
                model: view.active
                delegate: ColumnLayout {
                    id: attempt
                    readonly property var jobs: modelData.workers || []
                    readonly property int done: jobs.filter(w => w.state === "completed").length
                    required property var modelData
                    Layout.fillWidth: true
                    spacing: 7
                    RowLayout {
                        Label {
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                            font.bold: true
                            text: [modelData.workflow, modelData.step, view.stateLabel(modelData.phase), modelData.attempt ? "#" + modelData.attempt : ""].filter(Boolean).join("   ·   ")
                        }
                        Label {
                            color: app.quiet
                            text: attempt.done + " / " + attempt.jobs.length
                        }
                        ToolButton {
                            text: app.t("Log", "Журнал")
                            onClicked: app.call("events", {
                                run_id: attempt.modelData.run_id
                            })
                        }
                    }
                    Label {
                        readonly property var scope: attempt.modelData.read_scope || ({})
                        readonly property var inputs: (scope.files || []).concat(scope.full_snapshot ? [app.t("Filtered snapshot", "Отфильтрованный снимок")] : [], scope.diff ? ["diff"] : [])
                        Layout.fillWidth: true
                        visible: inputs.length > 0
                        wrapMode: Text.Wrap
                        text: app.t("Read", "Чтение") + " · " + inputs.join(", ")
                    }
                    Rectangle {
                        visible: attempt.jobs.length > 0
                        Layout.fillWidth: true
                        implicitHeight: 4
                        radius: 2
                        color: app.line
                        Rectangle {
                            height: parent.height
                            width: parent.width * attempt.done / Math.max(1, attempt.jobs.length)
                            color: app.accent
                            radius: 2
                        }
                    }
                    Repeater {
                        model: attempt.modelData.workers || []
                        delegate: Rectangle {
                            id: worker
                            required property var modelData
                            required property int index
                            property var dest: modelData.recipient || ({})
                            Layout.fillWidth: true
                            readonly property int number: modelData.worker || index + 1
                            readonly property bool integrated: !!modelData.attempt_id && modelData.attempt_id === attempt.modelData.winner?.attempt_id
                            implicitHeight: 78 + (modelData.paths?.length ? 24 : 0)
                            radius: 11
                            color: app.group
                            RowLayout {
                                anchors.fill: parent
                                anchors.margins: 12
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    Label {
                                        font.bold: true
                                        Layout.fillWidth: true
                                        elide: Text.ElideRight
                                        text: ["#" + worker.number, worker.modelData.name || worker.modelData.integration || app.t("Lead", "Ведущий"), worker.dest.model, worker.dest.effort].filter(Boolean).join("   ·   ")
                                    }
                                    Label {
                                        Layout.fillWidth: true
                                        elide: Text.ElideRight
                                        color: app.quiet
                                        text: [worker.dest.provider, worker.dest.profile, worker.dest.funding, worker.modelData.participant_id?.slice(-8)].filter(Boolean).join("  ·  ")
                                    }
                                    Label {
                                        visible: !!worker.modelData.paths?.length
                                        Layout.fillWidth: true
                                        elide: Text.ElideRight
                                        text: (worker.integrated ? app.t("Integrated", "Применён") : app.t("Patch", "Патч")) + " · " + (worker.modelData.paths || []).join(", ")
                                    }
                                }
                                Label {
                                    color: view.colorFor(worker.modelData.state)
                                    text: view.stateLabel(worker.modelData.state) || ""
                                }
                                ToolButton {
                                    visible: !worker.modelData.lead && ["queued", "running", "completed"].includes(worker.modelData.state)
                                    enabled: worker.modelData.state !== "completed" || !attempt.modelData.independent || !!attempt.modelData.finished
                                    text: worker.modelData.state === "completed" ? "›" : app.t("Stop", "Стоп")
                                    onClicked: app.call(worker.modelData.state === "completed" ? "inspect" : "stop", {
                                        run_id: attempt.modelData.run_id,
                                        worker: worker.number
                                    })
                                }
                            }
                        }
                    }
                }
            }
            Label {
                text: app.t("Latest events", "Последние события")
                font.bold: true
                visible: view.events.length > 0
            }
            Repeater {
                model: view.events
                delegate: Label {
                    required property var modelData
                    Layout.fillWidth: true
                    color: app.quiet
                    textFormat: Text.PlainText
                    elide: Text.ElideRight
                    text: view.eventLabel(modelData)
                }
            }
            Item {
                implicitHeight: 15
            }
        }
    }
}
