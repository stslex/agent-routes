import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

ColumnLayout {
    id: team
    objectName: "participants"
    required property var app
    required property var rows
    signal edited(var result)
    property string selected: ""
    readonly property int pos: Math.max(0, rows.findIndex(p => p.id === selected))
    readonly property var person: rows[pos] || ({})
    readonly property var keys: Object.keys(app.cfg.targets)
    property var options: ({})
    function update(k, v) {
        if (person[k] === v)
            return;
        updateFields({[k]: v});
    }
    function updateFields(values) {
        if (!rows.length)
            return;
        let copy = rows.slice();
        copy[pos] = Object.assign({}, person, values);
        edited(copy);
    }
    function insert(clone) {
        let item = Object.assign({}, clone || {
            integration: keys[0]
        }, {
            id: app.uuid()
        });
        let copy = rows.slice();
        copy.splice(clone ? pos + 1 : copy.length, 0, item);
        edited(copy);
        selected = item.id;
        people.positionViewAtIndex(pos, ListView.Contain);
    }
    function move(delta) {
        let copy = rows.slice();
        let p = copy.splice(pos, 1)[0];
        if (delta)
            copy.splice(pos + delta, 0, p);
        selected = delta ? p.id : (copy[Math.min(pos, copy.length - 1)]?.id || "");
        edited(copy);
    }
    readonly property string key: person.integration || ""
    readonly property string connection: JSON.stringify(app.cfg.targets[key] || {})
    onKeyChanged: discover()
    onConnectionChanged: discover()
    function discover() {
        options = {};
        if (key && app.cfg.targets[key])
            app.call("discover-" + key, {
                action: "models",
                key: key
            });
    }
    Connections {
        target: native
        function onReply(tag, data, message) {
            if (!message && tag === "discover-" + team.key)
                team.options = data;
        }
    }
    RowLayout {
        Label {
            font.bold: true
            Layout.fillWidth: true
            text: app.t("Participants", "Участники") + "   " + team.rows.length
        }
        ToolButton {
            text: "↑"
            enabled: team.pos > 0
            onClicked: team.move(-1)
        }
        ToolButton {
            text: "↓"
            enabled: team.pos + 1 < team.rows.length
            onClicked: team.move(1)
        }
        Button {
            text: app.t("Duplicate", "Копия")
            enabled: team.rows.length > 0
            onClicked: team.insert(team.person)
        }
        Button {
            text: "+"
            enabled: team.keys.length > 0
            onClicked: team.insert(null)
        }
        Button {
            text: "−"
            enabled: team.rows.length > 0
            onClicked: team.move(0)
        }
    }
    ListView {
        id: people
        Layout.fillWidth: true
        implicitHeight: Math.min(count, 5) * 36
        clip: true
        // Keep delegates alive for same-size edits, reorders and save replies.
        model: team.rows.length
        ScrollBar.vertical: ScrollBar {}
        delegate: ItemDelegate {
            required property int index
            readonly property var row: team.rows[index] || ({})
            height: 36
            width: ListView.view.width
            onClicked: team.selected = row.id
            background: Rectangle {
                radius: 9
                color: index === team.pos ? app.chosen : app.group
            }
            contentItem: Label {
                elide: Text.ElideRight
                textFormat: Text.PlainText
                text: [index + 1, row.name || row.integration, row.specialization, row.model, row.effort, row.id?.slice(-8)].filter(Boolean).join("   ·   ")
            }
        }
    }
    GridLayout {
        columns: 2
        visible: team.rows.length > 0
        ComboBox {
            Layout.fillWidth: true
            Layout.preferredWidth: 1
            model: team.keys
            currentIndex: model.indexOf(team.key)
            onActivated: team.update("integration", currentText)
        }
        TextField {
            Layout.fillWidth: true
            Layout.preferredWidth: 1
            text: team.person.name || ""
            placeholderText: app.t("Display name", "Имя")
            onTextEdited: team.update("name", text)
        }
        TextField {
            Layout.fillWidth: true
            Layout.columnSpan: 2
            text: team.person.specialization || ""
            placeholderText: app.t("Specialization", "Специализация")
            onTextEdited: team.update("specialization", text)
        }
        Label {
            Layout.columnSpan: 2
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            color: app.quiet
            text: app.t("Model and effort · leave either empty for the lead to choose", "Модель и усилие · пустое поле заполняет ведущий")
        }
        RowLayout {
            id: modelSelector
            Layout.fillWidth: true
            Layout.preferredWidth: 1
            TextField {
                objectName: "modelField"
                Layout.fillWidth: true
                Layout.minimumWidth: 1
                text: team.person.model || ""
                placeholderText: app.t("Model", "Модель")
                onTextEdited: team.update("model", text || null)
            }
            ComboBox {
                id: modelChoices
                visible: model.length > 1
                Layout.preferredWidth: 36
                Accessible.name: app.t("Available models", "Доступные модели")
                displayText: ""
                model: [""].concat(team.options.models || [])
                currentIndex: model.indexOf(team.person.model || "")
                popup.width: modelSelector.width
                popup.x: modelChoices.width - modelSelector.width
                onActivated: team.update("model", currentText || null)
            }
        }
        ComboBox {
            Layout.fillWidth: true
            Layout.preferredWidth: 1
            objectName: "effortChoice"
            readonly property var levels: (team.options.levels || []).filter(level => !team.person.levels?.length || team.person.levels.includes(level))
            readonly property string effort: team.person.effort || ""
            readonly property bool unavailable: !!effort && !levels.includes(effort)
            model: [""].concat(levels, unavailable ? [effort] : [])
            currentIndex: model.indexOf(effort)
            displayText: currentText + (unavailable && team.options.levels ? app.t(" · unsupported", " · недоступно") : "")
            onActivated: team.updateFields({phase_effort: {}, effort: currentText || null})
        }
        Label {
            Layout.columnSpan: 2
            visible: !!Object.keys(team.person.phase_effort || {}).length
            text: JSON.stringify(team.person.phase_effort || {})
            color: app.quiet
        }
        TextArea {
            Layout.fillWidth: true
            Layout.columnSpan: 2
            wrapMode: TextEdit.Wrap
            implicitHeight: Math.max(66, contentHeight + 24)
            text: team.person.instructions || ""
            placeholderText: app.t("Instructions", "Инструкции")
            onTextChanged: if (activeFocus && text !== (team.person.instructions || ""))
                team.update("instructions", text)
        }
    }
}
