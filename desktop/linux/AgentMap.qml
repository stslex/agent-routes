import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts

ColumnLayout {
    id: map
    required property var app
    required property var run
    property bool compact: false
    readonly property var jobs: run.workers || []
    readonly property string runID: run.run_id || ""
    readonly property int done: jobs.filter(w => ["completed", "accepted"].includes(w.state)).length
    readonly property string lead: run.host || (run.legacy ? "0.x" : "")
    property int selected: 0
    readonly property var job: jobs[selected] || ({})
    readonly property int number: job.worker || selected + 1
    readonly property var destination: job.recipient || ({})
    readonly property var cancellable: ["queued", "running"]
    readonly property bool canStop: !run.legacy && !run.finished && !run.decision
        && cancellable.includes(run.state) && cancellable.includes(job.state)
    function name(w, i) {
        return w.lead ? app.t("Lead", "Ведущий") : w.name || w.integration || "#" + (i + 1);
    }
    function statusText(w) {
        return (w.state === "running" && app.progressLabel(w.progress)) || app.label(w.state);
    }
    onRunIDChanged: selected = 0
    onJobsChanged: if (selected >= jobs.length) selected = 0
    // Polling can replace the selected job between press and release.
    component JobAction: ActionButton {
        required property string requestTag
        property string pressedJob
        readonly property string currentJob: map.runID + "/" + map.number
        onPressed: pressedJob = currentJob
        onCanceled: pressedJob = ""
        onClicked: {
            if (pressedJob === currentJob && visible && enabled)
                map.app.call(requestTag, {run_id: map.runID, worker: map.number});
            pressedJob = "";
        }
    }
    spacing: 14
    RowLayout {
        visible: !map.compact || map.jobs.length > 1
        Label {
            Layout.fillWidth: true
            font.weight: Font.DemiBold
            text: map.jobs.length ? app.t("Agents", "Агенты") : app.t("Lead", "Ведущий") + " · " + map.lead
        }
        Label {
            visible: map.jobs.length > 0
            color: app.quiet
            font.family: "monospace"
            font.pixelSize: 11
            text: map.done + " / " + map.jobs.length
        }
    }
    Rectangle {
        id: graph
        visible: map.jobs.length > (map.compact ? 1 : 0)
        Layout.fillWidth: true
        implicitHeight: Math.max(map.compact ? 0 : 134, map.jobs.length * 66) + 32
        radius: 17
        color: Qt.alpha(app.ink, 0.028)
        border.color: Qt.alpha(app.ink, 0.07)
        readonly property real branch: map.compact ? width - 32 : Math.min(228, (width - 32) * 0.52)
        readonly property real hub: Math.min(132, (width - 32) * 0.31)
        Canvas {
            id: links
            visible: !map.compact
            x: 16 + graph.hub
            width: Math.max(1, graph.width - x - graph.branch - 16)
            height: parent.height
            property var tones: map.jobs.map(w => app.toneFor(w.state))
            property real phase: 0
            onTonesChanged: requestPaint()
            onPhaseChanged: requestPaint()
            NumberAnimation on phase {
                running: app.motion && links.visible && map.jobs.some(w => w.state === "running")
                from: 0; to: 18; duration: 1000; loops: Animation.Infinite
            }
            onPaint: {
                const c = getContext("2d");
                c.reset();
                for (let i = 0; i < tones.length; ++i) {
                    const y = height / 2 + (i - (tones.length - 1) / 2) * 66;
                    c.beginPath();
                    c.moveTo(0, height / 2);
                    c.bezierCurveTo(width / 2, height / 2, width / 2, y, width, y);
                    c.strokeStyle = Qt.alpha(tones[i], 0.42);
                    c.lineWidth = 1.6;
                    c.setLineDash([]);
                    c.stroke();
                    if (map.jobs[i].state === "running") {
                        c.setLineDash([4, 14]);
                        c.lineDashOffset = -phase;
                        c.strokeStyle = tones[i];
                        c.lineWidth = 2;
                        c.stroke();
                    }
                }
            }
        }
        Glass {
            visible: !map.compact
            x: 16
            anchors.verticalCenter: parent.verticalCenter
            radius: 17
            width: graph.hub
            height: 122
            Column {
                anchors.centerIn: parent
                width: parent.width - 6
                spacing: 7
                Canvas {
                    anchors.horizontalCenter: parent.horizontalCenter
                    width: 50
                    height: 50
                    property color ink: app.accent
                    property int completed: map.done
                    property int segments: Math.max(1, map.jobs.length)
                    onCompletedChanged: requestPaint()
                    onSegmentsChanged: requestPaint()
                    onInkChanged: requestPaint()
                    onPaint: {
                        const c = getContext("2d");
                        c.reset();
                        c.lineWidth = 3;
                        c.lineCap = "round";
                        const delta = Math.PI * 2 / segments;
                        const gap = segments > 1 ? Math.min(delta * 0.15, 0.12) : 0;
                        for (let i = 0; i < segments; ++i) {
                            c.beginPath();
                            const start = i * delta - Math.PI / 2;
                            c.arc(25, 25, 23, start + gap, start + delta - gap);
                            c.strokeStyle = Qt.alpha(ink, i < completed ? 1 : 0.16);
                            c.stroke();
                        }
                    }
                    Glyph { anchors.centerIn: parent; width: 24; height: 24; symbol: "lead" }
                }
                Label {
                    width: parent.width; horizontalAlignment: Text.AlignHCenter
                    text: map.lead; elide: Text.ElideRight; font.weight: Font.DemiBold; font.pixelSize: 14
                }
                Label {
                    width: parent.width; horizontalAlignment: Text.AlignHCenter
                    text: app.t("Lead", "Ведущий"); color: app.quiet; font.pixelSize: 12
                }
            }
        }
        Column {
            anchors.right: parent.right
            anchors.rightMargin: 16
            anchors.verticalCenter: parent.verticalCenter
            width: graph.branch
            spacing: 8
            Repeater {
                model: map.jobs.length
                delegate: AbstractButton {
                    id: worker
                    required property int index
                    readonly property var row: map.jobs[index] || ({})
                    objectName: "agent-" + index
                    width: graph.branch
                    height: 58
                    onClicked: map.selected = index
                    Accessible.selected: index === map.selected
                    Accessible.name: map.name(row, index) + " " + map.statusText(row)
                    background: Rectangle {
                        radius: 13
                        color: Qt.alpha(app.ink, worker.hovered ? 0.07 : 0.035)
                        Glass { anchors.fill: parent; selected: true; visible: worker.index === map.selected }
                        border.color: worker.visualFocus ? app.ink : "transparent"
                    }
                    contentItem: Item {
                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 12
                            anchors.rightMargin: 10
                            spacing: 9
                            Mark { symbol: worker.row.state || ""; tone: app.toneFor(symbol); radius: 16 }
                            ColumnLayout {
                                spacing: 3
                                Label {
                                    Layout.fillWidth: true
                                    elide: Text.ElideRight
                                    font.weight: Font.DemiBold
                                    font.pixelSize: 14
                                    textFormat: Text.PlainText
                                    text: map.name(worker.row, worker.index)
                                }
                                Label {
                                    Layout.fillWidth: true
                                    elide: Text.ElideRight
                                    font.pixelSize: 12
                                    text: map.statusText(worker.row)
                                    color: app.toneFor(worker.row.state)
                                }
                            }
                            Glyph {
                                visible: worker.index === map.selected
                                symbol: "right"; implicitWidth: 12; implicitHeight: 12; tone: app.quiet
                            }
                        }
                    }
                }
            }
        }
    }
    FormGroup {
        visible: map.jobs.length > 0
        color: Qt.alpha(app.ink, 0.045)
        border.color: "transparent"
        inset: 16
        RowLayout {
            Label {
                objectName: "agentName"
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                font.pixelSize: 14
                font.weight: Font.Medium
                textFormat: Text.PlainText
                text: "#" + map.number + "  " + map.name(map.job, map.selected)
            }
            StateBadge { app: map.app; status: map.job.state || "" }
        }
        Label {
            objectName: "agentProgress"
            Layout.fillWidth: true
            visible: map.job.state === "running" && !!progress?.at
            readonly property var progress: map.job.progress
            color: app.teal
            wrapMode: Text.Wrap
            text: visible ? [app.progressLabel(progress),
                app.t("Updated ", "Обновлено в ") + Qt.formatTime(new Date(progress.at * 1000), "HH:mm:ss"),
                progress.size > 0 && progress.used != null ? app.t("Context ", "Контекст ") + progress.used + " / " + progress.size : ""
            ].filter(Boolean).join(" · ") : ""
        }
        Label {
            Layout.fillWidth: true
            visible: !!text
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            font.weight: Font.DemiBold
            text: [map.destination.model, map.destination.effort, map.job.specialization].filter(Boolean).join(" · ")
        }
        Label {
            Layout.fillWidth: true
            visible: !!text
            color: app.quiet
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            text: [map.destination.provider, map.destination.profile, map.destination.funding, map.job.participant_id?.slice(-8)].filter(Boolean).join(" · ")
        }
        Label {
            visible: !!map.job.paths?.length
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            text: app.t("Patch", "Патч") + " · " + (map.job.paths || []).join(", ")
        }
        Label {
            visible: !!map.job.attempt_id && map.run.winner?.attempt_id === map.job.attempt_id
            text: app.t("Integrated", "Применён")
            color: app.positive
        }
        JobAction {
            objectName: "stopWorker"
            requestTag: "stop"
            visible: map.canStop
            symbol: "stop"
            destructive: true
            text: map.job.lead ? app.t("Cancel step", "Отменить шаг") : app.t("Stop", "Стоп")
        }
        Label {
            visible: map.canStop && !!map.job.lead
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            color: app.quiet
            text: app.t("Cancelling closes the step in Agent Routes. To stop the reply, use the chat.",
                        "Отмена закроет шаг в Agent Routes. Чтобы остановить ответ ведущего, используйте чат.")
        }
        JobAction {
            requestTag: "inspect"
            visible: !map.job.lead && map.job.state === "completed"
            enabled: !map.run.independent || !!map.run.finished
            symbol: "document"
            text: app.t("Result", "Результат")
        }
    }
    Label {
        Layout.fillWidth: true
        visible: !!map.run.lead_model
        color: app.quiet
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        font.pixelSize: 12
        text: app.t("Lead model", "Модель ведущего") + " · " + (map.run.lead_model || "")
    }
}
