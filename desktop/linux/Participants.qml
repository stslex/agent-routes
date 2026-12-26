import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic
import "Draft.js" as Draft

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
    property string phase: ""
    readonly property var phases: ["investigate", "implement", "review"]
    readonly property var supported: options.model_levels?.[person.model] || options.levels || []
    readonly property var available: supported.filter(v => !person.levels?.length || person.levels.includes(v))
    readonly property var unavailablePhases: !options.levels ? [] : phases.filter(k => {
        if (person.phases?.length && !person.phases.includes(k)) return false;
        const effort = person.phase_effort?.[k] || person.effort;
        return !available.length || (!!effort && !available.includes(effort));
    })
    readonly property var members: rows.map((row,i) => (i + 1) + " · " + (row.name || row.integration) + " · " + row.id.slice(-8))
    readonly property string levelKeys: JSON.stringify([...new Set(supported.concat(person.levels || []))])
    function toggle(k, value, checked) {
        const choices = (person[k] || []).filter(v => v !== value);
        if (checked) choices.push(value);
        update(k, choices);
    }
    function overrideEffort(phase, value) {
        const next = Object.assign({}, person.phase_effort || {});
        if (value) next[phase] = value;
        else delete next[phase];
        update("phase_effort", next);
    }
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
    readonly property string connection: JSON.stringify([key, app.cfg.targets[key] || {}])
    property int serial: 0
    property string failure
    readonly property string requestTag: "discover-" + (phase ? "step-" : "route-") + serial
    onVisibleChanged: discover()
    onConnectionChanged: discover()
    function discover() {
        serial++;
        options = {};
        failure = "";
        if (visible && key && app.cfg.targets[key])
            app.call(requestTag, {
                action: "models",
                key: key
            });
    }
    Connections {
        target: native
        function onReply(tag, data, message) {
            if (tag !== team.requestTag) return;
            team.failure = app.message(message);
            team.options = message ? {} : data;
        }
    }
    Layout.fillWidth: true
    spacing: 10
    Label { font.weight: Font.DemiBold; text: app.t("Participants", "Участники") + " · " + team.rows.length }
    FormGroup {
        Label {
            visible: !team.keys.length
            color: app.caution
            Layout.fillWidth: true
            wrapMode: Text.Wrap
            text: app.t("Create an integration to add participants.", "Создайте интеграцию, чтобы добавить участника.")
        }
        Choice {
            objectName: "participantSelector"
            visible: team.rows.length && (!!team.phase || team.rows.length > 6)
            Layout.fillWidth: true
            model: team.members
            selectedIndex: team.pos
            onActivated: team.selected = team.rows[currentIndex].id
            Accessible.name: app.t("Assignment","Назначение")
        }
        Repeater {
            model: !team.phase && team.rows.length <= 6 ? team.rows.length : 0
            delegate: AbstractButton {
                id: member
                required property int index
                readonly property var row: team.rows[index] || ({})
                Layout.fillWidth: true
                implicitHeight: 50
                onClicked: team.selected = row.id
                Accessible.name: row.name || row.integration || ""
                Accessible.selected: index === team.pos
                background: Glass {
                    visible: selected || member.hovered || member.visualFocus
                    selected: member.index === team.pos
                    edge: member.visualFocus ? app.accent : app.line
                }
                contentItem: RowLayout {
                    spacing: 10
                    Item { implicitWidth: 0 }
                    Mark { symbol: app.cfg.targets[member.row.integration]?.kind || "targets"; tone: app.toneFor(symbol) }
                    ColumnLayout {
                        spacing: 2
                        Label {
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                            textFormat: Text.PlainText
                            text: member.row.name || member.row.integration || ""
                            font.weight: Font.DemiBold
                            font.pixelSize: 14
                        }
                        Label {
                            visible: !!text
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                            textFormat: Text.PlainText
                            text: member.row.specialization || ""
                            font.pixelSize: 12
                            color: app.quiet
                        }
                    }
                    Label {
                        Layout.maximumWidth: member.width * 0.4
                        elide: Text.ElideMiddle
                        text: [member.row.model, member.row.effort].filter(Boolean).join(" · ")
                        color: app.quiet
                        font.pixelSize: 12
                    }
                    Glyph {
                        Layout.rightMargin: 10
                        implicitWidth: 15; implicitHeight: 15
                        symbol: "check"
                        opacity: member.index === team.pos ? 1 : 0
                    }
                }
            }
        }
        RowLayout {
            spacing: 6
            ActionButton {
                text: app.t("Add participant", "Добавить участника")
                symbol: "plus"; iconOnly: true
                enabled: team.keys.length > 0
                onClicked: team.insert(null)
            }
            ActionButton {
                text: app.t("Duplicate", "Дублировать")
                symbol: "duplicate"; iconOnly: true
                enabled: team.rows.length > 0
                onClicked: team.insert(team.person)
            }
            ActionButton {
                text: app.t("Move up", "Выше")
                symbol: "up"; iconOnly: true
                enabled: team.pos > 0
                onClicked: team.move(-1)
            }
            ActionButton {
                text: app.t("Move down", "Ниже")
                symbol: "down"; iconOnly: true
                enabled: team.pos + 1 < team.rows.length
                onClicked: team.move(1)
            }
            Item { Layout.fillWidth: true }
            ActionButton {
                text: app.t("Remove participant", "Удалить участника")
                symbol: "delete"; iconOnly: true; destructive: true
                enabled: team.rows.length > 0
                onClicked: team.move(0)
            }
        }
        GridLayout {
            id: fields
            visible: team.rows.length > 0
            Layout.fillWidth: true
            columns: 2
            rowSpacing: 8
            columnSpacing: 10
            Label { text: app.t("Integration", "Интеграция") }
            Choice {
                inlineValue: true
                Layout.fillWidth: true
                model: team.keys
                selectedIndex: model.indexOf(team.key)
                displayText: currentIndex < 0 ? app.t("Missing · ", "Нет · ") + team.key : currentText
                onActivated: team.update("integration", currentText)
            }
            Label { text: app.t("Display name", "Имя") }
            Field {
                inlineValue: true
                Layout.fillWidth: true; Layout.minimumWidth: 1
                text: team.person.name || ""
                onTextEdited: team.update("name", text)
            }
            Label { text: app.t("Specialization", "Специализация") }
            Field {
                inlineValue: true
                Layout.fillWidth: true; Layout.minimumWidth: 1
                text: team.person.specialization || ""
                onTextEdited: team.update("specialization", text)
            }
            Label { text: app.t("Model","Модель") }
            RowLayout {
                id: modelSelector
                Layout.fillWidth: true
                Field {
                    objectName: "modelField"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 1
                    text: team.person.model || ""
                    placeholderText: app.t("Lead decides","Решает ведущий")
                    onTextEdited: team.update("model", text || null)
                }
                Choice {
                    id: modelChoices
                    objectName: "participantModels"
                    visible: model.length > 1
                    Layout.preferredWidth: 34
                    Accessible.name: app.t("Available models", "Доступные модели")
                    displayText: ""
                    model: [app.t("Lead decides","Решает ведущий")].concat(team.options.models || [])
                    selectedIndex: Math.max(0, model.indexOf(team.person.model))
                    popup.width: Math.max(210, modelSelector.width)
                    popup.x: width - popup.width
                    onActivated: team.update("model", currentIndex ? currentText : null)
                }
            }
            Label { text: app.t("Effort","Усилие") }
            Choice {
                objectName: "effortChoice"
                inlineValue: true
                Layout.fillWidth: true
                readonly property string effort: team.person.effort || ""
                readonly property bool unavailable: !!effort && !team.available.includes(effort)
                model: [app.t("Lead decides","Решает ведущий")].concat(team.available, unavailable ? [effort] : [])
                selectedIndex: Math.max(0, model.indexOf(effort))
                displayText: currentText + (unavailable && team.options.levels ? app.t(" · unsupported", " · недоступно") : "")
                onActivated: team.update("effort", currentIndex ? currentText : null)
            }
            Label { text: app.t("Instructions", "Инструкции") }
            TextArea {
                Layout.fillWidth: true
                Layout.minimumWidth: 1
                wrapMode: TextEdit.Wrap
                implicitHeight: Math.max(40, contentHeight + 20)
                padding: 10
                background: Rectangle {
                    radius: 9
                    color: parent.palette.base
                    border.color: parent.activeFocus ? app.quiet : app.line
                }
                text: team.person.instructions || ""
                onTextEdited: team.update("instructions", text)
            }
        }
        Label {
            Layout.fillWidth: true
            visible: !!team.rows.length && !!text
            color: app.caution
            font.pixelSize: 12
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            text: [
                team.failure,
                team.phase && team.person.phases?.length && !team.person.phases.includes(team.phase)
                    ? app.t("This step’s phase is excluded.", "Этап этого шага исключён в настройках участника.") : "",
                team.options.available === false ? app.t("Client not found", "Клиент не найден") : "",
                team.unavailablePhases.length ? app.t("Model or effort limits exclude ", "Модель или ограничения усилия исключают этапы ")
                    + team.unavailablePhases.map(k => app.label(k)).join(", ") : ""
            ].filter(Boolean).join("\n")
        }
        ActionButton {
            id: advanced
            objectName: "participantAdvanced"
            visible: !!team.rows.length
            checkable: true
            compact: true
            text: app.t("Advanced", "Дополнительно")
            symbol: checked ? "down" : "right"
        }
        ColumnLayout {
            Layout.fillWidth: true
            visible: advanced.checked && !!team.rows.length
            Field {
                Layout.fillWidth: true
                objectName: "participantGroup"
                text: Draft.text(team.person.group)
                placeholderText: app.t("Group","Группа")
                onTextEdited: team.update("group", Draft.edit(team.person.group, text))
            }
            Label { text: app.t("Allowed phases","Доступные этапы"); font.weight: Font.DemiBold }
            Repeater {
                model: team.phases
                delegate: Toggle {
                    required property string modelData
                    text: app.label(modelData)
                    checked: (team.person.phases || []).includes(modelData)
                    onClicked: team.toggle("phases", modelData, checked)
                }
            }
            Label { text: app.t("Allowed effort levels","Допустимые уровни усилия"); font.weight: Font.DemiBold }
            Repeater {
                model: JSON.parse(team.levelKeys)
                delegate: Toggle {
                    required property string modelData
                    text: modelData + (!team.options.levels || team.supported.includes(modelData) ? "" : app.t(" · unsupported"," · недоступно"))
                    checked: (team.person.levels || []).includes(modelData)
                    onClicked: team.toggle("levels", modelData, checked)
                }
            }
            Label {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                color: app.quiet
                font.pixelSize: 12
                text: app.t("An empty list allows all options. A phase override takes priority over general effort.",
                            "Пустой список разрешает все варианты. Настройка этапа важнее общего усилия.")
            }
            Label { text: app.t("Effort by phase","Усилие по этапам"); font.weight: Font.DemiBold }
            Repeater {
                model: team.phases
                delegate: RowLayout {
                    id: overrideRow
                    required property string modelData
                    Label { text: app.label(overrideRow.modelData) }
                    Choice {
                        Layout.fillWidth: true
                        readonly property string effort: team.person.phase_effort?.[overrideRow.modelData] || ""
                        readonly property bool unavailable: !!effort && !team.available.includes(effort)
                        model: [app.t("Inherit · ","Общее · ") + (team.person.effort || app.t("Lead decides","Решает ведущий"))]
                            .concat(team.available, unavailable ? [effort] : [])
                        selectedIndex: Math.max(0, model.indexOf(effort))
                        displayText: currentText + (unavailable && team.options.levels ? app.t(" · unsupported", " · недоступно") : "")
                        onActivated: team.overrideEffort(overrideRow.modelData, currentIndex ? currentText : "")
                    }
                }
            }
        }
    }
}
