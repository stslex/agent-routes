pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C
import QtQuick.Layouts

C.Popup {
    id: view
    required property var app
    objectName: "workflow-editor"
    parent: C.Overlay.overlay
    width: parent.width - 24
    height: parent.height - 24
    anchors.centerIn: parent
    modal: true
    focus: true
    closePolicy: C.Popup.NoAutoClose
    padding: 14
    background: Rectangle { radius: 15; color: Skin.base; border.color: Skin.hair }
    readonly property string savedID: library.current?.id || ""
    property bool browsing: true
    property bool returning: false
    property var document: blank()
    property var past: []
    property var future: []
    property int selected: -1
    property string source: ""
    property string replacing: ""
    property real zoom: 1
    property string feedback: ""
    property bool failure: false
    property int tab: 0
    readonly property var listings: app.listings
    property var overview: ({})
    property var policy: null
    property var inspection: null
    property var choices: ({})
    property var accepted: []
    property var simulation: null
    property string root: ""
    readonly property bool anyProject: root.startsWith("@workflow:")
    readonly property bool canUseAnyProject: library.ready && !!library.current?.installed
    readonly property var nodes: document.graph.nodes
    readonly property var node: nodes[selected] || null
    readonly property var targets: Object.keys(app.cfg.targets)
    readonly property var levels: ["low","medium","high","xhigh","max","default"]
    readonly property var phases: ["investigate","implement","review"]
    function blank() { return {graph:{version:1,id:"workflow",nodes:[]},layout:{}} }
    function hostName(id) {
        return ({codex:"Codex", agy:"Antigravity", opencode:"OpenCode 2", zcode:"ZCode · Z.ai"})[id] || id || ""
    }
    function clone(obj) { return JSON.parse(JSON.stringify(obj)) }
    function copy() { return clone(document) }
    function toggle(list,k) { return list.includes(k) ? list.filter(v=>v!==k) : list.concat([k]) }
    function routeModel(k) {
        const routes=(policy?.routes || []).map(r=>app.cfg.routes[r]).filter(r=>r?.members.includes(k))
        const target=app.cfg.targets[k]
        const base=target?.host_choice ? Skin.t("Host choice") : target?.model || Skin.t("Unbound model")
        const ids=routes.map(r=>r.host_choice ? Skin.t("Host choice") : r.member_models?.[k] || base)
        return ids.length ? Array.from(new Set(ids)).join(" / ") : base
    }
    function inherited(k, usePolicy) {
        if(usePolicy && policy?.targets[k]?.model) return Skin.t("From policy")+" · "+policy.targets[k].model
        const route=(policy?.routes || []).some(r=>app.cfg.routes[r]?.members.includes(k))
        return Skin.t(route ? "From route" : "From integration")+" · "+routeModel(k)
    }
    function modelName(k, step) {
        const t=app.cfg.targets[k]
        const id=step?.models?.[k] || policy?.targets[k]?.model || routeModel(k)
        return t ? k+"  ·  "+id+"  /  "+t.kind : k+"  ·  "+Skin.t("Unbound")
    }
    function duplicateCandidate(key) {
        const id = app.copyId(key, nodes.reduce((ids, n) => ids.concat(n.alternatives), []))
        const error = app.bridge.saveEntry("targets", id, "add", app.cfg.targets[key])
        if (error) { report(Skin.message(error), true); return }
        refresh()
        pinModel(id, "")
        report(Skin.t("Add the new integration to a route and check project permissions."))
    }
    function pinModel(k, id) {
        const d=copy(), n=d.graph.nodes[selected]
        if(!n.owners.includes("route")) n.owners.push("route")
        if(!n.alternatives.includes(k)) {
            n.alternatives.push(k)
            app.refreshOptions(k)
        }
        if(id) n.models=Object.assign({}, n.models || {}, {[k]:id})
        else if(n.models) {
            delete n.models[k]
            if(!Object.keys(n.models).length) delete n.models
        }
        edit(d)
    }
    function report(text,bad=false) { feedback=text; failure=bad }
    function edit(doc) {
        if (JSON.stringify(doc)===JSON.stringify(document)) return
        past = past.slice(-79).concat([document])
        future = []
        show(doc)
    }
    function show(doc) {
        const changed=JSON.stringify(document.graph)!==JSON.stringify(doc.graph)
        document = doc
        if(changed) {
            inspection=null; simulation=null
            accepted=accepted.filter(k=>nodes.some(n=>n.id===k))
            const next={}
            for(const n of nodes) if(choices[n.id] && n.owners.concat(n.alternatives).includes(choices[n.id]))
                next[n.id]=choices[n.id]
            choices=next
        }
        source = ""; replacing = ""
        select(Math.min(selected, nodes.length-1))
        report("")
    }
    function undo() {
        if (!past.length) return
        future = future.concat([document])
        const next = past[past.length-1]
        past = past.slice(0,-1)
        show(next)
    }
    function redo() {
        if (!future.length) return
        past = past.concat([document])
        const next = future[future.length-1]
        future = future.slice(0,-1)
        show(next)
    }
    // Let the inspector and toolbar settle before measuring the viewport.
    Timer { id: fitAfterLayout; interval: 16; onTriggered: board.showSelection() }
    function fit() { board.fit() }
    function select(i) { selected=i }
    function addNode() {
        browsing=false
        const d=copy()
        let i=nodes.length+1
        while(nodes.some(n=>n.id==="task-"+i)) ++i
        d.graph.nodes.push({id:"task-"+i,outcome:"",acceptance:"",owners:["self"],optional:false,
                            phase:"investigate",alternatives:[],requires:[],reads:[],writes:[],
                            effort:"inherit",levels:[],reviews:null})
        edit(d); select(nodes.length-1); inspector.section=0; fitAfterLayout.restart()
    }
    function change(key,value) {
        if(!node) return
        const d=copy(), n=d.graph.nodes[selected], old=n.id
        if (key==="id" && old!==value) {
            if(value!==null && (!/^[a-z][a-z0-9-]{0,39}$/.test(value) || nodes.some(x=>x.id===value))) {
                report(Skin.t("Choose a unique lowercase ID, up to 40 letters, digits or hyphens."),true)
                return
            }
            for(const x of d.graph.nodes) {
                x.requires=x.requires.map(id=>id===old ? value : id).filter(Boolean)
                if(x.reviews===old) x.reviews=value
            }
            if(value && d.layout[old]) d.layout[value]=d.layout[old]
            delete d.layout[old]
            if(!value) d.graph.nodes.splice(selected,1)
        }
        n[key]=value
        if(key==="host_paths" && value) n.writes=[]
        if((key==="phase" && value!=="implement") || (key==="host_paths" && !value)) delete n.host_paths
        if(key==="effort") n.levels=[]
        if(key==="phase" && value!=="review") n.reviews=null
        if(key==="reviews" && value && !n.requires.includes(value)) n.requires.push(value)
        if(key==="requires" && !value.includes(n.reviews)) n.reviews=null
        if(key==="owners" && !value.includes("route")) {
            n.alternatives=[]; n.effort="inherit"; n.levels=[]
        }
        if(n.models) {
            for(const k of Object.keys(n.models)) if(!n.alternatives.includes(k)) delete n.models[k]
            if(!Object.keys(n.models).length) delete n.models
        }
        edit(d)
    }
    function link(from,to,old) {
        if (!from || !to || from===to) { report(Skin.t("Choose two different nodes."),true); return }
        const d=copy(), dest=d.graph.nodes.find(n=>n.id===to)
        if(!dest || !nodes.some(n=>n.id===from)) return
        if(old && old!==to) disconnect(d,from,old)
        if (!dest.requires.includes(from)) dest.requires.push(from)
        if(dest.phase==="review" && !dest.reviews) dest.reviews=from
        edit(d); source=""; replacing=""
    }
    function disconnect(d,from,to) {
        const n=d.graph.nodes.find(n=>n.id===to)
        n.requires=n.requires.filter(k=>k!==from)
        if(n.reviews===from) n.reviews=null
    }
    function unlink(from,to) {
        const d=copy()
        disconnect(d,from,to)
        edit(d)
    }
    property bool working:false
    property var verifyingPolicy: null
    signal deliveryReady(var value)
    function startOperation(op, body) {
        if(working) return
        working=true
        verifyingPolicy = op==="verify-account" ? policy : null
        report(Skin.t(op==="verify-account" ? "Checking Antigravity sign-in…" :
                      op==="quota-refresh" ? "Reading Codex quota…" : "Checking current inputs…"))
        app.bridge.coordinateAsync(root,op,JSON.stringify(body))
    }
    Connections {
        target:view.app.bridge
        function onCoordinateReady(project,operation,response) {
            view.working=false
            if(project!==view.root || !view.opened) return
            if(response.error) {
                if(operation==="delivery-panel") view.deliveryReady(null)
                view.report(Skin.message(response.error),true)
                return
            }
            const result=JSON.parse(response.value)
            if(operation==="verify-account") {
                if(view.policy!==view.verifyingPolicy || !view.policy?.targets[result.integration]) {
                    view.report(Skin.t("Policy changed. Verify the account again."), true)
                    return
                }
                const next=view.clone(view.policy)
                next.targets[result.integration].keyring_account=result.keyring_account
                view.inspection=null
                view.policy=next
                view.report(Skin.t("Account verified. Review changes before approval."))
            } else if(operation==="delivery-panel") {
                view.deliveryReady(result)
                view.report(Skin.t("Checked locally"))
            } else {
                view.refresh()
                view.report(result.label)
            }
        }
    }
    function call(op,body) {
        const global=op.startsWith("library-") || ["structure","export","demo","transfer"].includes(op)
        const result=app.bridge.coordinate(global ? "" : root,op,typeof body==="string" ? body : JSON.stringify(body || {}))
        if (result.error) { report(Skin.message(result.error),true); return null }
        return JSON.parse(result.value)
    }
    function refresh(resetPolicy=false) {
        deliveryReady(null)
        inspection=null
        if(resetPolicy || simulation?.bound_to_policy) simulation=null
        app.listings=app.bridge.modelOptions()
        overview=root ? (call("overview") || ({})) : ({})
        if(resetPolicy || !policy) policy=overview.policy || null
    }
    function resetDocument(doc) {
        root=""; policy=null; overview={}
        past=[]; future=[]; inspection=null
        show(doc)
        choices={}; accepted=[]; simulation=null
        tab=0; inspector.section=0; select(nodes.length ? 0 : -1)
        fitAfterLayout.restart()
    }
    function request(op, body) {
        if(op==="save") { library.save(); return }
        if(op==="load" && library.current) { library.openItem(library.current); return }
        const result=call(op,body)
        if(!result) return
        if(op==="demo" || op==="transfer") {
            result.graph.id=library.unique(result.graph.id)
            library.replace({graph:result.graph,layout:result.layout},null,true)
            if(op==="transfer") report(Skin.t("Fill in outcomes and acceptance criteria. Check patch paths for each implementation."))
        }
    }
    function importDraft(body) { library.guard(()=>request("transfer",body)) }
    function check(bound) {
        simulation=call(bound ? "check" : "structure",{graph:document.graph,accepted,choices})
        if(simulation) report(Skin.t(simulation.notice || "Valid against the approved policy · no workers started"))
    }
    function editSettings(group,key) {
        returning=true
        app.workflowSettings(group,key)
    }
    onClosed: deliveryReady(null)
    onAboutToShow: if(!returning || !Object.keys(app.cfg.projects).includes(root)) root=""
    onOpened: {
        if(!returning) {
            library.replace(blank())
            library.show()
        }
        returning=false
        refresh(!policy)
    }
    onRootChanged: {
        // Destroy project-bound forms, including any pending recipe action.
        report("")
        policy=null; overview={}; inspection=null; simulation=null
        if(opened) refresh(true)
    }
    onTabChanged: {
        if(tab!==2 && anyProject) root=""
        report(""); if(tab>0) browsing=false; if(tab>1) refresh()
    }
    onCanUseAnyProjectChanged: if(!canUseAnyProject && anyProject) root=""
    onSavedIDChanged: if(anyProject && root!=="@workflow:"+savedID) root=""
    contentItem: ColumnLayout {
        spacing: 9
        WorkflowLibrary {
            id:library; view:view; objectName:"workflow-library"
            visible:view.browsing
            Layout.fillWidth:true; Layout.fillHeight:true
        }
        RowLayout {
            visible:!view.browsing
            Button {
                objectName:"workflow-back"
                text:"‹  "+Skin.t("Library")
                onClicked:library.guard(()=>library.show())
            }
            Type { text:Skin.t("Name"); color:Skin.quiet }
            WorkInput {
                id:titleField
                objectName:"workflow-name"; text:library.name; maximumLength:65
                placeholderText:Skin.t("Workflow name")
                onTextEdited:library.name=text
            }
            Type { text:"$workflow-"; mono:true; color:Skin.quiet }
            WorkInput {
                objectName:"workflow-id"
                Layout.preferredWidth:142; Layout.fillWidth:false; maximumLength:40
                placeholderText:Skin.t("From name"); text:view.document.graph.id
                onTextEdited:{ const d=view.copy(); d.graph.id=text; view.edit(d) }
            }
            Type {
                text:Skin.t(library.dirty ? "Unsaved" : library.current?.draft ? "Draft" : "Saved")
                visible:library.dirty || !!library.current
                color:Skin.quiet
            }
            Button { objectName:"workflow-save"; text:Skin.t("Save"); primary:true; onClicked:library.save() }
            Button { text:Skin.t("Close"); onClicked:library.guard(()=>view.close()) }
        }
        RowLayout {
            visible:!view.browsing && view.tab===0
            Button {
                objectName:"workflow-install"; visible:library.ready
                text:Skin.t(library.current?.needsUpdate ? "Update command" : library.current?.installed ? "Copy command" : "Install command")
                onClicked:library.current.installed && !library.current.needsUpdate ? library.copy(library.current) : library.install(library.current)
            }
            Type {
                visible:!library.ready
                text:Skin.t(library.current?.draft ? "Complete the draft and check the plan." : "Save the workflow to install its command.")
                color:Skin.quiet
            }
        }
        RowLayout {
            visible:!view.browsing
            spacing:4
            Repeater {
                model:["Graph","Check plan","Policy","Runs","Recipes","Transfer","Host"]
                delegate: Button {
                    required property int index
                    required property string modelData
                    text:Skin.t(modelData); primary:view.tab===index
                    objectName:"workflow-tab-"+index
                    onClicked:view.tab=index
                }
            }
            Item { Layout.fillWidth:true }
            Type {
                objectName:"workflow-status"
                visible:view.tab>=2 && view.tab<=4 && !!view.root
                Layout.maximumWidth:Math.max(80,view.width-548)
                text:(view.hostName(view.overview.host) || Skin.t("Coordination"))+"  ·  "+Skin.message(Skin.label(view.overview.status || "off"))
                showFull:true; color:Skin.quiet
            }
        }
        RowLayout {
            visible:!view.browsing && view.tab>=2 && view.tab<=4
            Type {text:Skin.t("Project access"); color:Skin.quiet}
            Select {
                objectName:"workflow-access-project"
                Layout.fillWidth:true
                model:[Skin.t("Choose a root")].concat(Object.keys(view.app.cfg.projects).sort(),
                    view.tab===2 && view.canUseAnyProject ? ["@workflow:"+view.savedID] : [])
                label:k=>String(k).startsWith("@workflow:") ? Skin.t("Any project") : k
                currentIndex:view.root ? model.indexOf(view.root) : 0
                onActivated:i=>view.root=i>0 ? model[i] : ""
            }
        }
        WorkNote {
            visible:!view.browsing && view.tab===2
            text:Skin.t("Workers read the full filtered tree, including untracked files. Paths limit patches only. Codex login shares ChatGPT quota. Native control relies on host instructions.")
        }
        RowLayout {
            visible:!view.browsing && view.tab===0
            Layout.fillWidth:true; Layout.fillHeight:true
            WorkflowBoard {
                id: board; objectName: "workflow-board"; view: view
                language: Skin.language; tint: key => Skin.tint(key)
                Layout.fillHeight: true; Layout.fillWidth: true
            }
            Rectangle { Layout.fillHeight:true; width:1; color:Skin.hair }
            WorkflowNode {
                id: inspector
                view:view
                Layout.preferredWidth:Math.min(385, view.width*.39)
                Layout.maximumWidth:Math.min(385, view.width*.39)
                Layout.fillHeight:true
            }
        }
        Loader {
            Layout.fillWidth:true; Layout.fillHeight:true
            visible:active; active:!view.browsing && view.tab!==0
            // Drop project-specific selection, confirmations and pending recipes.
            id: toolLoader
            Connections {
                target: view
                function onRootChanged() {
                    if(view.tab>=2 && view.tab<=4) {
                        toolLoader.sourceComponent=null
                        toolLoader.sourceComponent=Qt.binding(()=>view.tab===2 ? policyPage : toolsPage)
                    }
                }
            }
            sourceComponent: view.tab===2 ? policyPage : toolsPage
        }
        Component { id:policyPage; WorkflowPolicy { view:view } }
        Component { id:toolsPage; WorkflowTools { view:view } }
        RowLayout {
            visible:!!view.feedback
            Layout.fillWidth:true
            C.ScrollView {
                id:messageArea
                Layout.fillWidth:true
                Layout.preferredHeight:Math.min(116, message.implicitHeight)
                clip:true; contentWidth:availableWidth
                C.TextArea {
                    id:message; objectName:"workflow-feedback"
                    text:view.feedback; readOnly:true; selectByMouse:true
                    textFormat:TextEdit.PlainText; wrapMode:TextEdit.Wrap
                    color:view.failure ? Skin.error : Skin.accent
                    background:Rectangle { radius:6; color:view.failure ? Skin.alpha(Skin.error,.08) : "transparent" }
                    onTextChanged:cursorPosition=0
                }
            }
            Button { visible:view.failure; text:Skin.t("Copy"); onClicked:view.app.bridge.copyTemplate(view.feedback) }
            Button { visible:view.failure; text:Skin.t("Dismiss"); onClicked:view.report("") }
        }
    }
}
