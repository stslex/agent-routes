pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C
import QtQuick.Layouts

ColumnLayout {
    id: panel
    required property var view
    readonly property var node:view.node
    readonly property var others:view.nodes.filter(n=>n.id!==node?.id).map(n=>n.id)
    function set(key,value) { view.change(key,value) }
    function list(value) { return value.split(",").map(x=>x.trim()).filter(Boolean) }
    RowLayout {
        Type { text:"Template"; color:Skin.quiet }
        WorkInput {
            objectName:"workflow-id"; placeholderText:"Template ID"; text:panel.view.document.graph.id
            onTextEdited:{ const d=panel.view.copy(); d.graph.id=text; panel.view.edit(d) }
        }
    }
    RowLayout {
        Select {
            objectName:"workflow-node-select"
            Layout.fillWidth:true; model:panel.view.nodes.map(n=>n.id)
            currentIndex:panel.view.selected; emptyText:"Select a node"
            onActivated:i=>panel.view.select(i)
        }
        Button {
            text:"Remove"; danger:true; enabled:!!panel.node
            onClicked:panel.set("id",null)
        }
    }
    C.ScrollView {
        id:scroll
        Layout.fillWidth:true; Layout.fillHeight:true
        clip:true
        contentWidth:availableWidth
        visible:!!panel.node
        Connections {
            target:panel.view
            function onSelectedChanged() { scroll.contentItem.contentY=0 }
        }
        ColumnLayout {
            width:scroll.availableWidth-12
            spacing:7
            WorkNote { text:"Node ID and phase" }
            RowLayout {
                WorkInput {
                    id:name
                    objectName:"workflow-node-id"
                    text:panel.node?.id || ""
                    placeholderText:"Unique ID"
                    onEditingFinished:if(panel.node && text!==panel.node.id) {
                        panel.set("id",text)
                        text=Qt.binding(()=>panel.node?.id || "")
                    }
                }
                Select {
                    objectName:"workflow-phase"
                    model:panel.view.phases
                    currentIndex:model.indexOf(panel.node?.phase)
                    onActivated:i=>panel.set("phase",model[i])
                }
            }
            WorkNote { text:"Expected result" }
            component Prose: C.TextArea {
                id:prose
                required property string field
                objectName:"workflow-"+field
                Layout.fillWidth:true; implicitWidth:100
                wrapMode:TextEdit.Wrap; textFormat:TextEdit.PlainText
                color:Skin.ink; placeholderTextColor:Skin.muted
                selectionColor:Skin.accent; selectedTextColor:Skin.contrast
                padding:8; font.pixelSize:13
                text:panel.node?.[field] || ""
                onTextChanged:if(activeFocus && panel.node && text!==panel.node[field]) panel.set(field,text)
                background:Rectangle { radius:7; color:Skin.paper; border.color:prose.activeFocus ? Skin.accent : Skin.hair }
            }
            Prose {field:"outcome"; placeholderText:"What should this node deliver?"}
            WorkNote { text:"Acceptance criteria" }
            Prose {field:"acceptance"; placeholderText:"What evidence is required?"}
            WorkNote { text:"Allowed owners" }
            WorkChecks {
                objectName:"workflow-owners"
                options:["self","native","route"]; values:panel.node?.owners || []
                onPicked:k=>panel.set("owners",panel.view.toggle(values,k))
            }
            WorkNote { text:"Integrations · pick a model to add an alternative. Review uses the full team." }
            Repeater {
                model:Array.from(new Set(panel.view.targets.concat(panel.node?.alternatives || [])))
                delegate: WorkflowModels {
                    required property string modelData
                    view:panel.view; key:modelData
                    included:!!panel.node?.alternatives.includes(key)
                    pinned:panel.node?.models?.[key] || ""
                    onToggle: {
                        if(included) panel.set("alternatives",panel.view.toggle(panel.node.alternatives,key))
                        else panel.view.pinModel(key,"")
                    }
                    onPicked:id=>panel.view.pinModel(key,id)
                }
            }
            Button { text:"+ Integration"; onClicked:panel.view.editSettings("targets","") }
            WorkNote { visible:!!panel.node?.owners.includes("route"); text:"Effort · must fit the recipient policy" }
            WorkChecks {
                visible:!!panel.node?.owners.includes("route")
                options:["inherit","fixed","choose"]; values:[panel.node?.effort]
                onPicked:k=>{ if(k!==panel.node.effort) panel.set("effort",k) }
            }
            WorkChecks {
                visible:!!panel.node?.owners.includes("route") && panel.node?.effort!=="inherit"
                options:panel.view.levels; values:panel.node?.levels || []
                onPicked:k=>panel.set("levels",panel.node.effort==="fixed" ? [k] : panel.view.toggle(values,k))
            }
            WorkNote { text:"Requires accepted results · toggle dependencies" }
            WorkChecks {
                objectName:"workflow-dependencies"
                options:panel.others; values:panel.node?.requires || []
                onPicked:k=>panel.set("requires",panel.view.toggle(values,k))
            }
            WorkNote { visible:review.visible; text:"Independent review of" }
            Select {
                id:review; visible:panel.node?.phase==="review"
                Layout.fillWidth:true; model:panel.others
                currentIndex:model.indexOf(panel.node?.reviews)
                onActivated:i=>panel.set("reviews",model[i])
            }
            WorkNote { text:"Read hints · relative paths separated by commas" }
            WorkInput {
                placeholderText:"e.g. shared/src, docs"; text:panel.node?.reads.join(", ") || ""
                onEditingFinished:if(panel.node) panel.set("reads",panel.list(text))
            }
            WorkNote { visible:writes.visible; text:"Patch paths · implementation only" }
            WorkInput {
                id:writes; visible:panel.node?.phase==="implement" || !!panel.node?.writes.length
                placeholderText:"e.g. shared/src/commonMain"; text:panel.node?.writes.join(", ") || ""
                onEditingFinished:if(panel.node) panel.set("writes",panel.list(text))
            }
            WorkChecks {
                options:["Required","Optional"]; values:[panel.node?.optional ? "Optional" : "Required"]
                onPicked:k=>panel.set("optional",k==="Optional")
            }
        }
    }
    Item {visible:!panel.node; Layout.fillHeight:true}
}
