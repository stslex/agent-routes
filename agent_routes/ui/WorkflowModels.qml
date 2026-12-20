pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: group
    required property var view
    required property string key
    required property bool included
    required property string pinned
    property bool forPolicy: false
    property bool current: included
    readonly property var target: view.app.cfg.targets[key]
    signal picked(string id)
    signal toggle()
    Layout.fillWidth: true
    spacing: 4
    Button {
        objectName: (group.forPolicy ? "workflow-target-" : "workflow-alternative-") + group.key
        Layout.fillWidth: true
        text: (group.included ? "✓  " : "+  ") + (group.target?.name || group.key) +
            (group.target ? "  ·  " + group.key : "  ·  unbound")
        primary: group.current
        hint: group.forPolicy ? "Edit recipient limits" : group.included ? "Remove alternative" : "Add alternative"
        onClicked: group.toggle()
    }
    ModelOptions {
        objectName: (group.forPolicy ? "workflow-policy-model-" : "workflow-node-model-") + group.key
        Layout.fillWidth: true
        visible: !!group.target
        choices: group.view.listings[group.key]?.choices || []
        inheritLabel: group.view.inherited(group.key, !group.forPolicy)
        selectedId: group.pinned
        included: group.included
        onPicked: id => group.picked(id)
    }
}
