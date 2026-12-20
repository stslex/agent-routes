pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

Flow {
    id: checks
    required property var options
    required property var values
    property var label: key => key
    signal picked(string key)
    Layout.fillWidth: true
    spacing: 5
    Repeater {
        model: checks.options
        delegate: Button {
            required property string modelData
            objectName: checks.objectName ? checks.objectName+"-"+modelData : ""
            width: Math.min(checks.width, implicitWidth)
            primary: checks.values.includes(modelData)
            text: checks.label(modelData)
            hint: text
            Accessible.name: text
            Accessible.checkable: true
            Accessible.checked: primary
            onClicked: checks.picked(modelData)
        }
    }
}
