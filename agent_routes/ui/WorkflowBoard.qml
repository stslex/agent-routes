pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C
import QtQuick.Layouts
import QtQuick.Shapes

ColumnLayout {
    id: board
    required property var view
    property string moving: ""
    property point position
    property point pointer
    property bool wiring: false
    property bool pendingFit: false
    function point(key) {
        if(moving===key) return [position.x,position.y]
        const i=view.nodes.findIndex(n=>n.id===key)
        if(view.document.layout[key]) return view.document.layout[key]
        if(view.document.graph.id==="android" && i>=0 && i<5)
            return [[20,90],[246,26],[246,156],[472,90],[472,238]][i]
        return [22 + (i%2)*230, 22 + Math.floor((i+(view.document.graph.id==="android" ? 1 : 0))/2)*126]
    }
    function fit() {
        if(area.width<=0 || area.height<=0) { pendingFit=true; return }
        pendingFit=false
        area.contentX=0; area.contentY=0
        view.zoom=Math.min(1, area.width/plane.width,area.height/plane.height)
    }
    function connectAt(p) {
        const node=view.nodes.find(n=>{
            const a=point(n.id)
            return Math.abs(a[0]-p.x)<23 && Math.abs(a[1]+42-p.y)<23
        })
        if(node) view.link(view.source,node.id,view.replacing)
    }
    RowLayout {
        spacing:4
        Button { text:"+ Node"; objectName:"workflow-add"; primary:true; onClicked:board.view.addNode() }
        Button { text:"Undo"; enabled:board.view.past.length>0; onClicked:board.view.undo() }
        Button { text:"Redo"; enabled:board.view.future.length>0; onClicked:board.view.redo() }
        Button { text:"Reset"; onClicked:{ const d=board.view.copy(); d.layout={}; board.view.edit(d); board.fit() } }
        Item { Layout.fillWidth:true }
        Button { text:"−"; onClicked:board.view.zoom=Math.max(.04,board.view.zoom/1.2) }
        Type { text:Math.round(board.view.zoom*100)+"%"; mono:true; color:Skin.quiet }
        Button { text:"+"; onClicked:board.view.zoom=Math.min(3,board.view.zoom*1.2) }
        Button { text:"Fit"; onClicked:board.fit() }
    }
    Rectangle {
        radius:10; color:Skin.rail
        Layout.fillWidth:true; Layout.fillHeight:true
        Type {
            anchors.centerIn:parent; visible:!board.view.nodes.length
            text:"Add a node or open the Android demo"; color:Skin.quiet
        }
        Flickable {
            id:area
            onWidthChanged:if(board.pendingFit) Qt.callLater(()=>board.fit())
            onHeightChanged:if(board.pendingFit) Qt.callLater(()=>board.fit())
            anchors.fill:parent; clip:true
            boundsBehavior:Flickable.StopAtBounds
            contentWidth:plane.width*board.view.zoom; contentHeight:plane.height*board.view.zoom
            C.ScrollBar.vertical:C.ScrollBar {}
            C.ScrollBar.horizontal:C.ScrollBar {}
            Item {
                id: plane
                width:Math.max(1,...board.view.nodes.map(n=>board.point(n.id)[0]+205))
                height:Math.max(1,...board.view.nodes.map(n=>board.point(n.id)[1]+108))
                scale:board.view.zoom; transformOrigin:Item.TopLeft
                Repeater {
                    model:board.wiring ? board.view.edges.concat([{from:board.view.source,to:""}]) : board.view.edges
                    delegate: Shape {
                        id:line
                        required property var modelData
                        readonly property var a:board.point(modelData.from)
                        readonly property var b:modelData.to ? board.point(modelData.to) : [board.pointer.x,board.pointer.y-42]
                        ShapePath {
                            strokeColor: Skin.accent; strokeWidth: 2
                            fillColor: "transparent"
                            startX:line.a[0]+180; startY:line.a[1]+42
                            PathCubic {
                                x:line.b[0]; y:line.b[1]+42
                                control1X:line.a[0]+245; control1Y:line.a[1]+42
                                control2X:line.b[0]-65; control2Y:line.b[1]+42
                            }
                            PathMove {x:line.b[0]-13; y:line.b[1]+36}
                            PathLine {x:line.b[0]-6; y:line.b[1]+42}
                            PathLine {x:line.b[0]-13; y:line.b[1]+48}
                        }
                    }
                }
                Repeater {
                    model:board.view.nodes
                    delegate: Rectangle {
                        id:card
                        required property int index
                        required property var modelData
                        objectName:"workflow-node-"+modelData.id
                        x:board.point(modelData.id)[0]; y:board.point(modelData.id)[1]
                        width:180; height:84; radius:10; color:Skin.paper
                        border.color:board.view.selected===index ? Skin.accent : Skin.hair
                        z:board.view.selected===index ? 2 : 1
                        Column {
                            x:15; y:card.modelData.models ? 6 : 10; width:150; spacing:card.modelData.models ? 2 : 5
                            Type {width:parent.width; text:card.modelData.id; font.weight:Font.DemiBold}
                            Type {width:parent.width; text:card.modelData.outcome || "Describe the result"; color:Skin.quiet}
                            Type {
                                width:parent.width; font.pixelSize:11; color:Skin.accent
                                text:card.modelData.phase+" · "+card.modelData.owners.join(" / ")+(card.modelData.optional ? " · optional" : "")
                            }
                            Type {
                                width:parent.width; font.pixelSize:11; mono:true
                                visible:!!text; elide:Text.ElideMiddle
                                text:Object.values(card.modelData.models || {}).join(" / ")
                            }
                        }
                        MouseArea {
                            anchors.fill:parent
                            property point origin
                            preventStealing:true
                            onPressed:m=>{
                                board.view.select(card.index)
                                origin=Qt.point(m.x,m.y)
                                board.position=Qt.point(card.x,card.y)
                                board.moving=card.modelData.id
                            }
                            onPositionChanged:m=>{
                                if(!pressed) return
                                const p=mapToItem(plane,m.x,m.y)
                                board.position=Qt.point(Math.min(10000,Math.max(12,p.x-origin.x)),Math.min(10000,Math.max(8,p.y-origin.y)))
                            }
                            onCanceled:board.moving=""
                            onReleased:{
                                const p=[Math.round(card.x), Math.round(card.y)], key=card.modelData.id
                                board.moving=""
                                if(p[0]!==card.x || p[1]!==card.y) {
                                    const d=board.view.copy()
                                    d.layout[key]=p
                                    board.view.edit(d)
                                }
                            }
                        }
                        Rectangle {
                            x:-7; y:35; width:14; height:14; radius:7; color:Skin.accent
                            MouseArea {
                                anchors.fill:parent; anchors.margins:-4
                                onClicked:board.view.link(board.view.source,card.modelData.id,board.view.replacing)
                            }
                        }
                        Rectangle {
                            x:173; y:35; width:14; height:14; radius:7; color:Skin.accent
                            MouseArea {
                                anchors.fill:parent; anchors.margins:-4
                                preventStealing:true
                                onPressed:m=>{
                                    if(board.view.source!==card.modelData.id) board.view.replacing=""
                                    board.view.source=card.modelData.id
                                    board.pointer=mapToItem(plane,m.x,m.y)
                                    board.wiring=true
                                }
                                onPositionChanged:m=>board.pointer=mapToItem(plane,m.x,m.y)
                                onCanceled:board.wiring=false
                                onReleased:m=>{
                                    board.wiring=false
                                    board.connectAt(mapToItem(plane,m.x,m.y))
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    WorkNote { text:board.view.source ? "Choose an input for "+board.view.source+"  →" : "Drag a card to move it. Connect right port to left port." }
    RowLayout {
        Select {id:edge; Layout.fillWidth:true; emptyText:"No connections"; model:board.view.edges.map(e=>e.from+" → "+e.to)}
        Button { text:"Reconnect"; enabled:edge.currentIndex>=0; onClicked:{
            const e=board.view.edges[edge.currentIndex]
            board.view.source=e.from; board.view.replacing=e.to
        }}
        Button { text:"Delete link"; enabled:edge.currentIndex>=0; onClicked:{
            const e=board.view.edges[edge.currentIndex]
            board.view.unlink(e.from,e.to)
        }}
    }
}
