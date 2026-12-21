pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C
import QtQuick.Layouts

ColumnLayout {
    id: library
    required property var view
    property var items: []
    property var current: null
    property string name: ""
    property string savedState: ""
    property bool warnings: false
    readonly property bool dirty: savedState !== snapshot()
    readonly property bool ready: !!current && !current.draft && !dirty
    readonly property string command: "$workflow-" + view.document.graph.id
    spacing: 14

    function snapshot() { return JSON.stringify([name, view.document]) }
    function refresh() {
        const result=view.call("library-list")
        if(!result) return false
        items=result.items
        warnings=!!result.warnings
        return true
    }
    function show() {
        view.report("")
        if(!refresh()) return
        search.clear()
        view.browsing=true
    }
    function unique(base) {
        let slug=base, i=1
        while(items.some(item=>item.id===slug)) slug=base+"-"+(++i)
        return slug
    }
    function replace(doc, item=null, preset=false) {
        current=item
        name=item?.name || ""
        view.browsing=false
        view.resetDocument(doc)
        savedState=preset ? "" : snapshot()
    }
    function openItem(item) {
        const doc=view.call("library-load",{id:item.id})
        if(doc) replace({graph:doc.graph,layout:doc.layout},doc)
    }
    function create() {
        const doc=view.blank()
        doc.graph.id=""
        replace(doc)
    }
    function save() {
        if(!name.trim() && !view.document.graph.id) {
            view.report(Skin.t("Enter a workflow name."),true)
            return
        }
        const args={name,graph:view.document.graph,layout:view.document.layout}
        if(current) Object.assign(args,{id:current.id,version:current.version})
        const result=view.call("library-save",args)
        if(!result) return
        current=result
        name=result.name
        view.show({graph:result.graph,layout:result.layout})
        savedState=snapshot()
        if(refresh()) view.report(Skin.t(result.draft ? "Draft saved" : "Saved locally"))
    }
    function install(item) {
        if(!view.call("library-install",{id:item.id,version:item.version})) return
        if(current?.id===item.id) current=Object.assign({},current,{installed:true})
        if(refresh()) view.report(Skin.t("Command installed. Restart Codex to use it."))
    }
    function copy(item) {
        view.app.bridge.copyTemplate("$workflow-"+item.id)
        view.report(Skin.t("Command copied"))
    }
    function remove(item) {
        confirm.ask(Skin.t("Delete workflow?"),item.name+"   ·   $workflow-"+item.id+"\n"+Skin.t("This removes the workflow and its installed command."),
                    Skin.t("Delete workflow"),function() {
            if(!view.call("library-delete",{id:item.id,version:item.version})) return
            if(current?.id===item.id) {
                replace(view.blank())
                view.browsing=true
            }
            if(refresh()) view.report(Skin.t("Workflow deleted"))
        })
    }
    function guard(action) {
        if(!dirty) { action(); return }
        confirm.ask(Skin.t("Discard unsaved changes?"),name || command,Skin.t("Discard"),action)
    }
    function useInProject() {
        if(!view.root || !ready || !view.policy) return
        const next=view.clone(view.policy)
        next.library=current.key
        next.mode="manual"
        next.workflow=current.id
        next.graph=current.id
        view.policy=next
        view.tab=2
        view.inspection=null
        view.report(Skin.t("Review permissions for this project and approve locally."))
    }
    C.Popup {
        id: confirm
        parent:C.Overlay.overlay
        anchors.centerIn:parent
        modal:true; focus:true; padding:22; width:410
        property var pending
        function ask(title,body,button,action) {
            heading.text=title
            detail.text=body
            accept.text=button
            pending=action
            open()
            cancel.forceActiveFocus()
        }
        background:Rectangle {color:Skin.base; radius:12; border.color:Skin.hair}
        contentItem:ColumnLayout {
            spacing:13
            Type {id:heading; font.pixelSize:17; font.weight:Font.DemiBold}
            WorkNote {id:detail}
            RowLayout {
                Item { Layout.fillWidth:true }
                Button {id:cancel; objectName:"workflow-cancel"; text:Skin.t("Cancel"); onClicked:confirm.close()}
                Button {
                    id:accept; objectName:"workflow-confirm"; danger:true
                    onClicked:{ confirm.close(); confirm.pending() }
                }
            }
        }
    }

    RowLayout {
        Type {text:Skin.t("Workflows"); font.pixelSize:23; font.weight:Font.DemiBold}
        Type {text:library.items.length; color:Skin.quiet}
        Item { Layout.fillWidth:true }
        Button {objectName:"workflow-demo"; text:Skin.t("Android demo"); onClicked:library.view.request("demo")}
        Button {objectName:"workflow-new"; text:Skin.t("New workflow");primary:true;onClicked:library.create()}
        Button {text:Skin.t("Close");onClicked:library.view.close()}
    }
    WorkNote {
        text:Skin.t("Saved on this device for all projects. Open a workflow to edit it or set up access for a project.")
        font.pixelSize:14
    }
    WorkNote {
        visible:library.warnings; color:Skin.error
        text:Skin.t("Some older workflows could not be read. The original files were kept.")
    }
    WorkInput {
        id:search; objectName:"workflow-search"; visible:library.items.length>0
        placeholderText:Skin.t("Search by name or command")
    }
    ListView {
        id:list
        Layout.fillHeight:true; Layout.fillWidth:true
        clip:true; spacing:7; boundsBehavior:Flickable.StopAtBounds
        C.ScrollBar.vertical:C.ScrollBar {}
        model:{
            const q=search.text.trim().toLowerCase()
            return library.items.filter(item=>(item.name+" $workflow-"+item.id).toLowerCase().includes(q))
        }
        ColumnLayout {
            anchors.centerIn:parent; visible:!list.count
            width:Math.min(450,parent.width-40); spacing:12
            Type {
                Layout.alignment:Qt.AlignHCenter; font.pixelSize:18; font.weight:Font.DemiBold
                text:Skin.t(library.items.length ? "No matching workflows" : "Create your first workflow")
            }
            WorkNote {
                visible:!library.items.length; horizontalAlignment:Text.AlignHCenter
                text:Skin.t("Start with a blank graph or the Android example. You can save an unfinished workflow as a draft.")
            }
        }
        delegate:Rectangle {
            id:row
            required property var modelData
            width:list.width-14
            height:78; radius:10; color:Skin.paper; border.color:Skin.hair
            RowLayout {
                anchors.fill:parent; anchors.margins:14; spacing:10
                ColumnLayout {
                    Layout.fillWidth:true; spacing:5
                    Type {
                        text:row.modelData.name; font.pixelSize:15; font.weight:Font.DemiBold
                        Layout.fillWidth:true; showFull:true
                    }
                    Type {
                        text:"$workflow-"+row.modelData.id
                        mono:true; color:Skin.quiet; Layout.fillWidth:true; showFull:true
                    }
                }
                Type {text:Skin.t("Nodes")+"  "+row.modelData.count; color:Skin.quiet}
                Type {text:Skin.t("Draft");visible:row.modelData.draft;color:Skin.quiet}
                Button {
                    visible:!row.modelData.draft
                    objectName:"workflow-command-"+row.modelData.id
                    text:Skin.t(row.modelData.installed ? "Copy command" : "Install command")
                    onClicked:row.modelData.installed ? library.copy(row.modelData) : library.install(row.modelData)
                }
                Button {
                    objectName:"workflow-open-"+row.modelData.id
                    text:Skin.t("Open"); primary:true; onClicked:library.openItem(row.modelData)
                }
                Button {
                    objectName:"workflow-delete-"+row.modelData.id
                    text:Skin.t("Delete workflow");danger:true;plain:true;onClicked:library.remove(row.modelData)
                }
            }
        }
    }
    WorkNote {
        text:Skin.t("Install the command, restart Codex, then type it in an approved project. Installation gives no access to files.")
    }
}
