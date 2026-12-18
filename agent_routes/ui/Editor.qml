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
    readonly property bool strict: strictMode.checked
    readonly property var hostChoices: [
        ["codex","Codex"],["agy","Antigravity"],["opencode","OpenCode"],["zcode","ZCode"]
    ]
    readonly property var phaseChoices: [
        ["implement","Implement"],["investigate","Investigate"],["review","Review"]
    ]
    readonly property var routeIds: Object.keys(cfg?.routes || {})
    property var recipientMap: ({})
    readonly property var workerIds: Object.keys(recipientMap)
    property var policyHosts: []
    property var policyWorkers: ({})
    property string previewRoute: ""
    property string previewHost: "codex"
    property string previewPhase: "implement"
    property var previewResult: null
    onCfgChanged: clearPreview()
    onShownChanged: if (!shown) clearPreview()
    onStrictChanged: clearPreview()
    onAccessChanged: clearPreview()
    onPolicyHostsChanged: clearPreview()
    onPolicyWorkersChanged: clearPreview()
    onPreviewRouteChanged: clearPreview()
    onPreviewHostChanged: clearPreview()
    onPreviewPhaseChanged: clearPreview()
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
        recipientMap = project ? app.bridge.recipients(path) : ({})
        const existing = project && id ? cfg.policies?.[path] : null
        strictMode.checked = !!existing
        policyHosts = (existing?.hosts || []).slice()
        policyWorkers = Object.assign({}, existing?.workers || {})
        previewRoute = routeIds[0] || ""
        previewHost = "codex"
        previewPhase = "implement"
        previewResult = null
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
        const data = project ? {
            allow: google.checked,
            access: access,
            policy: strict ? {hosts: policyHosts.slice(), workers: Object.assign({}, policyWorkers)} : null
        } : prefs ?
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
    function clearPreview() {
        if (previewResult !== null) previewResult = null
    }
    function checkRoute() {
        if (!project || adding || !previewRoute) return
        previewResult = app.bridge.preview(key, previewRoute, previewHost, previewPhase)
        Qt.callLater(() => {
            if (previewResult) form.contentY = Math.max(0, fields.height - Math.max(form.height, resultBox.height))
        })
    }
    function toggleHost(hostId) {
        policyHosts = policyHosts.includes(hostId)
            ? policyHosts.filter(h => h !== hostId)
            : policyHosts.concat([hostId])
    }
    function toggleWorker(workerId, revoke = false) {
        const fp = recipientMap[workerId]?.fingerprint || ""
        const next = Object.assign({}, policyWorkers)
        if (revoke || next[workerId] === fp) delete next[workerId]
        else if (fp) next[workerId] = fp
        policyWorkers = next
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
        opacity: enabled ? 1 : .4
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
            objectName: "editor-form"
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
                    visible: editor.project; width: parent.width; spacing: 6
                    Type {
                        width: parent.width; wrapMode: Text.Wrap; color: Skin.quiet; lineHeight: 1.32
                        text: editor.strict
                            ? "Only this Git root is registered. Strict policy denies all hosts and workers until explicitly approved below."
                            : "Workers receive a filtered copy of this Git root and a diff for reviews. Codex can coordinate. Hermes with a custom provider can run by default."
                    }
                    Toggle { id: strictMode; objectName: "strict-policy"; text: "Strict recipient policy" }
                    Column {
                        visible: !editor.strict; width: parent.width; spacing: 5
                        Toggle { id: google; objectName: "google-access"; text: "Antigravity · Google"; onCheckedChanged: editor.clearPreview() }
                        Type {
                            width: parent.width; wrapMode: Text.Wrap; color: Skin.quiet; lineHeight: 1.3; font.pixelSize: 12
                            text: "Allow Google to process files and review diffs, and allow Antigravity to start routes here. This only affects Agent Routes."
                        }
                        Repeater {
                            model: [
                                ["codex","Codex · OpenAI (includes Hermes OpenAI API)"],["opencode","OpenCode · configured provider"],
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
                        visible: editor.strict; width: parent.width; spacing: 6
                        Type { height: 32; color: Skin.accent; caps: true; text: "Coordinator hosts" }
                        Repeater {
                            model: editor.hostChoices
                            delegate: Toggle {
                                id: hostGrant
                                required property var modelData
                                objectName: "policy-host-" + hostGrant.modelData[0]
                                text: hostGrant.modelData[1]
                                checked: editor.policyHosts.includes(hostGrant.modelData[0])
                                onClicked: editor.toggleHost(hostGrant.modelData[0])
                            }
                        }
                        Type { height: 32; color: Skin.accent; caps: true; text: "Pinned workers" }
                        Type {
                            visible: !editor.workerIds.length; width: parent.width
                            color: Skin.quiet; font.pixelSize: 12
                            text: "No integrations configured."
                        }
                        Repeater {
                            model: editor.workerIds
                            delegate: Column {
                                id: workerGrant
                                required property string modelData
                                readonly property var info: editor.recipientMap[modelData] || ({})
                                readonly property string fingerprint: info.fingerprint || ""
                                readonly property string savedFp: Object.prototype.hasOwnProperty.call(editor.policyWorkers, modelData)
                                    ? editor.policyWorkers[modelData] : ""
                                readonly property bool approved: !!fingerprint && savedFp === fingerprint
                                readonly property bool changed: !!savedFp && savedFp !== fingerprint
                                width: parent.width; spacing: 3
                                Toggle {
                                    objectName: "policy-worker-" + workerGrant.modelData
                                    text: workerGrant.modelData
                                    enabled: !!workerGrant.fingerprint
                                    checked: workerGrant.approved
                                    onClicked: editor.toggleWorker(workerGrant.modelData)
                                }
                                Type {
                                    visible: !!text
                                    width: parent.width; wrapMode: Text.Wrap; elide: Text.ElideNone
                                    color: Skin.quiet; font.pixelSize: 12; lineHeight: 1.3
                                    text: workerGrant.info.label || ""
                                }
                                Type {
                                    objectName: "policy-worker-status-" + workerGrant.modelData
                                    visible: !!text
                                    width: parent.width; wrapMode: Text.Wrap; elide: Text.ElideNone
                                    color: Skin.error
                                    font.pixelSize: 12; lineHeight: 1.3
                                    text: workerGrant.info.issue || (workerGrant.changed ? "Recipient changed · approval required" : "")
                                }
                                Button {
                                    visible: workerGrant.changed
                                    text: "Revoke previous grant"
                                    onClicked: editor.toggleWorker(workerGrant.modelData, true)
                                }
                            }
                        }
                    }
                    Column {
                        visible: !editor.adding; width: parent.width; spacing: 10; topPadding: 8
                        Rectangle { width: parent.width; height: 1; color: Skin.hair }
                        Type { height: 26; color: Skin.accent; caps: true; text: "Route preview" }
                        Type {
                            width: parent.width; wrapMode: Text.Wrap; color: Skin.quiet; font.pixelSize: 12; lineHeight: 1.3
                            text: "Uses saved settings for this repository without starting workers."
                        }
                        Column {
                            width: parent.width; spacing: 7
                            Type { text: "Route"; font.pixelSize: 12; color: Skin.quiet }
                            Type {
                                visible: !editor.routeIds.length; color: Skin.quiet; font.pixelSize: 12
                                text: "No routes configured."
                            }
                            Flow {
                                width: parent.width; spacing: 5; visible: editor.routeIds.length > 0
                                Repeater {
                                    model: editor.routeIds
                                    delegate: Button {
                                        id: routeChoice
                                        required property string modelData
                                        objectName: "preview-route-" + routeChoice.modelData
                                        text: "$" + routeChoice.modelData
                                        hint: editor.cfg.routes?.[routeChoice.modelData]?.name || ""
                                        primary: editor.previewRoute === routeChoice.modelData
                                        onClicked: editor.previewRoute = routeChoice.modelData
                                    }
                                }
                            }
                        }
                        Column {
                            width: parent.width; spacing: 7
                            Type { text: "Host"; font.pixelSize: 12; color: Skin.quiet }
                            Row {
                                id: previewHostRow
                                width: parent.width; spacing: 3
                                Repeater {
                                    model: editor.hostChoices
                                    delegate: Button {
                                        id: hostChoice
                                        required property var modelData
                                        objectName: "preview-host-" + hostChoice.modelData[0]
                                        text: hostChoice.modelData[1]
                                        padding: 2
                                        primary: editor.previewHost === hostChoice.modelData[0]
                                        width: (previewHostRow.width + 3) / editor.hostChoices.length - 3
                                        onClicked: editor.previewHost = hostChoice.modelData[0]
                                    }
                                }
                            }
                        }
                        Column {
                            width: parent.width; spacing: 7
                            Type { text: "Phase"; font.pixelSize: 12; color: Skin.quiet }
                            Row {
                                id: previewPhaseRow
                                width: parent.width; spacing: 3
                                Repeater {
                                    model: editor.phaseChoices
                                    delegate: Button {
                                        id: phaseChoice
                                        required property var modelData
                                        objectName: "preview-phase-" + phaseChoice.modelData[0]
                                        text: phaseChoice.modelData[1]
                                        padding: 2
                                        primary: editor.previewPhase === phaseChoice.modelData[0]
                                        width: (previewPhaseRow.width + 3) / editor.phaseChoices.length - 3
                                        onClicked: editor.previewPhase = phaseChoice.modelData[0]
                                    }
                                }
                            }
                        }
                        Button {
                            objectName: "check-route"
                            text: "Check route"
                            enabled: !!editor.previewRoute
                            onClicked: editor.checkRoute()
                        }
                        Rectangle {
                            id: resultBox
                            objectName: "preview-result"
                            visible: editor.previewResult !== null
                            width: parent.width
                            height: previewBody.implicitHeight + 20
                            radius: 8; color: Skin.paper
                            border.color: editor.previewResult?.allowed ? Skin.hair : Skin.error
                            Column {
                                id: previewBody
                                x: 10; y: 10; width: parent.width - 20; spacing: 6
                                Type {
                                    objectName: "preview-status"
                                    text: editor.previewResult?.allowed ? "Allowed" : "Blocked"
                                    color: editor.previewResult?.allowed ? Skin.accent : Skin.error
                                    font.weight: Font.DemiBold; caps: true
                                }
                                Type {
                                    objectName: "preview-summary"
                                    width: parent.width
                                    wrapMode: Text.Wrap; elide: Text.ElideNone
                                    textFormat: Text.PlainText
                                    mono: true; font.pixelSize: 11; lineHeight: 1.35
                                    color: Skin.ink
                                    text: editor.previewResult?.summary || ""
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
