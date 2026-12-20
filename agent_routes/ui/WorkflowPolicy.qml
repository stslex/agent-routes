pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C
import QtQuick.Layouts

RowLayout {
    id: page
    required property var view
    readonly property var policy: view.policy
    property string target: ""
    readonly property var binding: policy?.targets[target] || null
    readonly property var info: view.overview.catalog?.find(t=>t.integration===target)
    readonly property var destinations: Array.from(new Set(view.targets.concat(Object.keys(policy?.targets || {}))))
    function update(key,value) {
        const d=view.clone(policy)
        d[key]=value
        if(key==="mode") d.workflow=value==="manual" ? view.document.graph.id : null
        view.policy=d
        view.inspection=null
    }
    function bind(key,value) {
        const d=view.clone(policy), b=d.targets[target]
        if(key==="enabled") {
            if(value) d.targets[target]={phases:["investigate"],mode:"inherit",levels:[],preference:0,
                group:info?.budget==="ChatGPT account" ? "chatgpt" : "shared"}
            else delete d.targets[target]
        } else if(key==="limit") d.groups[b.group]=value
        else {
            if(key==="model" && !value) delete b.model
            else b[key]=value
            if(key==="mode") b.levels=[]
        }
        const groups={}
        for(const row of Object.values(d.targets)) groups[row.group]=d.groups[row.group] ?? 1
        d.groups=groups
        view.inspection=null
        view.policy=d
    }
    function submit(approve) {
        const data={policy,graph:view.document.graph,stamp:view.inspection?.stamp}
        const result=view.call(approve ? "confirm-policy" : "review-policy",data)
        if(approve && result) {view.refresh(true); view.report("Approved locally · "+result.approved)}
        else view.inspection=result
    }
    function control(action) {
        if(view.call(action)) { view.refresh(true); view.report("Coordination · "+view.overview.status) }
    }
    component NumberEntry: WorkInput {
        validator:IntValidator {bottom:1; top:2147483647}
        signal changed(int value)
        onTextEdited:changed(acceptableInput ? Number(text) : 0)
    }
    WorkNote { visible:!page.policy; text:"Register a Git root in Projects before configuring a policy." }
    C.ScrollView {
        id:left
        visible:!!page.policy; clip:true; contentWidth:availableWidth
        Layout.fillHeight:true; Layout.preferredWidth:page.width*.44
        ColumnLayout {
            width:left.availableWidth-14
            spacing:8
            Type { text:"Project consent"; font.weight:Font.DemiBold }
            WorkChecks {
                objectName:"workflow-mode"; options:["manual","auto"]; values:[page.policy?.mode]
                onPicked:k=>{ if(k!==page.policy.mode) page.update("mode",k) }
            }
            WorkInput {
                visible:page.policy?.mode==="manual"; placeholderText:"Single workflow ID"
                text:page.policy?.workflow || ""
                onTextEdited:page.update("workflow",text)
            }
            WorkNote {text:page.policy?.mode==="auto" ? "Future tasks for this root and Codex until paused or revoked." : "One named workflow on explicit request."}
            WorkChecks {
                options:["managed","hybrid"]; values:[page.policy?.native]
                onPicked:k=>page.update("native",k)
            }
            WorkNote { text:"Managed excludes native by host instruction. Hybrid requires registration before use." }
            WorkChecks {
                options:["Any plan","Bind saved template"]
                values:[page.policy?.graph ? "Bind saved template" : "Any plan"]
                onPicked:k=>page.update("graph",k==="Any plan" ? null : page.view.document.graph.id)
            }
            WorkNote { visible:!!page.policy?.graph; text:"Template · "+(page.policy?.graph || "")+" · save changes first" }
            WorkNote {
                visible:!page.policy?.graph && page.view.nodes.some(n=>!!n.models)
                text:"Bind the saved template to use its node models. Any plan uses policy and route defaults."
                color:Skin.accent
            }
            WorkNote { text:"Concurrent workers  /  calls per workflow" }
            RowLayout {
                NumberEntry { text:String(page.policy?.parallel || ""); placeholderText:"Parallel"; onChanged:v=>page.update("parallel",v) }
                NumberEntry { text:String(page.policy?.calls || ""); placeholderText:"Calls"; onChanged:v=>page.update("calls",v) }
            }
            WorkNote { text:"Permitted routes" }
            WorkChecks {
                options:Array.from(new Set(Object.keys(page.view.app.cfg.routes).concat(values)))
                values:page.policy?.routes || []
                label:k=>k+" · "+(page.view.app.cfg.routes[k]?.review_policy || "missing")
                onPicked:k=>page.update("routes",page.view.toggle(values,k))
            }
            WorkNote { text:"Approved project recipes" }
            WorkChecks {
                values:page.policy?.recipes || []
                options:Array.from(new Set((page.view.overview.proposals || []).filter(r=>r.active).map(r=>r.scope).concat(values)))
                onPicked:k=>page.update("recipes",page.view.toggle(values,k))
            }
            RowLayout {
                Button { text:"Pause"; onClicked:page.control("pause") }
                Button { text:"Resume"; onClicked:page.control("resume") }
                Button { text:"Revoke"; danger:true; onClicked:page.control("revoke") }
            }
        }
    }
    Rectangle { width:1; Layout.fillHeight:true; color:Skin.hair }
    ColumnLayout {
        visible:!!page.policy
        Layout.fillWidth:true; Layout.fillHeight:true
        Type { text:page.view.inspection ? "Review before approval" : "Recipients and limits"; font.weight:Font.DemiBold }
        C.ScrollView {
            id:right
            clip:true; contentWidth:availableWidth
            Layout.fillHeight:true; Layout.fillWidth:true
            ColumnLayout {
                width:right.availableWidth-12
                spacing:8
                WorkNote { visible:!!page.view.inspection; text:page.view.inspection?.text || ""; color:Skin.ink }
                ColumnLayout {
                    visible:!page.view.inspection; Layout.fillWidth:true; spacing:8
                    Repeater {
                        model:page.destinations
                        delegate: WorkflowModels {
                            required property string modelData
                            view:page.view; key:modelData; forPolicy:true
                            included:!!page.policy?.targets[key]
                            pinned:page.policy?.targets[key]?.model || ""
                            current:page.target===key
                            onToggle:page.target=key
                            onPicked:id=>{
                                page.target=key
                                if(!page.binding) page.bind("enabled",true)
                                page.bind("model",id)
                            }
                        }
                    }
                    WorkNote {
                        text:page.info ? page.view.modelName(page.target)+" · "+page.info.budget+"\n"+
                             "Integration default · "+page.info.freshness+" · "+page.info.availability+" · effort "+(page.info.supported.join(", ") || "unknown")+
                            (page.info.issue ? "\n"+page.info.issue : "") : "Select an integration to configure it."
                    }
                    RowLayout {
                        Button {text:"+ Integration"; onClicked:page.view.editSettings("targets","")}
                        Button {text:"Edit defaults"; enabled:!!page.info; onClicked:page.view.editSettings("targets",page.target)}
                        Button {text:"Grants"; onClicked:page.view.editSettings("projects",page.view.root)}
                    }
                    Button {
                        objectName:"workflow-include"; visible:!!page.target
                        text:page.binding ? "Remove "+page.target : "Include "+page.target
                        onClicked:page.bind("enabled",!page.binding)
                    }
                    ColumnLayout {
                        visible:!!page.binding; Layout.fillWidth:true; spacing:8
                        WorkNote {text:"Phases"}
                        WorkChecks {
                            options:page.view.phases; values:page.binding?.phases || []
                            onPicked:k=>page.bind("phases",page.view.toggle(values,k))
                        }
                        WorkNote {text:"Budget group  /  shared limit  /  preference (0–100)"}
                        RowLayout {
                            WorkInput {
                                text:page.binding?.group || ""; placeholderText:"Group"
                                enabled:page.info?.budget!=="ChatGPT account"
                                onTextEdited:page.bind("group",text)
                            }
                            NumberEntry {
                                text:String(page.policy?.groups[page.binding?.group] || "")
                                placeholderText:"Limit"; onChanged:v=>page.bind("limit",v)
                            }
                            WorkInput {
                                text:String(page.binding?.preference ?? 0)
                                validator:IntValidator { bottom:0; top:100 }
                                placeholderText:"Rank"; onTextEdited:page.bind("preference",Number(text))
                            }
                        }
                        WorkChecks {
                            options:["inherit","fixed","choose"]; values:[page.binding?.mode]
                            onPicked:k=>{if(k!==page.binding.mode) page.bind("mode",k)}
                        }
                        WorkChecks {
                            visible:page.binding?.mode!=="inherit"
                            options:page.view.levels; values:page.binding?.levels || []
                            onPicked:k=>page.bind("levels",page.binding.mode==="fixed" ? [k] : page.view.toggle(values,k))
                        }
                        WorkNote { text:"Choose requires a verified level at preview. Unknown capabilities cannot be selected by the host." }
                    }
                }
            }
        }
        RowLayout {
            Button { text:"Reload"; onClicked:page.view.refresh(true) }
            Button { text:page.view.inspection ? "Edit" : "Review changes"; objectName:"workflow-inspect"
                onClicked:{ if(page.view.inspection) page.view.inspection=null; else {page.submit(false); right.contentItem.contentY=0} } }
            Button { visible:!!page.view.inspection; text:"Approve locally"; primary:true
                objectName:"workflow-approve"; onClicked:page.submit(true) }
        }
    }
}
