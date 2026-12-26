import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic

FormGroup {
    id: box
    spacing: 3
    inset: 10
    required property var editor
    readonly property var app: editor.app
    RowLayout {
        Label { text: box.app.t("Name", "Название"); Layout.preferredWidth: 74 }
        Field {
            inlineValue: true
            objectName: "entryName"
            Layout.fillWidth: true
            Layout.minimumWidth: 1
            text: box.editor.draft?.name || ""
            onTextEdited: box.editor.change("name", text)
        }
    }
    Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: box.app.line }
    RowLayout {
        Label { text: "ID"; Layout.preferredWidth: 74 }
        Field {
            inlineValue: true
            Layout.fillWidth: true
            Layout.minimumWidth: 1
            objectName: "entryID"
            text: box.editor.key
            onTextEdited: box.editor.changeKey(text)
        }
    }
    Label {
        Layout.fillWidth: true
        visible: !!box.editor.key && !box.editor.validKey
        color: box.app.caution
        wrapMode: Text.Wrap
        text: box.app.t("Start with a–z. Use a–z, digits or hyphens, up to 40 characters.",
                        "Начните с a–z. До 40 символов из a–z, цифр и дефиса.")
    }
    Rectangle { Layout.fillWidth: true; visible: box.editor.routes; implicitHeight: 1; color: box.app.line }
    Toggle {
        visible: box.editor.routes
        text: box.app.t("Enabled", "Включён")
        checked: !!box.editor.draft?.enabled
        onClicked: box.editor.change("enabled", checked)
    }
}
