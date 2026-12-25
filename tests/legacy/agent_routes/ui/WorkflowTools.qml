pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Basic as C

C.ScrollView {
    id: page
    required property var view
    property var instructions:null
    property string instructionHost: ""
    readonly property string activeInstructionHost: instructionHost || view.policy?.host || view.overview?.host || "codex"
    onActiveInstructionHostChanged: instructions = null
    property string transferText: ""
    property var transfer: null
    property var slots: []
    property var proposal: null
    property var clients: []
    property var phases: []
    property string first: ""
    property string second: ""
    property string confirmation: ""
    readonly property var runs:view.overview.runs || []
    readonly property var proposals:view.overview.proposals || []
    clip:true; contentWidth:availableWidth
    function recipe(action) {
        const data={action,scope:proposal.scope,version:proposal.version,draft:proposal.draft}
        if(action==="approve") {
            data.body={scope:proposal.scope,when:whenField.text,steps:steps.text,verify:verify.text}
            data.enable={clients,phases}
        }
        if(view.call("recipe",data)) {
            proposal=null; view.refresh(); view.report(Skin.t("Updated project recipe"))
        }
    }
    function compare() {
        const result=view.call("compare",{first,second})
        if(result) view.report(result.comparison.map(r=>r.client+" · "+r.elapsed.toFixed(1)+" s · "+r.effort.sent).join("   /   "))
    }
    ColumnLayout {
        width:page.availableWidth-14
        spacing:12
        ColumnLayout {
            visible:page.view.tab===1; Layout.fillWidth:true
            RowLayout {
                Button {text:Skin.t("Check structure"); objectName:"workflow-check"; onClicked:page.view.check(false)}
                Button {text:Skin.t("Check project plan"); primary:true; visible:!!page.view.root; onClicked:page.view.check(true)}
                Button {text:Skin.t("Clear"); onClicked:{page.view.accepted=[]; page.view.choices={}; page.view.simulation=null}}
            }
            WorkNote { visible:!!page.view.root; text:Skin.t("Project access")+" · "+page.view.root }
            WorkNote { text:Skin.t("Simulation only. Choose one candidate per node and mark results as accepted to test readiness. No models run and no work is reserved.") }
            Repeater {
                model:page.view.tab===1 ? page.view.nodes : []
                delegate: ColumnLayout {
                    id:step
                    required property var modelData
                    readonly property var result:page.view.simulation?.nodes.find(r=>r.task===modelData.id)
                    Layout.fillWidth:true
                    Rectangle {Layout.fillWidth:true; height:1; color:Skin.hair}
                    RowLayout {
                        Type {text:step.modelData.id; font.weight:Font.DemiBold; Layout.fillWidth:true}
                        Type {text:step.result ? Skin.label(step.result.state)+(step.result.missing.length ? " · "+Skin.t("needs")+" "+step.result.missing.join(", ") : "") : ""; color:Skin.accent}
                        Button {
                            text:Skin.t("Accepted"); primary:page.view.accepted.includes(step.modelData.id)
                            onClicked:{page.view.accepted=page.view.toggle(page.view.accepted,step.modelData.id); page.view.simulation=null}
                        }
                    }
                    WorkNote {
                        objectName:"workflow-models-"+step.modelData.id
                        visible:!!step.result?.members || (step.modelData.phase==="review" && step.modelData.owners.includes("route"))
                        text:step.result?.members ? Skin.t(step.modelData.phase==="review" ? "Review team" : "Selected")+" · "+step.result.members.map(k=>{
                            const options=step.result.host_options?.[k]
                            const choices=options ? Object.keys(options).map(m=>m+" ("+options[m].map(v=>Skin.label(v)).join(", ")+")") : []
                            return k+" · "+(options ? Skin.t("Host choice")+" · "+choices.join(", ") : step.result.models?.[k] || Skin.t("Unknown"))
                        }).join("\n") :
                            Skin.t("Choose reviewers for manual review. Mandatory review requires the full route.")
                    }
                    WorkNote {visible:!!step.result?.quota; text:Skin.t(step.result?.quota?.label || "")}
                    WorkChecks {
                        options:step.modelData.owners.filter(k=>k!=="route").concat(step.modelData.alternatives)
                        values:[page.view.choices[step.modelData.id]]
                        label:k=>["self","native"].includes(k) ? Skin.label(k) : page.view.modelName(k,step.modelData)
                        onPicked:k=>{
                            const d=page.view.clone(page.view.choices)
                            if(d[step.modelData.id]===k) delete d[step.modelData.id]
                            else d[step.modelData.id]=k
                            page.view.choices=d; page.view.simulation=null
                        }
                    }
                }
            }
        }
        ColumnLayout {
            visible:page.view.tab===3; Layout.fillWidth:true
            WorkflowDelivery { view:page.view }
            RowLayout {
                Button {text:Skin.t("Reload runs"); onClicked:page.view.refresh()}
                Button {text:Skin.t("Compare accepted results"); enabled:!!page.first && !!page.second; onClicked:page.compare()}
            }
            WorkNote {text:Skin.t(page.runs.length ? "Release only after reconciling with local history. Retry authorizes a new preview and never starts work." : "No recorded attempts for this project.")}
            Repeater {
                model:page.view.tab===3 ? page.runs : []
                delegate:ColumnLayout {
                    id:run
                    required property var modelData
                    readonly property bool retry:["failed","rejected","stale","cancelled"].includes(modelData.state)
                    Layout.fillWidth:true
                    Rectangle {Layout.fillWidth:true; height:1; color:Skin.hair}
                    Type {text:run.modelData.title; font.weight:Font.DemiBold}
                    WorkNote {text:Skin.message(run.modelData.detail)}
                    Button {
                        visible:run.retry || ["unknown","reserved","ready"].includes(run.modelData.state)
                        text:(page.confirmation===run.modelData.handle ? Skin.t("Confirm")+" · " : "")+Skin.t(run.retry ? "Allow retry" : "Release reservation")
                        onClicked:{
                            const handle=run.modelData.handle
                            if(page.confirmation!==handle) {page.confirmation=handle; return}
                            if(page.view.call(run.retry ? "retry" : "release",{handle,generation:run.modelData.generation})) page.view.refresh()
                            page.confirmation=""
                        }
                    }
                    WorkChecks {
                        visible:run.modelData.state==="accepted"; options:["First","Second"]; label:k=>Skin.t(k)
                        values:[page.first===run.modelData.handle ? "First" : "",page.second===run.modelData.handle ? "Second" : ""]
                        onPicked:k=>{ if(k==="First") page.first=run.modelData.handle; else page.second=run.modelData.handle }
                    }
                }
            }
        }
        ColumnLayout {
            visible:page.view.tab===4; Layout.fillWidth:true
            WorkNote { text:Skin.t(page.proposals.length ? "Choose a draft or an approved version. Review all changes before enabling a recipe." : "No project recipes. The coordinating host can propose a draft after a successful result.") }
            Repeater {
                model:page.view.tab===4 ? page.proposals : []
                delegate: Button {
                    required property var modelData
                    text:modelData.scope+" · "+(modelData.draft ? Skin.t("Draft")+" "+modelData.draft.slice(0,8) : "v"+modelData.version+(modelData.active ? " · "+Skin.t("active") : ""))
                    onClicked:{
                        page.proposal=modelData
                        page.clients=[]; page.phases=[]
                        whenField.text=modelData.body.when; steps.text=modelData.body.steps; verify.text=modelData.body.verify
                    }
                }
            }
            ColumnLayout {
                visible:!!page.proposal; Layout.fillWidth:true
                WorkNote { text:page.proposal?.detail || ""; mono:true }
                WorkNote {text:Skin.t("When / steps / verification")}
                WorkInput {id:whenField; placeholderText:Skin.t("When"); readOnly:!page.proposal?.draft}
                WorkInput {id:steps; placeholderText:Skin.t("Steps"); readOnly:!page.proposal?.draft}
                WorkInput {id:verify; placeholderText:Skin.t("Verification"); readOnly:!page.proposal?.draft}
                WorkChecks {
                    visible:!!page.proposal?.draft; options:["codex","hermes","agy","opencode","zai"]; values:page.clients
                    onPicked:k=>page.clients=page.view.toggle(values,k)
                }
                WorkChecks {
                    visible:!!page.proposal?.draft; options:page.view.phases; label:k=>Skin.label(k); values:page.phases
                    onPicked:k=>page.phases=page.view.toggle(values,k)
                }
                RowLayout {
                    visible:!!page.proposal?.draft
                    Button {text:Skin.t("Reject"); onClicked:page.recipe("reject")}
                    Button {text:Skin.t("Approve this text"); primary:true; enabled:!!page.clients.length && !!page.phases.length; onClicked:page.recipe("approve")}
                }
                Button {
                    visible:!page.proposal?.draft; text:Skin.t(page.proposal?.active ? "Disable" : "Restore version")
                    onClicked:page.recipe(page.proposal.active ? "disable" : "rollback")
                }
            }
        }
        ColumnLayout {
            visible:page.view.tab===5; Layout.fillWidth:true
            Type { text:Skin.t("Portable template"); font.weight:Font.DemiBold }
            WorkNote {text:Skin.t("Only structure, owner roles, effort rules and anonymous slots travel. Bind every slot locally. Outcomes, paths, grants, logins, recipes and history stay here.")}
            RowLayout {
                Button {text:Skin.t("Copy template"); onClicked:{
                    const result=page.view.call("export",page.view.document)
                    if(result) {page.view.app.bridge.copyTemplate(JSON.stringify(result)); page.view.report(Skin.t("Copied portable template"))}
                }}
                Button {text:Skin.t("Read from clipboard"); onClicked:{
                    page.transferText=page.view.app.bridge.pastePreset()
                    page.transfer=page.view.call("transfer",{text:page.transferText}); page.slots=[]
                }}
            }
            WorkNote {visible:!!page.transfer; text:(page.transfer?.count || 0)+" "+Skin.t("nodes · choose local integrations")}
            Repeater {
                model:page.transfer?.slots || []
                delegate:RowLayout {
                    id:slot
                    required property int index
                    required property string modelData
                    Type {text:slot.modelData}
                    Select {
                        Layout.fillWidth:true; model:page.view.targets; label:k=>page.view.modelName(k)
                        currentIndex:model.indexOf(page.slots[slot.index])
                        onActivated:i=>{const a=page.slots.slice(); a[slot.index]=model[i]; page.slots=a}
                    }
                }
            }
            Button {
                visible:!!page.transfer; primary:true; text:Skin.t("Open as draft")
                enabled:!!page.transfer && page.transfer.slots.every((v,i)=>!!page.slots[i])
                onClicked:page.view.importDraft({text:page.transferText,bindings:page.slots})
            }
        }
        ColumnLayout {
            visible:page.view.tab===6; Layout.fillWidth:true
            Type { text:Skin.t("Host instructions"); font.weight:Font.DemiBold }
            WorkChecks {
                objectName:"workflow-instructions-host"
                options:["codex","agy","opencode","zcode"]
                values:[page.activeInstructionHost]
                label:k=>page.view.hostName(k)
                onPicked:k=>{ page.instructionHost=k; page.instructions=null }
            }
            WorkNote {
                text:Skin.t(page.activeInstructionHost==="codex"
                    ? "These actions affect the local Codex home and ~/.agents/skills across projects. Installing the skill or attaching the automatic instruction grants no project access. Restart Codex after changes."
                    : "Automatic AGENTS.md instructions and observation hooks are Codex-only and are not written for this host. You can install the shared skill in ~/.agents/skills or invoke MCP tools manually after registering the host.")
            }
            Button {
                objectName:"workflow-preview-instructions"
                text:Skin.t("Preview instructions")
                onClicked:page.instructions=page.view.call("instructions",{host:page.activeInstructionHost})
            }
            WorkNote { text:page.instructions ? page.instructions.skill+(page.instructions.fragment || "") : ""; mono:true }
            Flow {
                visible:!!page.instructions; Layout.fillWidth:true; spacing:6
                Repeater {
                    model:page.instructions?.supports_attach
                        ? [["install","Install skill"],["uninstall","Remove skill"],["attach","Attach auto instruction"],["detach","Detach auto instruction"]]
                        : [["install","Install skill"],["uninstall","Remove skill"]]
                    delegate:Button {
                        required property var modelData
                        objectName:"workflow-instruction-"+modelData[0]
                        text:Skin.t(modelData[1])
                        onClicked:if(page.view.call(modelData[0],{host:page.activeInstructionHost})) page.view.report(Skin.t(modelData[1])+" · "+Skin.t("Done"))
                    }
                }
            }
        }
    }
}
