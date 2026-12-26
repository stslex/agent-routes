import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

FormGroup {
    id: limits
    required property var app
    required property var document
    signal edited(string key, var value)
    readonly property var groups: document?.groups || ({})
    readonly property string names: JSON.stringify(Object.keys(groups).sort())
    readonly property bool validGroups: Object.values(groups).every(v => validNumber(v, 1))
    readonly property bool valid: validNumber(document?.limit ?? 0, 0)
        && validNumber(document?.calls ?? 0, 0) && validGroups
    function validNumber(value, minimum) {
        return Number.isInteger(value) && value >= minimum && value <= 4294967295;
    }
    function setGroup(key, limit) {
        const next = Object.assign({}, groups);
        if (limit !== null)
            next[key] = limit;
        else
            delete next[key];
        edited("groups", next);
    }
    component Limit: RowLayout {
        id: line
        required property string title
        required property var amount
        property int minimum: 0
        signal modified(var n)
        Layout.fillWidth: true
        Label {
            text: parent.title
            Layout.fillWidth: true
            elide: Text.ElideMiddle
            textFormat: Text.PlainText
        }
        Field {
            objectName: line.objectName + "-input"
            Layout.preferredWidth: 96
            text: String(line.amount)
            color: limits.validNumber(line.amount, line.minimum) ? limits.app.ink : limits.app.critical
            horizontalAlignment: Text.AlignRight
            inputMethodHints: Qt.ImhDigitsOnly
            onTextEdited: {
                const n = Number(text);
                // Keep invalid text in the draft across blur and undo. Never
                // submit the last valid prefix of an overflowing number.
                line.modified(/^[0-9]+$/.test(text) && limits.validNumber(n, line.minimum) ? n : text);
            }
        }
    }
    Limit {
        objectName: "parallel"
        title: limits.app.t("Parallel tasks","Параллельно")
        amount: limits.document?.limit ?? 0
        onModified: n => limits.edited("limit", n === 0 ? null : n)
    }
    Limit {
        objectName: "calls"
        title: limits.app.t("Calls","Вызовы")
        amount: limits.document?.calls ?? 0
        onModified: n => limits.edited("calls", n === 0 ? null : n)
    }
    Label {
        visible: !limits.valid
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        color: limits.app.critical
        text: limits.validGroups
            ? limits.app.t("Enter a whole number from 0 to 4294967295.", "Введите целое число от 0 до 4294967295.")
            : limits.app.t("Group limits must be whole numbers from 1 to 4294967295.", "Лимит группы должен быть целым числом от 1 до 4294967295.")
    }
    Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        color: app.quiet
        font.pixelSize: 12
        text: app.t("0 removes the task or call limit.", "0 снимает ограничение на задачи или вызовы.")
    }
    ActionButton {
        id: disclosure
        objectName: "groupLimits"
        compact: true
        checkable: true
        symbol: checked ? "down" : "right"
        text: app.t("Group limits", "Лимиты групп") + " · " + Object.keys(limits.groups).length
    }
    Repeater {
        model: disclosure.checked ? JSON.parse(limits.names) : []
        delegate: RowLayout {
            id: group
            required property string modelData
            Limit {
                objectName: "limit-" + group.modelData
                title: group.modelData
                amount: limits.groups[group.modelData] ?? 1
                minimum: 1
                onModified: n => limits.setGroup(group.modelData, n)
            }
            ActionButton {
                text: app.t("Remove limit", "Удалить лимит")
                symbol: "minus"; iconOnly: true; destructive: true
                onClicked: limits.setGroup(group.modelData, null)
            }
        }
    }
    RowLayout {
        visible: disclosure.checked
        Field { id: name; Layout.fillWidth: true; Layout.minimumWidth: 1; placeholderText: app.t("Group", "Группа") }
        ActionButton {
            text: app.t("Add","Добавить")
            compact: true; symbol: "plus"
            enabled: !!name.text.trim() && !Object.keys(limits.groups).includes(name.text.trim())
            onClicked: {
                limits.setGroup(name.text.trim(), 1);
                name.clear();
            }
        }
    }
}
