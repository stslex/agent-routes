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
    RowLayout {
        Layout.fillWidth: true
        OwnerColorPicker {
            bridge: group.view.app.bridge; owner: "target:" + group.key
            name: group.target?.name || group.key
        }
        Button {
            objectName: (group.forPolicy ? "workflow-target-" : "workflow-alternative-") + group.key
            Layout.fillWidth: true
            text: (group.included ? "✓  " : "+  ") + (group.target?.name || group.key) +
                  "  ·  " + (group.target ? group.key : Skin.t("Unbound"))
            primary: group.current
            hint: group.forPolicy ? Skin.t("Edit recipient limits") :
                  group.included ? Skin.t("Remove alternative") : Skin.t("Add alternative")
            onClicked: group.toggle()
        }
    }
    readonly property var recipient: view.overview.catalog?.find(t=>t.integration===key)
    WorkNote {
        visible: !!group.recipient
        text: Skin.t(group.recipient?.quota?.label || "Remaining quota unknown")
    }
    Button {
        visible: !!group.recipient?.canRefreshQuota
        enabled: !group.view.working
        text: Skin.t("Refresh quota")
        onClicked: group.view.startOperation("quota-refresh",{integration:group.key})
    }
    Button {
        visible: !group.forPolicy && group.included && !!group.target
        objectName: "workflow-copy-" + group.key
        text: Skin.t("Save a copy and add it to this step")
        onClicked: group.view.duplicateCandidate(group.key)
    }
    WorkNote {
        visible: !group.forPolicy && group.included && !!text
        text: group.view.app.refreshing[group.key] === true ? Skin.t("Refreshing models…")
            : Skin.t(group.view.listings[group.key]?.reason || "")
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
    RowLayout {
        Layout.fillWidth: true
        visible: !!group.target && (!group.target.model || (!group.forPolicy && group.included))
        WorkInput {
            id: exact
            objectName: "workflow-exact-" + group.key
            placeholderText: Skin.t("Exact model ID")
            maximumLength: 100
            onAccepted: if (pin.enabled) pin.clicked()
        }
        Button {
            id: pin
            objectName: "workflow-pin-" + group.key
            text: Skin.t("Pin")
            enabled: !!exact.text && !/\s/.test(exact.text)
            onClicked: {
                const value = exact.text
                exact.clear()
                group.picked(value)
            }
        }
        onVisibleChanged: if (!visible) exact.clear()
    }
}
