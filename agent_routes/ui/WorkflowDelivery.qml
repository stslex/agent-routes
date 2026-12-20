pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: delivery
    objectName: "workflow-delivery"
    required property var view
    property var result: null
    property bool editing: false
    property bool manual: false
    property bool mandatory: true
    property var selectors: []
    property var removedSelectors: []
    property int nextSelector: 0
    property bool existing: false
    readonly property var workflows: view.overview.workflows || []
    Layout.fillWidth: true
    spacing: 8

    function submit(mode, extra) {
        view.startOperation("delivery-panel", Object.assign({
            workflow: name.text, mode, proof: result?.proof || "", revision: result?.revision || null
        }, extra || {}))
    }
    function edit(row) {
        editing=true
        key.text=row?.id || ""
        description.text=row?.text || ""
        tasks.text=row?.tasks || ""
        existing=!!row
        selectors=row?.selectors || []
        removedSelectors=[]
        reviews.text=row?.reviews || ""
        manual=row?.manual || false
        mandatory=row?.required ?? true
    }
    function values() {
        let rows=[]
        for (let i=0; i<checks.count; i++) rows.push(checks.itemAt(i).value())
        return rows
    }
    function removeCheck(index) {
        const rows=values()
        const removed=rows.splice(index,1)[0].id
        if (!removed.startsWith("new-")) removedSelectors=removedSelectors.concat([removed])
        selectors=rows
    }
    function moveUp(index) {
        const rows=values()
        rows.splice(index-1,0,rows.splice(index,1)[0])
        selectors=rows
    }
    Connections {
        target: delivery.view
        function onDeliveryReady(value) {
            if(value?.workflow!==name.text) { delivery.result=null; return }
            delivery.result=value
            intent.text=value.intent
            delivery.editing=false
        }
    }
    RowLayout {
        Type { text:Skin.t("Delivery"); font.weight:Font.DemiBold }
        WorkInput {
            id:name
            objectName:"delivery-workflow"
            placeholderText:Skin.t("Workflow ID")
            text:delivery.view.policy?.workflow || delivery.workflows[0] || ""
            onTextChanged:{ delivery.result=null; delivery.editing=false }
        }
        Select {
            visible:delivery.workflows.length>0
            model:delivery.workflows
            currentIndex:model.indexOf(name.text)
            onActivated:i=>name.text=model[i]
        }
        Button {
            text:Skin.t(delivery.view.working ? "Checking…" : "Open delivery")
            objectName:"delivery-open"
            primary:true
            enabled:!!name.text && !delivery.view.working
            onClicked:delivery.submit("open")
        }
    }
    ColumnLayout {
        visible:!!delivery.result
        enabled:!delivery.view.working
        Layout.fillWidth:true
        Type { objectName:"delivery-status"; text:delivery.result?.title || ""; font.weight:Font.DemiBold }
        WorkNote { text:delivery.result?.detail || "" }
        WorkNote { text:delivery.result?.intent || "" ; color:Skin.ink }
        Repeater {
            model:delivery.result?.replacements || []
            delegate:Button {
                required property var modelData
                objectName:"delivery-preview-replacement"
                text:Skin.t("Preview replacement")+" · "+modelData.task+" · #"+modelData.generation
                onClicked:delivery.submit("preview-replacement", modelData)
            }
        }
        ColumnLayout {
            visible:!!delivery.result?.replacement
            Layout.fillWidth:true
            WorkNote { text:delivery.result?.replacement?.detail || ""; mono:true; color:Skin.ink }
            RowLayout {
                Button {
                    text:Skin.t("Accept this manual replacement")
                    objectName:"delivery-accept-replacement"
                    onClicked:{
                        const plan=delivery.result.replacement
                        delivery.submit("accept-replacement",{handle:plan.handle,generation:plan.generation,
                            task:plan.task,replacementProof:plan.proof})
                    }
                }
                Button { text:Skin.t("Cancel"); onClicked:delivery.submit("open") }
            }
        }
        Repeater {
            model:delivery.result?.renew || []
            delegate:Button {
                required property var modelData
                text:Skin.t("Allow new review")+" · "+modelData.task+" · "+Skin.t("after")+" #"+modelData.generation
                onClicked:delivery.submit("renew", modelData)
            }
        }
        Repeater {
            model:delivery.result?.rows || []
            delegate:ColumnLayout {
                id:criterion
                required property var modelData
                property bool expanded:false
                Layout.fillWidth:true
                Button {
                    text:(criterion.expanded ? "−  " : "+  ")+criterion.modelData.title
                    onClicked:criterion.expanded=!criterion.expanded
                }
                WorkNote { text:criterion.modelData.next }
                ColumnLayout {
                    visible:criterion.expanded
                    Layout.fillWidth:true
                    WorkNote { text:criterion.modelData.detail; color:Skin.ink }
                    RowLayout {
                        Button {
                            text:Skin.t(criterion.modelData.removed ? "Restore" : "Edit")
                            onClicked:delivery.edit(criterion.modelData)
                        }
                        Button {
                            text:Skin.t("Mark removed"); visible:!criterion.modelData.removed
                            onClicked:delivery.submit("remove",{id:criterion.modelData.id,intent:delivery.result.intent})
                        }
                        Button {
                            visible:criterion.modelData.canAccept; text:Skin.t("Confirm"); primary:true
                            onClicked:delivery.submit("accept",{id:criterion.modelData.id})
                        }
                        WorkInput { id:reason; placeholderText:Skin.t("Exception reason") }
                        Button {
                            text:Skin.t("Record exception"); enabled:!!reason.text.trim()
                            onClicked:delivery.submit("except",{id:criterion.modelData.id,reason:reason.text})
                        }
                    }
                }
            }
        }
        Button {
            objectName:"delivery-add"; visible:!delivery.editing
            text:Skin.t("+ Criterion"); onClicked:delivery.edit(null)
        }
        ColumnLayout {
            visible:delivery.editing; Layout.fillWidth:true
            WorkInput { id:intent; objectName:"delivery-intent"; placeholderText:Skin.t("Original intent") }
            RowLayout {
                WorkInput { id:key; readOnly:delivery.existing; objectName:"delivery-id"; placeholderText:Skin.t("Stable ID") }
                WorkInput { id:description; objectName:"delivery-text"; placeholderText:Skin.t("Requirement"); Layout.preferredWidth:390 }
            }
            WorkInput { id:tasks; placeholderText:Skin.t("Result task IDs, comma separated") }
            Repeater {
                id: checks
                model: delivery.selectors
                delegate: ColumnLayout {
                    id: selector
                    required property var modelData
                    required property int index
                    Layout.fillWidth: true
                    function value() {
                        return {id:modelData.id,check:check.text,variant:variant.text,
                            test:test.text || null,environment:environment.text || null}
                    }
                    RowLayout {
                        WorkInput { id:check; placeholderText:Skin.t("Check"); text:selector.modelData.check }
                        WorkInput { id:variant; placeholderText:Skin.t("Variant"); text:selector.modelData.variant }
                        WorkInput {
                            id:test; objectName:"delivery-test-"+selector.index
                            placeholderText:Skin.t("Whole check"); text:selector.modelData.test || ""
                        }
                        WorkInput {
                            id:environment; objectName:"delivery-environment-"+selector.index
                            placeholderText:Skin.t("Any environment"); text:selector.modelData.environment || ""
                        }
                        Button { text:Skin.t("Up"); enabled:selector.index>0; onClicked:delivery.moveUp(selector.index) }
                        Button { text:Skin.t("Remove"); onClicked:delivery.removeCheck(selector.index) }
                    }
                    WorkNote {
                        visible:!environment.text
                        text:Skin.t("Any environment can satisfy this check.")
                    }
                }
            }
            Button {
                text:Skin.t("+ Check"); objectName:"delivery-add-check"
                onClicked:delivery.selectors=delivery.values().concat([{
                    id:"new-"+(++delivery.nextSelector),check:"",variant:"default",test:null,environment:null
                }])
            }
            WorkNote {
                visible:delivery.removedSelectors.length>0
                text:Skin.t("Saving removes %1 check(s) and invalidates previous confirmation.").replace("%1",delivery.removedSelectors.length)
            }
            WorkInput { id:reviews; placeholderText:Skin.t("Review task IDs, comma separated") }
            RowLayout {
                Button { text:Skin.t(delivery.mandatory ? "Required" : "Optional"); onClicked:delivery.mandatory=!delivery.mandatory }
                Button { text:Skin.t(delivery.manual ? "Host inspection" : "All checks"); onClicked:delivery.manual=!delivery.manual }
                Button {
                    text:Skin.t("Save criterion"); primary:true; objectName:"delivery-save"
                    onClicked:delivery.submit("save",{id:key.text,intent:intent.text,text:description.text,tasks:tasks.text,
                        selectors:delivery.values(),removedSelectors:delivery.removedSelectors,
                        reviews:reviews.text,manual:delivery.manual,required:delivery.mandatory})
                }
                Button { text:Skin.t("Cancel"); onClicked:delivery.editing=false }
            }
        }
        WorkNote {
            text:Skin.t("Run checks locally with")+" agent-routes coordinate verify --workflow "+name.text+
                " --check unit --variant debug --environment local -- <command>. "+Skin.t("Reopen Delivery to refresh.")
        }
        Rectangle { Layout.fillWidth:true; height:1; color:Skin.hair }
    }
}
