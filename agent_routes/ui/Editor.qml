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
    readonly property var clients: ({"Hermes":"hermes","Antigravity":"agy","OpenCode":"opencode","Z.ai":"zai","Codex":"codex"})
    readonly property string kind: clients[client.value] || "hermes"
    readonly property var levels: kind === "opencode" ? ["default","low","medium","high","xhigh","max"] :
        kind === "codex" ? ["low","medium","high","xhigh"] : ["low","medium","high","xhigh","max"]
    property var access: []
    function pick(name, previous) {
        const suggested = app.bridge.suggestModel(kind)
        if (adding && (!slug.text || slug.text === clients[previous])) {
            slug.text = choices.includes(kind) ? "" : kind
        }
        if (!label.text || label.text === previous) label.text = name
        model.text = suggested
        if (kind === "opencode" || kind === "zai") {
            build.value = "default"
            review.value = "default"
        } else {
            build.value = kind === "agy" ? "xhigh" : "high"
            review.value = kind === "hermes" ? "max" : "xhigh"
        }
    }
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
        client.value = Object.keys(clients).find(name => clients[name] === src.kind) || "Hermes"
        build.value = src.effort ?? "high"
        review.value = src.deep ?? "max"
        timeout.value = cfg.timeout_minutes
        tray.checked = cfg.tray
        google.checked = project && !!cfg.projects[path]
        access = (cfg.access?.[path] || []).slice()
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
        const data = project ? {allow: google.checked,access:access} : prefs ?
            {name: label.text,timeout_minutes: timeout.value,tray: tray.checked} : routes ?
            {name: label.text,enabled: enabledRoute.checked,members: members,limit: limit.value} :
            {name: label.text,kind: kind, model:model.text,
             profile:profile.text,effort:build.value,deep:review.value}
        const operation = remove ? "remove" : adding ? "add" : "edit"
        issue = app.bridge.saveEntry(group, remove ? key : slug.text, operation, data, key)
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
        signal picked(string name, string previous)
        width: parent.width; spacing: 7
        Type { text: choose.title; font.pixelSize: 12; color: Skin.quiet }
        Row {
            spacing: 3; width: parent.width
            Repeater {
                model: choose.options
                delegate: Button {
                    required property string modelData
                    text: modelData; padding: 2; primary: choose.value === text
                    objectName: choose.objectName + "-" + modelData
                    width: (choose.width+3)/choose.options.length - 3 +
                        (choose === client ? (modelData === "Antigravity" ? 16 : modelData === "Z.ai" ? -16 : 0) : 0)
                    onClicked: {
                        if (choose.value === text) return
                        const old = choose.value
                        choose.value = text
                        choose.picked(text, old)
                    }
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
        width: 446; height: parent.height; color: Skin.rail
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
                    id: slug; objectName: "slug"; hint: "lowercase-id"
                    title: editor.routes ? "Route ID" : "Integration ID"
                    visible: editor.routes || editor.targets
                }
                Type {
                    visible: !editor.adding && (editor.routes || editor.targets) && slug.text.trim() !== editor.key
                    text: editor.targets ? "All routes using this integration will be updated."
                        : enabledRoute.checked ? "The new command will be $" + slug.text.trim() + "."
                        : "The route will remain disabled."
                    width: parent.width; color: Skin.quiet; font.pixelSize: 12; wrapMode: Text.Wrap
                }
                Type {
                    visible: editor.project
                    text: slug.text; width: parent.width; mono: true; wrapMode: Text.Wrap
                }
                Field { id: label; objectName: "label"; title: "Display name"; visible: !editor.project }
                Options {
                    id: client; objectName: "client"; title: "Worker"; options: Object.keys(editor.clients)
                    visible: editor.targets
                    onPicked: (name, previous) => editor.pick(name, previous)
                }
                Field { id: profile; title: "Hermes profile"; visible: editor.targets && client.value === "Hermes" }
                Field {
                    id: model; objectName: "model"
                    title: ["opencode","zai"].includes(editor.kind) ? "Provider / model ID" : "Model ID"
                    hint: editor.kind === "opencode" ? "provider/model" : ""
                    visible: editor.targets
                }
                Type {
                    visible: editor.targets && !!text; width: parent.width; wrapMode: Text.Wrap
                    color: Skin.quiet; font.pixelSize: 12; lineHeight: 1.3
                    text: ({
                        opencode: "Uses an OpenAI-compatible provider defined in OpenCode 2. Default leaves reasoning effort to the model.",
                        zai: "Runs in OpenCode 2. Use zai-coding-plan/model or zai/model. Sign in with OpenCode or set ZAI_API_KEY. The model controls reasoning.",
                        codex: "Uses your local Codex login and the selected OpenAI model. Start with a model your account supports."
                    })[editor.kind] || ""
                }
                Options { id: build; title: "Implementation effort"; options: editor.levels; visible: editor.targets && editor.kind !== "zai" }
                Options { id: review; title: "Review and analysis effort"; options: editor.levels; visible: editor.targets && editor.kind !== "zai" }
                NumberField { id: timeout; title: "Timeout in minutes"; high: 180; visible: editor.prefs }
                Toggle { id: tray; text: "Show tray indicator"; visible: editor.prefs }
                Column {
                    visible: editor.project; width: parent.width; spacing: 5
                    Type {
                        width: parent.width; wrapMode: Text.Wrap; color: Skin.quiet; lineHeight: 1.32
                        text: "Only this Git root is registered. Workers receive a filtered copy of its files and a diff for reviews. Codex can coordinate and Hermes can run by default."
                    }
                    Toggle { id: google; objectName: "google-access"; text: "Antigravity · Google" }
                    Type {
                        width: parent.width; wrapMode: Text.Wrap; color: Skin.quiet; lineHeight: 1.3; font.pixelSize: 12
                        text: "Allow Google to process files and review diffs, and allow Antigravity to start routes here. This only affects Agent Routes."
                    }
                    Repeater {
                        model: [
                            ["codex","Codex · OpenAI"],["opencode","OpenCode · configured provider"],
                            ["zai","Z.ai · via OpenCode"],["host-opencode","OpenCode"],["host-zcode","ZCode · Z.ai"]
                        ]
                        delegate: Column {
                            id: grant
                            required property int index
                            required property var modelData
                            width: parent.width
                            Type {
                                visible: grant.index === 0 || grant.index === 3
                                height: 32; color: Skin.accent; caps: true
                                text: grant.index === 0 ? "Additional workers" : "Start routes from"
                            }
                            Toggle {
                                objectName: "grant-" + grant.modelData[0]; text: grant.modelData[1]
                                checked: editor.access.includes(grant.modelData[0])
                                onClicked: {
                                    const key = grant.modelData[0]
                                    editor.access = editor.access.includes(key) ?
                                        editor.access.filter(k=>k!==key) : editor.access.concat([key])
                                }
                            }
                        }
                    }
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
                Toggle { id: enabledRoute; text: "Enable route in connected hosts"; visible: editor.routes }
            }
        }
        Type {
            id: warning
            x: 25; y: parent.height-height-77; width: parent.width-50; wrapMode: Text.Wrap
            text: editor.issue || (editor.removing ? "Remove " + editor.key + " from your settings?" : "")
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
