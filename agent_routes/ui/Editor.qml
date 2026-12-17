pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C

FocusScope {
    id: editor
    required property var app
    property string group: ""
    property string key: ""
    property bool shown: false
    property string issue: ""
    property bool removing: false
    property var members: []
    property var choices: []
    readonly property bool prefs: group === "preferences"
    readonly property bool routes: group === "routes"
    readonly property bool targets: group === "targets"
    readonly property bool project: group === "projects"
    readonly property bool adding: !key && !prefs
    readonly property var levels: ["low","medium","high","xhigh","max"]
    readonly property var cfg: app.cfg
    property real reveal: shown ? 1 : 0
    Behavior on reveal { NumberAnimation { duration: 245; easing.type: Easing.OutCubic } }
    visible: reveal > 0
    enabled: shown
    focus: shown
    Keys.onEscapePressed: shown = false

    function open(section, id) {
        const path = section === "projects" ? (id || app.bridge.chooseProject()) : ""
        if (section === "projects" && !path) return
        group = section
        key = id
        const src = prefs ? cfg : (cfg[group]?.[id] ?? {})
        issue = ""
        removing = false
        slug.text = project ? path : id
        label.text = src.name ?? ""
        model.text = src.model ?? ""
        profile.text = src.profile ?? "work"
        client.value = src.kind === "agy" ? "Antigravity" : "Hermes"
        build.value = src.effort ?? "high"
        review.value = src.deep ?? "max"
        timeout.value = cfg.timeout_minutes
        tray.checked = cfg.tray
        google.checked = project && !!cfg.projects[path]
        enabledRoute.checked = src.enabled ?? true
        limit.value = src.limit ?? 2
        members = (src.members || []).slice()
        choices = Object.keys(cfg.targets)
        form.contentY = 0
        shown = true
        forceActiveFocus()
    }
    function commit(remove) {
        if (remove && !removing) { removing = true; return }
        const data = project ? {allow: google.checked} : prefs ?
            {name: label.text,timeout_minutes: timeout.value,tray: tray.checked} : routes ?
            {name: label.text,enabled: enabledRoute.checked,members: members,limit: limit.value} :
            {name: label.text,kind: client.value === "Hermes" ? "hermes":"agy", model:model.text,
             profile:profile.text,effort:build.value,deep:review.value}
        issue = app.bridge.saveEntry(group,slug.text,remove ? "remove" : adding ? "add" : "edit",data)
        if (!issue) {
            shown = false
            app.notify(remove ? "Removed" : "Changes saved")
        }
    }
    function toggle(member) {
        members = members.includes(member) ? members.filter(v=>v!==member) : members.concat([member])
    }
    function move(index, delta) {
        const order = members.slice()
        order.splice(index+delta,0,order.splice(index,1)[0])
        members = order
    }
    component Field: Column {
        id: field
        property alias text: input.text
        property alias hint: input.placeholderText
        property string title
        width: parent.width; spacing: 7
        Type { text: field.title; font.pixelSize: 12; color: Skin.quiet }
        C.TextField {
            id: input
            width: parent.width; height: 35; leftPadding: 10; rightPadding: 10
            placeholderTextColor: Skin.muted; color: Skin.ink
            selectionColor: Skin.accent; selectedTextColor: Skin.contrast
            font.family: "Inter"; font.pixelSize: 13
            background: Rectangle {
                radius: 7; color: Skin.paper; border.color: input.activeFocus ? Skin.accent : Skin.hair
            }
        }
    }
    component Toggle: C.AbstractButton {
        id: toggle
        checkable: true; width: parent.width; height: 35
        Type { text: toggle.text; height: parent.height; width: parent.width-46 }
        Rectangle {
            anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
            width: 35; height: 20; radius: 10
            color: toggle.checked ? Skin.accent : Skin.hair
            border.color: toggle.visualFocus ? Skin.ink : "transparent"
            Behavior on color { ColorAnimation { duration: 140 } }
            Rectangle {
                x: toggle.checked ? 18 : 3; y: 3; width: 14; height: 14; radius: 7
                color: toggle.checked ? Skin.contrast : Skin.quiet
                Behavior on x { NumberAnimation { duration: 165; easing.type: Easing.OutCubic } }
            }
        }
    }
    component NumberField: Item {
        id: count
        property string title
        property alias value: spin.value
        property int high: 6
        width: parent.width; height: 34
        Type { text: count.title; height: parent.height }
        C.SpinBox {
            id: spin
            anchors.right: parent.right; width: 126; height: parent.height
            from: 1; to: count.high
            background: Rectangle { radius: 8; color: Skin.hover; border.color: spin.visualFocus ? Skin.accent : Skin.hair }
            contentItem: Type { text: spin.value; horizontalAlignment: Text.AlignHCenter; mono: true }
            up.indicator: Type { x: spin.width-width; width: 35; height: spin.height; horizontalAlignment: Text.AlignHCenter; text: "+" }
            down.indicator: Type { width: 35; height: spin.height; horizontalAlignment: Text.AlignHCenter; text: "−" }
        }
    }
    component Options: Column {
        id: choose
        property string title
        property string value
        property var options
        width: parent.width; spacing: 7
        Type { text: choose.title; font.pixelSize: 12; color: Skin.quiet }
        Row {
            spacing: 3; width: parent.width
            Repeater {
                model: choose.options
                delegate: Button {
                    required property string modelData
                    text: modelData; padding: 2; primary: choose.value === text
                    width: (choose.width+3)/choose.options.length - 3
                    onClicked: choose.value = text
                }
            }
        }
    }

    Rectangle {
        anchors.fill: parent; opacity: editor.reveal*.56; color: Skin.paper
        MouseArea { width: drawer.x; height: parent.height; onClicked: editor.shown = false }
    }
    Rectangle {
        id: drawer
        width: 394; height: parent.height; color: Skin.rail
        x: parent.width - reveal * width
        Rectangle { width: 1; height: parent.height; color: Skin.hair }
        Type {
            x: 25; y: 23; font.weight: Font.DemiBold; font.pixelSize: 21
            text: editor.prefs ? "Preferences" : (editor.adding ? "New " : "Edit ") +
                ({projects:"project",routes:"route",targets:"integration"})[editor.group]
        }
        Flickable {
            id: form
            x: 25; y: 71; width: parent.width - 35
            height: Math.max(50, warning.y-y-12); clip: true
            boundsBehavior: Flickable.StopAtBounds
            contentHeight: fields.implicitHeight+12
            C.ScrollBar.vertical: C.ScrollBar {}
            Column {
                id: fields
                width: form.width - 15; spacing: 15
                Field {
                    id: slug; objectName: "slug"; title: "ID"; hint: "lowercase-id"
                    visible: editor.adding && !editor.project
                }
                Type {
                    visible: editor.project || (!editor.adding && !editor.prefs)
                    text: slug.text; width: parent.width; mono: true; wrapMode: Text.Wrap
                }
                Field { id: label; objectName: "label"; title: "Display name"; visible: !editor.project }
                Options { id: client; title: "Client"; options: ["Hermes","Antigravity"]; visible: editor.targets }
                Field { id: profile; title: "Hermes profile"; visible: editor.targets && client.value === "Hermes" }
                Field { id: model; title: "Model ID"; visible: editor.targets }
                Options { id: build; title: "Implementation effort"; options: editor.levels; visible: editor.targets }
                Options { id: review; title: "Review and analysis effort"; options: editor.levels; visible: editor.targets }
                NumberField { id: timeout; title: "Timeout in minutes"; high: 180; visible: editor.prefs }
                Toggle { id: tray; text: "Show tray indicator"; visible: editor.prefs }
                Toggle { id: google; text: "Allow processing in Google"; visible: editor.project }
                Type {
                    visible: editor.project; width: parent.width; wrapMode: Text.Wrap; color: Skin.quiet; lineHeight: 1.4
                    text: "Enabling this allows Antigravity to send project files and review diffs to Google."
                }
                Column {
                    visible: editor.routes; width: parent.width; spacing: 6
                    Type { text: "Integration order"; color: Skin.quiet; font.pixelSize: 12 }
                    Repeater {
                        model: editor.members.concat(editor.choices.filter(m => !editor.members.includes(m)))
                        delegate: Row {
                            id: member
                            required property int index
                            required property string modelData
                            readonly property bool chosen: editor.members.includes(modelData)
                            width: fields.width; spacing: 5
                            Button {
                                width: parent.width-70
                                text: (member.chosen ? (member.index+1) + "   " : "+   ") +
                                    (editor.cfg.targets[member.modelData]?.name || member.modelData)
                                primary: member.chosen
                                onClicked: editor.toggle(member.modelData)
                            }
                            Button { text: "↑"; hint: "Move up"; padding: 4; width: 30
                                visible: member.chosen; enabled: member.index > 0
                                onClicked: editor.move(member.index,-1) }
                            Button { text: "↓"; hint: "Move down"; padding: 4; width: 30
                                visible: member.chosen; enabled: member.index+1 < editor.members.length
                                onClicked: editor.move(member.index,1) }
                        }
                    }
                }
                NumberField { id: limit; title: "Parallel workers"; visible: editor.routes }
                Toggle { id: enabledRoute; text: "Enable route in Codex"; visible: editor.routes }
            }
        }
        Type {
            id: warning
            x: 25; y: parent.height-height-77; width: parent.width-50; wrapMode: Text.Wrap
            text: editor.issue || (editor.removing ? "Remove this item from your settings?" : "")
            color: Skin.error; font.pixelSize: 12
        }
        Button {
            visible: !editor.adding && !editor.prefs; text: editor.removing ? "Confirm removal" : "Remove"
            plain: true; danger: true; x: 18; y: parent.height - 55
            onClicked: editor.commit(true)
        }
        Row {
            anchors.right: parent.right; anchors.rightMargin: 25; y: parent.height - 55; spacing: 8
            Button { text: "Cancel"; onClicked: editor.shown = false }
            Button { text: "Save"; primary: true; onClicked: editor.commit(false) }
        }
    }
}
