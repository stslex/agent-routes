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
        if(key==="graph") {
            if(value && !view.savedKey) {
                view.report(Skin.t("Save a complete workflow before binding it."),true)
                return
            }
            if(value) d.library=view.savedKey
            else delete d.library
            if(value && d.mode==="manual") d.workflow=value
        }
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
    function describe(value) {
        if (!value) return Skin.t("Off")
        const rows = [
            [Skin.label(value.mode), value.workflow, Skin.label(value.native)].filter(Boolean).join(" · "),
            Skin.t("Simultaneous workers") + " · " + value.parallel + "     " + Skin.t("Calls per workflow") + " · " + value.calls,
            value.library ? Skin.t("Library")+" · $workflow-"+value.graph :
                value.graph ? Skin.t("Project template")+" · "+value.graph : Skin.t("Any valid plan"),
            Skin.t("Routes") + " · " + (value.routes.join(", ") || Skin.t("None")),
            Skin.t("Recipes") + " · " + (value.recipes.join(", ") || Skin.t("None"))
        ]
        for (const key of Object.keys(value.targets).sort()) {
            const entry = value.targets[key]
            rows.push([key, entry.model || Skin.t("route default"), entry.phases.map(k => Skin.label(k)).join(", "),
                [entry.mode, ...entry.levels].map(k => Skin.label(k)).join(" / "),
                entry.group + " × " + value.groups[entry.group], Skin.t("Preference") + " " + entry.preference].join(" · "))
        }
        return rows.join("\n")
    }
    function preview(info) {
        if (!info) return ""
        const rows = [info.project, Skin.t("Currently saved"), describe(info.current), "",
            Skin.t("Proposed"), describe(info.proposed), ""]
        if(info.revision) rows.push(Skin.t("Graph revision")+" · "+info.revision.slice(0,12))
        const keys = Object.keys(info.recipients).sort()
        if (keys.length) rows.push(Skin.t("Recipients"))
        for (const key of keys) rows.push(key + " · " + info.recipients[key])
        rows.push("", Skin.t("Data access"), Skin.t(info.scope))
        return rows.join("\n")
    }
    function submit(approve) {
        const data={policy,graph:view.document.graph,stamp:view.inspection?.stamp}
        const result=view.call(approve ? "confirm-policy" : "review-policy",data)
        if(approve && result) {view.refresh(true); view.report(Skin.t("Approved locally")+" · "+result.approved)}
        else view.inspection=result
    }
    function control(action) {
        if(view.call(action)) { view.refresh(true); view.report(Skin.t("Coordination")+" · "+Skin.label(view.overview.status)) }
    }
    component NumberEntry: WorkInput {
        validator:IntValidator {bottom:1; top:2147483647}
        signal changed(int value)
        onTextEdited:changed(acceptableInput ? Number(text) : 0)
    }
    WorkNote { visible:!page.policy; text:Skin.t("Register a Git root in Projects before configuring a policy.") }
    C.ScrollView {
        id:left
        visible:!!page.policy; clip:true; contentWidth:availableWidth
        Layout.fillHeight:true; Layout.preferredWidth:page.width*.44
        ColumnLayout {
            width:left.availableWidth-14
            spacing:8
            Type { text:Skin.t("Project consent"); font.weight:Font.DemiBold }
            WorkChecks {
                objectName:"workflow-mode"; label:k=>Skin.label(k); options:["manual","auto"]; values:[page.policy?.mode]
                onPicked:k=>{ if(k!==page.policy.mode) page.update("mode",k) }
            }
            RowLayout {
                visible:page.policy?.mode==="manual"
                Type {text:Skin.t("Run ID"); color:Skin.quiet}
                WorkInput {
                    placeholderText:Skin.t("Run ID")
                    text:page.policy?.workflow || ""
                    onTextEdited:page.update("workflow",text)
                }
            }
            WorkNote {text:Skin.t(page.policy?.mode==="auto" ? "Future tasks for this root and Codex until paused or revoked." : "Use a new run ID for a different task. The workflow command stays the same.")}
            WorkChecks {
                label:k=>Skin.label(k); options:["managed","hybrid"]; values:[page.policy?.native]
                onPicked:k=>page.update("native",k)
            }
            WorkNote { text:Skin.t("Managed excludes native by host instruction. Hybrid requires registration before use.") }
            WorkChecks {
                label:k=>Skin.label(k); options:["Any plan","Bind saved template"]
                values:[page.policy?.graph ? "Bind saved template" : "Any plan"]
                onPicked:k=>page.update("graph",k==="Any plan" ? null : page.view.document.graph.id)
            }
            WorkNote { visible:!!page.policy?.graph; text:Skin.t(page.policy?.library ? "Library" : "Project template")+" · "+(page.policy?.graph || "") }
            WorkNote {
                visible:!page.policy?.graph && page.view.nodes.some(n=>!!n.models)
                text:Skin.t("Bind the saved template to use its node models. Any plan uses policy and route defaults.")
                color:Skin.accent
            }
            WorkNote { text:Skin.t("Concurrent workers  /  calls per workflow") }
            RowLayout {
                NumberEntry { text:String(page.policy?.parallel || ""); placeholderText:Skin.t("Parallel"); onChanged:v=>page.update("parallel",v) }
                NumberEntry { text:String(page.policy?.calls || ""); placeholderText:Skin.t("Calls"); onChanged:v=>page.update("calls",v) }
            }
            WorkNote { text:Skin.t("Permitted routes") }
            WorkChecks {
                options:Array.from(new Set(Object.keys(page.view.app.cfg.routes).concat(values)))
                values:page.policy?.routes || []
                label:k=>k+" · "+Skin.label(page.view.app.cfg.routes[k]?.review_policy || "missing")
                onPicked:k=>page.update("routes",page.view.toggle(values,k))
            }
            WorkNote { text:Skin.t("Approved project recipes") }
            WorkChecks {
                values:page.policy?.recipes || []
                options:Array.from(new Set((page.view.overview.proposals || []).filter(r=>r.active).map(r=>r.scope).concat(values)))
                onPicked:k=>page.update("recipes",page.view.toggle(values,k))
            }
            RowLayout {
                Button { text:Skin.t("Pause"); onClicked:page.control("pause") }
                Button { text:Skin.t("Resume"); onClicked:page.control("resume") }
                Button { text:Skin.t("Revoke"); danger:true; onClicked:page.control("revoke") }
            }
        }
    }
    Rectangle { width:1; Layout.fillHeight:true; color:Skin.hair }
    ColumnLayout {
        visible:!!page.policy
        Layout.fillWidth:true; Layout.fillHeight:true
        Type { text:Skin.t(page.view.inspection ? "Review before approval" : "Recipients and limits"); font.weight:Font.DemiBold }
        C.ScrollView {
            id:right
            clip:true; contentWidth:availableWidth
            Layout.fillHeight:true; Layout.fillWidth:true
            ColumnLayout {
                width:right.availableWidth-12
                spacing:8
                WorkNote {
                    objectName: "workflow-policy-preview"
                    visible: !!page.view.inspection; text: page.preview(page.view.inspection)
                    textFormat: Text.PlainText; color: Skin.ink
                }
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
                             Skin.t("Integration default")+" · "+page.info.freshness+" · "+page.info.availability+" · "+Skin.t("Effort")+" · "+(page.info.supported.map(k=>Skin.label(k)).join(", ") || Skin.t("unknown"))+
                            (page.info.issue ? "\n"+page.info.issue : "") : Skin.t("Select an integration to configure it.")
                    }
                    RowLayout {
                        Button {text:Skin.t("+ Integration"); onClicked:page.view.editSettings("targets","")}
                        Button {text:Skin.t("Edit defaults"); enabled:!!page.info; onClicked:page.view.editSettings("targets",page.target)}
                        Button {text:Skin.t("Grants"); onClicked:page.view.editSettings("projects",page.view.root)}
                    }
                    Button {
                        objectName:"workflow-include"; visible:!!page.target
                        text:Skin.t(page.binding ? "Remove" : "Include")+" "+page.target
                        onClicked:page.bind("enabled",!page.binding)
                    }
                    ColumnLayout {
                        visible:!!page.binding; Layout.fillWidth:true; spacing:8
                        WorkNote {text:Skin.t("Phases")}
                        WorkChecks {
                            label:k=>Skin.label(k); options:page.view.phases; values:page.binding?.phases || []
                            onPicked:k=>page.bind("phases",page.view.toggle(values,k))
                        }
                        WorkNote {text:Skin.t("Budget group  /  shared limit  /  preference (0–100)")}
                        RowLayout {
                            WorkInput {
                                text:page.binding?.group || ""; placeholderText:Skin.t("Group")
                                enabled:page.info?.budget!=="ChatGPT account"
                                onTextEdited:page.bind("group",text)
                            }
                            NumberEntry {
                                text:String(page.policy?.groups[page.binding?.group] || "")
                                placeholderText:Skin.t("Limit"); onChanged:v=>page.bind("limit",v)
                            }
                            WorkInput {
                                text:String(page.binding?.preference ?? 0)
                                validator:IntValidator { bottom:0; top:100 }
                                placeholderText:Skin.t("Rank"); onTextEdited:page.bind("preference",Number(text))
                            }
                        }
                        WorkChecks {
                            label:k=>Skin.label(k); options:["inherit","fixed","choose"]; values:[page.binding?.mode]
                            onPicked:k=>{if(k!==page.binding.mode) page.bind("mode",k)}
                        }
                        WorkChecks {
                            visible:page.binding?.mode!=="inherit"
                            label:k=>Skin.label(k); options:page.view.levels; values:page.binding?.levels || []
                            onPicked:k=>page.bind("levels",page.binding.mode==="fixed" ? [k] : page.view.toggle(values,k))
                        }
                        WorkNote { text:Skin.t("Choose requires a verified level at preview. Unknown capabilities cannot be selected by the host.") }
                    }
                }
            }
        }
        RowLayout {
            Button { text:Skin.t("Reload"); onClicked:page.view.refresh(true) }
            Button { text:Skin.t(page.view.inspection ? "Edit" : "Review changes"); objectName:"workflow-inspect"
                onClicked:{ if(page.view.inspection) page.view.inspection=null; else {page.submit(false); right.contentItem.contentY=0} } }
            Button { visible:!!page.view.inspection; text:Skin.t("Approve locally"); primary:true
                objectName:"workflow-approve"; onClicked:page.submit(true) }
        }
    }
}
