pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Window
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
    property var memberModels: ({})
    property var copies: ({})
    readonly property var listings: app.listings
    function sourceFor(id) { return typeof copies[id] === "string" ? copies[id] : id }
    function routeTarget(id) { return cfg.targets[sourceFor(id)] }
    function duplicateMember(id) {
        const source = sourceFor(id)
        const copy = app.copyId(source, members)
        copies = Object.assign({}, copies, {[copy]: source})
        toggle(copy)
        inspectedMember = copy
    }
    property var choices: []
    property string inspectedMember: ""
    readonly property bool routeHostChoice: routeHost.checked
    readonly property bool integrationHostChoice: integrationHost.checked
    property alias reviewPolicy: policyControl.value
    property alias reviewMode: modeControl.value
    property var reviewRoles: ({})
    property var memberEffort: ({})
    property string publicInstructions: ""
    property bool codexLogin: false
    property bool googleLogin: false
    property bool effortsTouched: false
    property bool updatingTarget: false
    property int modelRequest: 0
    property bool modelsLoading: false
    property var localChoices: []
    property var modelChoices: []
    property string modelReason: ""
    property string pickedModelId: ""
    readonly property bool usesCodexLogin: kind === "hermes" && codexLogin
    readonly property bool usesGoogleLogin: kind === "agy" && googleLogin
    readonly property string modelProfile: kind === "hermes" ? profile.text.trim() : "default"
    readonly property bool validModelProfile: /^[a-z][a-z0-9-]{0,39}$/.test(modelProfile)
    readonly property bool prefs: group === "preferences"
    readonly property bool routes: group === "routes"
    readonly property bool targets: group === "targets"
    readonly property bool project: group === "projects"
    readonly property bool adding: !key && !prefs
    readonly property var clients: ({"Hermes":"hermes","Antigravity":"agy","OpenCode":"opencode","Z.ai":"zai","Codex":"codex"})
    readonly property string kind: clients[client.value] || "hermes"
    readonly property bool relayed: ["hermes", "opencode", "zai"].includes(kind)
    function clientLevels(kind, codexLogin) {
        if (kind === "zai") return ["default"]
        if (kind === "opencode") return ["default", "low", "medium", "high", "xhigh", "max"]
        if (kind === "codex" || (kind === "hermes" && codexLogin)) return ["low", "medium", "high", "xhigh"]
        return ["low", "medium", "high", "xhigh", "max"]
    }
    readonly property var providerLevels: clientLevels(kind, codexLogin)
    readonly property var currentModelChoice: modelChoices.find(choice => choice.id === modelField?.text) || null
    readonly property var levels: allowedEfforts()
    readonly property string effortIssue: targets && !integrationHostChoice ? validateEfforts() : ""
    readonly property var roleChoices: ["", "correctness", "architecture", "security", "testing", "performance"]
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
    onShownChanged: if (!shown) {
        clearPreview()
        invalidateModelRequest()
    }
    onModelProfileChanged: modelContextChanged()
    onUsesCodexLoginChanged: modelContextChanged()
    onUsesGoogleLoginChanged: modelContextChanged()

    Connections {
        target: editor.app.bridge
        function onModelChoicesReady(request, result) {
            if (editor.shown && editor.targets && request === editor.modelRequest)
                editor.applyModelRefresh(result)
        }
    }
    Connections {
        target: editor.Window.window
        function onActiveFocusItemChanged() { editor.revealFocusedField() }
    }
    onStrictChanged: clearPreview()
    onAccessChanged: clearPreview()
    onPolicyHostsChanged: clearPreview()
    onPolicyWorkersChanged: clearPreview()
    onPreviewRouteChanged: clearPreview()
    onPreviewHostChanged: clearPreview()
    onPreviewPhaseChanged: clearPreview()
    function defaultLevel(k, phase, useCodex) {
        if (k === "opencode" || k === "zai") return "default"
        if (k === "agy") return "xhigh"
        if (k === "codex" || (k === "hermes" && useCodex)) return phase === "implement" ? "high" : "xhigh"
        return phase === "implement" ? "high" : "max"
    }
    function effectiveLevel(src, phase, k, useCodex) {
        const pe = src?.phase_effort
        if (pe && typeof pe === "object" && pe[phase]) return pe[phase]
        if (phase === "implement" && src?.effort) return src.effort
        if (phase !== "implement" && src?.deep) return src.deep
        return defaultLevel(k, phase, useCodex)
    }
    function invalidateModelRequest() {
        ++modelRequest
        modelsLoading = false
    }
    function modelChoiceSource(choice) {
        const source = ({
            example: "Example",
            hint: Skin.t("Local hint · unverified"),
            saved: "Saved default",
            listing: "Provider listing",
            confirmed: "Confirmed model"
        })[choice.source]
        const savedDefault = choice.source !== "saved" &&
            (choice.savedDefault || localChoices.some(row => row.id === choice.id && row.source === "saved"))
        return Skin.t(source) + (savedDefault ? " · " + Skin.t("Saved default") : "")
    }
    function modelChoiceLabel(choice) {
        const name = choice.name && choice.name !== choice.id ? " · " + choice.name : ""
        return choice.id + name + " · " + modelChoiceSource(choice)
    }
    function cacheNote(result) {
        if (result.cache === "expired")
            return [result.reason, Skin.t("Cached IDs only · levels expired. Refresh to verify.")].filter(Boolean).join(" ")
        return result.reason || (result.cache === "fresh" ? Skin.t("Cached listing · valid for one hour") :
            result.cache === "refreshed" ? Skin.t("Listing updated · cached for one hour") : "")
    }
    function readLocalModels(changedContext) {
        invalidateModelRequest()
        const result = validModelProfile
            ? app.bridge.localModels(kind, modelProfile, usesCodexLogin, usesGoogleLogin, key)
            : {choices: [], reason: Skin.t("Enter a valid Hermes profile name to see its model choices.")}
        localChoices = result.choices.filter(choice => !!choice.id)
        modelChoices = localChoices
        modelReason = cacheNote(result)
        if (changedContext && !integrationHostChoice && pickedModelId && modelField.text === pickedModelId &&
                !modelChoices.some(choice => choice.id === pickedModelId)) {
            chooseModel("")
        }
    }
    function modelContextChanged() {
        if (!shown || !targets || updatingTarget) return
        updatingTarget = true
        readLocalModels(true)
        setClientEfforts(false)
        updatingTarget = false
    }
    function requestModelRefresh() {
        if (!shown || !targets || modelsLoading || !validModelProfile) return
        ++modelRequest
        modelsLoading = true
        modelReason = ""
        app.bridge.refreshModels(modelRequest, kind, modelProfile, usesCodexLogin, usesGoogleLogin, key)
    }
    function applyModelRefresh(result) {
        const byId = new Map()
        if (!result.cache) for (const choice of localChoices) byId.set(choice.id, choice)
        for (const choice of result.choices) {
            if (choice.id) byId.set(choice.id, choice)
        }
        modelChoices = Array.from(byId.values())
        modelReason = cacheNote(result) || (!result.choices.length && localChoices.length
            ? "Refresh returned no models." : "")
        modelsLoading = false
    }
    function chooseModel(id) {
        pickedModelId = id
        modelField.text = id
    }
    function allowedEfforts() {
        const choice = currentModelChoice
        return choice?.levels.length
            ? providerLevels.filter(level => level === "default" || choice.levels.includes(level)) : providerLevels
    }
    function validateEfforts() {
        if (modelField?.text !== modelField?.text.trim())
            return Skin.t("Enter the exact ID without spaces before or after it.")
        if (!levels.length)
            return "This model has no compatible effort levels. Choose another exact ID."
        const values = {implement: build.value, investigate: investigate.value, review: review.value}
        const invalid = phaseChoices.filter(p => !levels.includes(values[p[0]]))
        if (invalid.length)
            return "Choose a supported effort for " + invalid.map(p => p[1]).join(", ") + "."
        for (const id of routeIds) {
            const route = cfg.routes[id]
            if (!key || route.host_choice || !route.members.includes(key) || route.member_models?.[key]) continue
            const overrides = route.member_effort?.[key] || {}
            for (const phase of Object.keys(overrides)) {
                if (!levels.includes(overrides[phase]))
                    return "$" + id + " uses " + overrides[phase] + " for " + phase +
                        ". Change the route override or choose another model."
            }
        }
        return ""
    }
    function setClientEfforts(reset) {
        const allowed = clientLevels(kind, codexLogin)
        const controls = {implement: build, investigate: investigate, review: review}
        for (const phase of Object.keys(controls)) {
            const ctrl = controls[phase]
            if (reset || !allowed.includes(ctrl.value)) {
                const preferred = defaultLevel(kind, phase, codexLogin)
                ctrl.value = allowed.includes(preferred) ? preferred : (allowed[0] || "")
            }
        }
    }
    function pick(name, previous) {
        updatingTarget = true
        network.value = "Default"
        proxyAddress.text = ""
        if (adding && (!slug.text || slug.text === clients[previous])) {
            slug.text = choices.includes(kind) ? "" : kind
        }
        if (!label.text || label.text === previous) label.text = name
        chooseModel("")
        readLocalModels(false)
        updatingTarget = false
        setClientEfforts((adding || kind === "opencode") && !effortsTouched)
    }
    function revealFocusedField() {
        const item = editor.Window.window?.activeFocusItem
        let ancestor = item
        while (ancestor && ancestor !== fields) ancestor = ancestor.parent
        if (ancestor) revealField(item)
    }
    function revealField(item) {
        fields.forceLayout()
        const top = item.mapToItem(fields, 0, 0).y
        const height = Math.min(item.height, form.height - 16)
        if (top < form.contentY) form.contentY = Math.max(0, top - 8)
        else if (top + height > form.contentY + form.height) {
            const bottom = Math.min(form.contentHeight - form.height, top + height + 8 - form.height)
            form.contentY = Math.max(0, bottom)
        }
    }
    readonly property var cfg: app.cfg
    readonly property bool allowAllActive: cfg.allow_all === true
    property real reveal: shown ? 1 : 0
    Behavior on reveal { NumberAnimation { duration: 245; easing.type: Easing.OutCubic } }
    visible: reveal > 0
    enabled: shown
    focus: shown
    Keys.onEscapePressed: shown = false

    function open(section, id) {
        const path = section === "projects" ? (id || app.bridge.chooseProject()) : ""
        if (section === "projects" && !path) return
        updatingTarget = true
        group = section
        key = id
        const src = prefs ? cfg : (cfg[group]?.[id] ?? {})
        issue = ""
        removing = false
        slug.text = project ? path : id
        label.text = src.name ?? ""
        modelField.text = src.model ?? ""
        integrationHost.checked = targets && !!src.host_choice
        routeHost.checked = routes && !!src.host_choice
        profile.text = src.profile ?? "work"
        const targetKind = src.kind || "hermes"
        const proxy = src.proxy || "default"
        network.value = proxy === "default" ? "Default" : proxy === "direct" ? "Direct" : "Proxy"
        proxyAddress.text = network.value === "Proxy" ? proxy : ""
        codexLogin = !!src.codex_login
        googleLogin = !!src.google_login
        pickedModelId = ""
        effortsTouched = false
        client.value = Object.keys(clients).find(name => clients[name] === targetKind) || "Hermes"
        build.value = effectiveLevel(src, "implement", targetKind, codexLogin)
        investigate.value = effectiveLevel(src, "investigate", targetKind, codexLogin)
        review.value = effectiveLevel(src, "review", targetKind, codexLogin)
        timeout.value = cfg.timeout_minutes
        tray.checked = cfg.tray
        allowAll.checked = allowAllActive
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
        limit.text = String(src.limit ?? 2)
        routeMembers.searchText = ""
        inspectedMember = ""
        copies = ({})
        if (routes) app.listings = app.bridge.modelOptions()
        memberModels = Object.assign({}, src.member_models || {})
        members = (src.members || []).slice()
        reviewPolicy = src.review_policy === "manual" ? "manual" : "always"
        reviewMode = src.review_mode === "specialized" ? "specialized" : "independent"
        reviewRoles = Object.assign({}, src.review_roles || {})
        memberEffort = Object.assign({}, src.member_effort || {})
        publicInstructions = src.public_instructions || ""
        choices = Object.keys(cfg.targets)
        form.contentY = 0
        shown = true
        if (targets) {
            readLocalModels(false)
            if (!adding && modelChoices.some(choice => choice.id === modelField.text))
                pickedModelId = modelField.text
        }
        updatingTarget = false
        forceActiveFocus()
    }
    function commit(remove) {
        if (remove && !removing) { removing = true; return }
        if (routes && !remove && !limit.valid) {
            issue = limit.rangeIssue
            limit.focusInput()
            revealFocusedField()
            return
        }
        if (routes && !remove && !routeHostChoice) {
            for (const id of members) {
                const pin = memberModels[id]
                if (memberUsesHost(id) || (!pin && !memberEffort[id])) continue
                if (pin && pin !== pin.trim()) {
                    issue = id + " · " + Skin.t("Enter the exact ID without spaces before or after it.")
                    routeMembers.openInspector(id)
                    return
                }
                const target = routeTarget(id)
                if (!target) continue
                const available = routeLevels(id)
                for (const [phase] of phaseChoices) {
                    const override = memberEffort[id]?.[phase]
                    if (!override && !pin) continue
                    const value = override || effectiveLevel(target, phase, target.kind, target.codex_login)
                    if (!available.includes(value)) {
                        issue = id + " · " + memberModelSummary(id) + " · " +
                            Skin.t("Choose a supported effort for %1.").arg(Skin.label(phase))
                        routeMembers.openInspector(id)
                        return
                    }
                }
            }
        }
        const previous = targets ? cfg.targets[key] : null
        const sameClient = previous && previous.kind === kind &&
            !!previous.codex_login === usesCodexLogin && !!previous.google_login === usesGoogleLogin
        const allowed = levels
        if (targets && !remove && effortIssue) {
            issue = effortIssue
            return
        }
        const overrides = {}
        if (targets && kind !== "zai") {
            const values = {implement: build.value, investigate: investigate.value, review: review.value}
            for (const phase of Object.keys(values)) {
                if (!sameClient || previous.phase_effort?.[phase] ||
                        values[phase] !== effectiveLevel(previous, phase, kind, codexLogin))
                    overrides[phase] = values[phase]
            }
        }
        const targetData = {
            name: label.text,
            kind: kind,
            model: modelField.text,
            host_choice: integrationHostChoice,
            profile: kind === "hermes" ? profile.text : (previous?.profile || "default"),
            effort: sameClient && (integrationHostChoice || allowed.includes(previous.effort))
                ? previous.effort : build.value,
            deep: sameClient && (integrationHostChoice || allowed.includes(previous.deep))
                ? previous.deep : review.value,
            phase_effort: overrides
        }
        if (usesCodexLogin) targetData.codex_login = true
        if (usesGoogleLogin) targetData.google_login = true
        targetData.proxy = relayed ? network.value.toLowerCase() : "default"
        if (targets && !remove && relayed && network.value === "Proxy") {
            targetData.proxy = proxyAddress.text.trim()
            if (["", "default", "direct"].includes(targetData.proxy)) {
                issue = "Enter a local HTTP proxy URL or @name."
                proxyAddress.focusInput()
                revealFocusedField()
                return
            }
        }
        const data = project ? {
            allow: google.checked,
            access: access,
            policy: strict ? {hosts: policyHosts.slice(), workers: Object.assign({}, policyWorkers)} : null
        } : prefs ?
            {name: label.text,timeout_minutes: timeout.value,tray: tray.checked,allow_all: allowAll.checked} : routes ?
            {
                name: label.text,
                enabled: enabledRoute.checked,
                host_choice: routeHostChoice,
                members: members,
                copies: copies,
                limit: limit.value,
                review_policy: reviewPolicy,
                review_mode: reviewMode,
                review_roles: reviewRoles,
                member_effort: memberEffort,
                member_models: memberModels,
                public_instructions: publicInstructions
            } : targetData
        const operation = remove ? "remove" : adding ? "add" : "edit"
        issue = app.bridge.saveEntry(group, remove ? key : slug.text, operation, data, key)
        if (!issue) {
            shown = false
            app.notify(remove ? Skin.t("Removed") : Skin.t("Changes saved"))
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
    function setMemberEffort(member, phase, level) {
        const next = Object.assign({}, memberEffort)
        const row = Object.assign({}, next[member] || {})
        if (level) row[phase] = level
        else delete row[phase]
        if (Object.keys(row).length) next[member] = row
        else delete next[member]
        memberEffort = next
    }
    function memberUsesHost(id) {
        return routeHostChoice || (!memberModels[id] && !!routeTarget(id)?.host_choice)
    }
    function memberModelSummary(id) {
        if (memberUsesHost(id)) return Skin.t("Host choice")
        return memberModels[id] || routeTarget(id)?.model || Skin.t("Unbound model")
    }
    function routeLevels(key) {
        const t = routeTarget(key)
        if (!t) return []
        const id = memberModels[key] || t.model || ""
        const levels = id ? (listings[sourceFor(key)]?.choices?.find(row => row.id === id)?.levels || []) : []
        const allowed = clientLevels(t.kind, t.codex_login)
        return allowed.filter(v => !levels.length || v === "default" || levels.includes(v))
    }
    function setMemberModel(member, id) {
        const next = Object.assign({}, memberModels)
        if (id) next[member] = id
        else delete next[member]
        memberModels = next
    }
    function toggle(member) {
        if (members.includes(member)) {
            if (inspectedMember === member) inspectedMember = ""
            members = members.filter(v => v !== member)
            setRole(member, "")
            clearMemberEffort(member)
            setMemberModel(member, "")
            const remaining = Object.assign({}, copies)
            delete remaining[member]
            copies = remaining
        } else {
            members = members.concat([member])
            app.refreshOptions(sourceFor(member))
        }
    }
    function clearMemberEffort(member) {
        if (!Object.prototype.hasOwnProperty.call(memberEffort, member)) return
        const next = Object.assign({}, memberEffort)
        delete next[member]
        memberEffort = next
    }
    function setRole(member, role) {
        const next = Object.assign({}, reviewRoles)
        if (!role) delete next[member]
        else next[member] = role
        reviewRoles = next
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
        property alias inputHints: input.inputMethodHints
        property string title
        function focusInput() { input.forceActiveFocus() }
        width: parent.width; spacing: 7
        Type { text: field.title; font.pixelSize: 12; color: Skin.quiet }
        C.TextField {
            id: input
            objectName: field.objectName ? field.objectName + "-input" : ""
            width: parent.width; height: 35; leftPadding: 10; rightPadding: 10
            Accessible.name: field.title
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
    component HostChoice: C.CheckBox {
        id: hostCheck
        width: parent.width
        implicitHeight: Math.max(34, contentItem.implicitHeight + 10)
        padding: 5
        spacing: 9
        focusPolicy: Qt.StrongFocus
        indicator: Rectangle {
            x: hostCheck.leftPadding; y: (hostCheck.height - height) / 2
            implicitWidth: 18; implicitHeight: 18; radius: 4
            color: hostCheck.checked ? Skin.accent : Skin.paper
            border.color: hostCheck.checked || hostCheck.visualFocus ? Skin.accent : Skin.muted
            Type {
                anchors.fill: parent; horizontalAlignment: Text.AlignHCenter
                text: hostCheck.checked ? "✓" : ""; color: Skin.contrast
                Accessible.ignored: true
            }
        }
        contentItem: Type {
            leftPadding: hostCheck.indicator.width + hostCheck.spacing
            text: hostCheck.text; font.weight: Font.Medium
            wrapMode: Text.Wrap; elide: Text.ElideNone
        }
        background: Rectangle {
            radius: 7; color: hostCheck.hovered ? Skin.hover : "transparent"
            border.color: hostCheck.visualFocus ? Skin.accent : "transparent"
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
        property string note: ""
        property bool capitalize: false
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
                    text: choose.capitalize ? Skin.roleLabel(modelData) : Skin.label(modelData)
                    hint: text
                    padding: 2; primary: choose.value === modelData
                    focusPolicy: Qt.StrongFocus
                    objectName: choose.objectName + "-" + modelData
                    width: (choose.width+3)/choose.options.length - 3 +
                        (choose === client ? (modelData === "Antigravity" ? 16 : modelData === "Z.ai" ? -16 : 0) : 0)
                    onClicked: {
                        if (choose.value === modelData) return
                        const old = choose.value
                        choose.value = modelData
                        choose.picked(modelData, old)
                    }
                }
            }
        }
        Type {
            visible: !!choose.note
            width: parent.width; wrapMode: Text.Wrap
            color: Skin.quiet; font.pixelSize: 12; lineHeight: 1.3
            text: Skin.t(choose.note)
        }
    }
    Rectangle {
        anchors.fill: parent; opacity: editor.reveal*.56; color: Skin.paper
        MouseArea { width: drawer.x; height: parent.height; onClicked: editor.shown = false }
    }
    Rectangle {
        id: drawer
        width: Math.min(editor.routes ? 540 : 446, parent.width); height: parent.height; color: Skin.rail
        x: parent.width - reveal * width
        Rectangle { width: 1; height: parent.height; color: Skin.hair }
        Type {
            x: 25; y: 23; font.weight: Font.DemiBold; font.pixelSize: 21
            text: editor.prefs ? Skin.t("Preferences") : Skin.t((editor.adding ? "New " : "Edit ") +
                ({projects:"Project",routes:"Route",targets:"Integration"})[editor.group])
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
                objectName: "editor-fields"
                width: form.width - 15; spacing: 15
                Grid {
                    id: identity
                    visible: !editor.project
                    width: parent.width; columns: editor.routes && width >= 390 ? 2 : 1
                    columnSpacing: 10; rowSpacing: fields.spacing
                    readonly property real fieldWidth: (width - (columns - 1) * columnSpacing) / columns
                    Field {
                        id: slug; objectName: "slug"; hint: "lowercase-id"
                        title: Skin.t(editor.routes ? "Route ID" : "Integration ID")
                        visible: editor.routes || editor.targets
                        width: identity.fieldWidth
                    }
                    Field {
                        id: label; objectName: "label"; title: Skin.t("Display name")
                        width: identity.fieldWidth
                    }
                }
                Type {
                    visible: !editor.adding && (editor.routes || editor.targets) && slug.text.trim() !== editor.key
                    text: editor.targets ? Skin.t("All routes using this integration will be updated.")
                        : enabledRoute.checked ? Skin.t("The new command will be") + " $" + slug.text.trim() + "."
                        : Skin.t("The route will remain disabled.")
                    width: parent.width; color: Skin.quiet; font.pixelSize: 12; wrapMode: Text.Wrap
                }
                Type {
                    visible: editor.project
                    text: slug.text; width: parent.width; mono: true; wrapMode: Text.Wrap
                }
                Row {
                    visible: editor.routes; width: parent.width; spacing: 16
                    Field {
                        id: limit
                        width: (parent.width - parent.spacing) / 2
                        objectName: "route-limit"
                        title: Skin.t("Max concurrent workers")
                        inputHints: Qt.ImhDigitsOnly
                        readonly property int maximum: 2147483647
                        readonly property string rangeIssue: Skin.t("Enter a whole number from 1 to") + " " + maximum + "."
                        readonly property real numericValue: Number(text)
                        readonly property bool valid: !/[^0-9]/.test(text) && numericValue >= 1 && numericValue <= maximum
                        readonly property int value: valid ? numericValue : 0
                        onValidChanged: if (valid && editor.issue === rangeIssue) editor.issue = ""
                    }
                    Column {
                        width: limit.width; spacing: 2
                        Toggle { id: enabledRoute; objectName: "route-enabled"; text: Skin.t("Enabled") }
                        Type {
                            width: parent.width; wrapMode: Text.Wrap
                            color: Skin.quiet; font.pixelSize: 12
                            text: Skin.t("Extra tasks wait in a queue")
                        }
                    }
                }
                Options {
                    id: client; objectName: "client"; title: Skin.t("Worker"); options: Object.keys(editor.clients)
                    visible: editor.targets
                    onPicked: (name, previous) => editor.pick(name, previous)
                }
                Field {
                    id: profile; objectName: "hermes-profile"; title: Skin.t("Hermes profile")
                    hint: Skin.t("default for the main profile")
                    visible: editor.targets && editor.kind === "hermes"
                }
                Toggle {
                    objectName: "codex-login"; text: Skin.t("Use Codex login"); focusPolicy: Qt.StrongFocus
                    visible: editor.targets && editor.kind === "hermes" && (Qt.platform.os === "osx" || editor.codexLogin)
                    checked: editor.codexLogin
                    onClicked: editor.codexLogin = checked
                }
                Toggle {
                    objectName: "google-login"; text: Skin.t("Use Google login"); focusPolicy: Qt.StrongFocus
                    visible: editor.targets && editor.kind === "agy" && (Qt.platform.os === "osx" || editor.googleLogin)
                    checked: editor.googleLogin
                    onClicked: editor.googleLogin = checked
                }
                HostChoice {
                    id: integrationHost
                    objectName: "integration-host-choice"
                    text: Skin.t("Let the host choose model and effort")
                    visible: editor.targets
                }
                Column {
                    visible: editor.targets
                    width: parent.width; spacing: 7
                    Type {
                        width: parent.width; wrapMode: Text.Wrap
                        visible: editor.integrationHostChoice
                        text: Skin.t("The host chooses from available models for each task.")
                        font.pixelSize: 12; color: Skin.quiet
                    }
                    Item {
                        visible: !editor.integrationHostChoice
                        width: parent.width; height: clearModel.height
                        Type {
                            text: Skin.t("Default model"); color: Skin.quiet; font.pixelSize: 12
                            height: clearModel.height
                        }
                        Button {
                            id: clearModel
                            objectName: "clear-model"
                            anchors.right: parent.right
                            text: Skin.t("Clear")
                            Accessible.name: Skin.t("Clear model")
                            plain: true
                            enabled: !!modelField.text
                            focusPolicy: Qt.StrongFocus
                            onClicked: {
                                editor.chooseModel("")
                                modelField.focusInput()
                            }
                        }
                    }
                    ModelOptions {
                        id: modelPicker
                        visible: !editor.integrationHostChoice
                        KeyNavigation.tab: refreshModels
                        objectName: "model-picker"
                        width: parent.width
                        choices: editor.modelChoices
                        selectedId: modelField.text
                        label: value => editor.modelChoiceLabel(value)
                        onPicked: id => editor.chooseModel(id)
                    }
                    Button {
                        id: refreshModels
                        objectName: "refresh-models"
                        text: Skin.t("Refresh models")
                        focusPolicy: Qt.StrongFocus
                        enabled: editor.validModelProfile && !editor.modelsLoading
                        onClicked: editor.requestModelRefresh()
                    }
                    Type {
                        width: parent.width; wrapMode: Text.Wrap
                        color: Skin.quiet; font.pixelSize: 12; lineHeight: 1.3
                        text: Skin.t("Refresh may contact the provider or use quota. It sends no project data or task prompt. Login and remaining quota are unverified.")
                    }
                    Type {
                        objectName: "model-status"
                        visible: !!text; width: parent.width; wrapMode: Text.Wrap
                        color: Skin.quiet; font.pixelSize: 12; lineHeight: 1.3
                        text: editor.modelsLoading ? Skin.t("Refreshing models…") : Skin.t(editor.modelReason) ||
                            (editor.modelChoices.length ? "" : Skin.t("No model choices available."))
                    }
                }
                Field {
                    id: modelField; objectName: "model"
                    title: ["opencode","zai"].includes(editor.kind)
                        ? Skin.t("Exact provider/model ID") : Skin.t("Exact model ID")
                    hint: ["opencode","zai"].includes(editor.kind)
                        ? Skin.t("Enter provider/model manually") : Skin.t("Enter an ID manually")
                    visible: editor.targets && !editor.integrationHostChoice
                    onTextChanged: {
                        if (editor.updatingTarget || !editor.shown || !editor.targets) return
                        if (editor.pickedModelId !== text) editor.pickedModelId = ""
                    }
                }
                Type {
                    objectName: "unbound-model-note"
                    visible: editor.targets && !editor.integrationHostChoice && !modelField.text
                    width: parent.width; wrapMode: Text.Wrap
                    color: Skin.quiet; font.pixelSize: 12
                    text: Skin.t("Leave the model blank to set it later in a route or workflow.")
                }
                Type {
                    objectName: "selected-model-source"
                    visible: editor.targets && !editor.integrationHostChoice && !!editor.currentModelChoice
                    width: parent.width; wrapMode: Text.Wrap
                    color: Skin.quiet; font.pixelSize: 12
                    text: editor.currentModelChoice ? editor.modelChoiceSource(editor.currentModelChoice) : ""
                }
                Type {
                    visible: editor.targets && !editor.integrationHostChoice
                    width: parent.width; wrapMode: Text.Wrap
                    color: Skin.quiet; font.pixelSize: 12; lineHeight: 1.3
                    text: ({
                        hermes: Skin.t("The default profile is the main Hermes profile. Its configured model is model.default."),
                        opencode: Skin.t("Use provider/model from a global OpenAI-compatible provider in OpenCode 2. Default effort uses the provider’s settings."),
                        zai: Skin.t("Use zai-coding-plan/model for a Coding Plan subscription or zai/model for the Z.ai API. Sign in through OpenCode 2 or set ZAI_API_KEY. The model sets the effort."),
                        codex: Skin.t("Uses your local Codex login with the exact OpenAI model ID."),
                        agy: Qt.platform.os === "linux"
                            ? Skin.t("Use the exact model ID supported by Antigravity and sign in through the system keyring.")
                            : Skin.t("Use the exact model ID supported by Antigravity.")
                    })[editor.kind]
                }
                Type {
                    readonly property var previous: editor.cfg.targets[editor.key]
                    visible: editor.targets && !editor.integrationHostChoice && !!modelField.text &&
                        (!previous || previous.model !== modelField.text || previous.kind !== editor.kind)
                    width: parent.width; wrapMode: Text.Wrap
                    color: Skin.quiet; font.pixelSize: 12
                    text: (previous ? previous.kind+" / "+previous.model+" → " : Skin.t("New integration") + " · ")+editor.kind+" / "+modelField.text+
                        ". " + Skin.t("Review grants in Projects and renew any workflow policy after saving.")
                }
                Type {
                    visible: editor.targets && Qt.platform.os === "linux" && (editor.usesGoogleLogin || editor.usesCodexLogin)
                    width: parent.width; wrapMode: Text.Wrap
                    text: Skin.t("This saved login option requires macOS. Review the account and billing source before switching.")
                }
                Type {
                    visible: !!editor.effortIssue
                    width: parent.width; wrapMode: Text.Wrap
                    text: editor.effortIssue
                }
                Options {
                    id: build; objectName: "effort-implement"; title: Skin.t("Implementation effort")
                    options: editor.levels; visible: editor.targets && !editor.integrationHostChoice && editor.kind !== "zai"
                    onPicked: editor.effortsTouched = true
                }
                Options {
                    id: investigate; objectName: "effort-investigate"; title: Skin.t("Investigation effort")
                    options: editor.levels; visible: editor.targets && !editor.integrationHostChoice && editor.kind !== "zai"
                    onPicked: editor.effortsTouched = true
                }
                Options {
                    id: review; objectName: "effort-review"; title: Skin.t("Review effort")
                    options: editor.levels; visible: editor.targets && !editor.integrationHostChoice && editor.kind !== "zai"
                    onPicked: editor.effortsTouched = true
                }
                Options {
                    id: network; objectName: "relay-network"; title: Skin.t("Model connection")
                    visible: editor.targets && editor.relayed
                    options: ["Default", "Direct", "Proxy"]
                }
                Field {
                    id: proxyAddress; objectName: "relay-proxy"
                    visible: network.visible && network.value === "Proxy"
                    title: Skin.t("Local HTTP CONNECT proxy or name")
                    hint: Skin.t("http://127.0.0.1:8080 or @work")
                }
                Type {
                    visible: network.visible; width: parent.width; wrapMode: Text.Wrap
                    color: Skin.quiet; font.pixelSize: 12; lineHeight: 1.3
                    text: network.value === "Proxy"
                        ? Skin.t("Use a local proxy without credentials. A failed connection stops the request. Recheck restricted projects after changes.")
                        : network.value === "Direct" ? Skin.t("Connect to the configured API or company gateway directly, ignoring proxy variables.")
                        : editor.kind === "hermes" && !editor.usesCodexLogin
                            ? Skin.t("OpenAI API follows HTTPS_PROXY and NO_PROXY in the launcher. Custom gateways use a direct connection.")
                            : Skin.t("The relay connects directly to the configured provider.")
                }
                NumberField { id: timeout; title: Skin.t("Timeout in minutes"); high: 180; visible: editor.prefs }
                Toggle { id: tray; text: Skin.t("Show tray indicator"); visible: editor.prefs }
                Column {
                    visible: editor.prefs; width: parent.width; spacing: 6
                    Toggle { id: allowAll; objectName: "allow-all"; text: Skin.t("Allow all") }
                    Type {
                        width: parent.width; wrapMode: Text.Wrap; color: Skin.quiet; font.pixelSize: 12; lineHeight: 1.3
                        text: Skin.t("Connected hosts can run any configured worker in a code folder, even outside Git, or without files. Providers may receive your code. Turn this off to restore project rules and account restrictions. Workflows keep their own approvals.")
                    }
                }
                Column {
                    visible: editor.project; width: parent.width; spacing: 6
                    Type {
                        visible: editor.allowAllActive
                        width: parent.width; wrapMode: Text.Wrap; color: Skin.accent; lineHeight: 1.32
                        text: Skin.t("Allow all is on. Route commands ignore project rules and account restrictions.")
                    }
                    Type {
                        width: parent.width; wrapMode: Text.Wrap; color: Skin.quiet; lineHeight: 1.32
                        text: editor.allowAllActive ? Skin.t("Changes here update the saved project rules.") : editor.strict
                            ? Skin.t("Only this Git root is registered. Strict policy denies all hosts and workers until explicitly approved below.")
                            : Skin.t("Workers receive a filtered copy of this Git root and a diff for reviews. Codex can coordinate. Hermes with a custom provider can run by default.")
                    }
                    Toggle { id: strictMode; objectName: "strict-policy"; text: Skin.t("Strict recipient policy") }
                    Column {
                        visible: !editor.strict; width: parent.width; spacing: 5
                        Toggle { id: google; objectName: "google-access"; text: "Antigravity · Google"; onCheckedChanged: editor.clearPreview() }
                        Type {
                            width: parent.width; wrapMode: Text.Wrap; color: Skin.quiet; lineHeight: 1.3; font.pixelSize: 12
                            visible: !editor.allowAllActive
                            text: Skin.t("Allow Google to process files and review diffs, and allow Antigravity to start routes here. This only affects Agent Routes.")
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
                                    text: grant.index === 0 ? Skin.t("Additional workers") : Skin.t("Start routes from")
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
                        Type { height: 32; color: Skin.accent; caps: true; text: Skin.t("Coordinator hosts") }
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
                        Type { height: 32; color: Skin.accent; caps: true; text: Skin.t("Pinned workers") }
                        Type {
                            visible: !editor.workerIds.length; width: parent.width
                            color: Skin.quiet; font.pixelSize: 12
                            text: Skin.t("No integrations configured.")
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
                                    text: Skin.t("Revoke previous grant")
                                    onClicked: editor.toggleWorker(workerGrant.modelData, true)
                                }
                            }
                        }
                    }
                    Type {
                        width: parent.width; wrapMode: Text.Wrap; color: Skin.quiet; font.pixelSize: 12
                        visible: !editor.allowAllActive
                        text: Skin.t("MCP installation connects a host. Project registration controls who may use this Git root. Workers read a filtered snapshot. Assigned paths limit which implementation changes can be accepted.")
                    }
                    Column {
                        visible: !editor.adding; width: parent.width; spacing: 10; topPadding: 8
                        Rectangle { width: parent.width; height: 1; color: Skin.hair }
                        Type { height: 26; color: Skin.accent; caps: true; text: Skin.t("Route preview") }
                        Type {
                            width: parent.width; wrapMode: Text.Wrap; color: Skin.quiet; font.pixelSize: 12; lineHeight: 1.3
                            text: Skin.t("Uses saved settings for this repository without starting workers. Login and remaining quota are unverified.")
                        }
                        Column {
                            width: parent.width; spacing: 7
                            Type { text: Skin.t("Route"); font.pixelSize: 12; color: Skin.quiet }
                            Type {
                                visible: !editor.routeIds.length; color: Skin.quiet; font.pixelSize: 12
                                text: Skin.t("No routes configured.")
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
                            Type { text: Skin.t("Host"); font.pixelSize: 12; color: Skin.quiet }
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
                            Type { text: Skin.t("Phase"); font.pixelSize: 12; color: Skin.quiet }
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
                            text: Skin.t("Check route")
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
                            border.color: (editor.previewResult?.allowed || editor.previewResult?.pending) ? Skin.hair : Skin.error
                            Column {
                                id: previewBody
                                x: 10; y: 10; width: parent.width - 20; spacing: 6
                                Type {
                                    objectName: "preview-status"
                                    text: Skin.t(editor.previewResult?.pending ? "Host choice at launch" : editor.previewResult?.allowed ? "Local checks passed" : "Blocked")
                                    color: (editor.previewResult?.allowed || editor.previewResult?.pending) ? Skin.accent : Skin.error
                                    font.weight: Font.DemiBold; caps: true
                                }
                                Type {
                                    objectName: "preview-summary"
                                    width: parent.width
                                    wrapMode: Text.Wrap; elide: Text.ElideNone
                                    textFormat: Text.PlainText
                                    mono: true; font.pixelSize: 11; lineHeight: 1.35
                                    color: Skin.ink
                                    text: (editor.previewResult?.summary || "").split("\n").map(line => Skin.t(line)).join("\n")
                                }
                            }
                        }
                    }
                }
                HostChoice {
                    id: routeHost
                    objectName: "route-host-choice"
                    text: Skin.t("Let the host choose agents, models and effort")
                    visible: editor.routes
                }
                Type {
                    visible: editor.routes && editor.routeHostChoice
                    width: parent.width; font.pixelSize: 12; color: Skin.quiet
                    wrapMode: Text.Wrap; text: Skin.t("Only these members are available. Required reviews still include everyone.")
                }
                Grid {
                    id: requirements
                    visible: editor.routes
                    width: parent.width; columns: width >= 390 ? 2 : 1
                    columnSpacing: 10; rowSpacing: fields.spacing
                    readonly property real fieldWidth: (width - (columns - 1) * columnSpacing) / columns
                    Options {
                        id: policyControl; objectName: "review-policy"
                        title: Skin.t("Review policy")
                        capitalize: true; options: ["always", "manual"]
                        width: requirements.fieldWidth
                        note: editor.reviewPolicy === "manual"
                            ? "Review runs only when explicitly requested."
                            : "The host launches a separate review after implementation."
                    }
                    Options {
                        id: modeControl; objectName: "review-mode"
                        title: Skin.t("Review mode")
                        capitalize: true; options: ["independent", "specialized"]
                        width: requirements.fieldWidth
                        note: editor.reviewMode === "specialized"
                            ? "Everyone sees the same full diff. Roles add focus without filtering files."
                            : "Everyone reviews the full diff against the same goal."
                    }
                }
                RouteMembers {
                    id: routeMembers
                    routeEditor: editor
                    width: parent.width
                    visible: editor.routes
                }
                Column {
                    objectName: "route-public-instructions"
                    visible: editor.routes && !!editor.publicInstructions
                    width: parent.width; spacing: 7
                    Type { text: Skin.t("Public instructions · informational only"); color: Skin.quiet; font.pixelSize: 12 }
                    Rectangle {
                        width: parent.width
                        height: instructionsText.implicitHeight + 16
                        radius: 8; color: Skin.paper
                        border.color: Skin.hair
                        Type {
                            id: instructionsText
                            objectName: "route-public-instructions-text"
                            x: 10; y: 8; width: parent.width - 20
                            wrapMode: Text.Wrap; elide: Text.ElideNone
                            textFormat: Text.PlainText
                            font.pixelSize: 12; lineHeight: 1.35; color: Skin.ink
                            text: editor.publicInstructions
                        }
                    }
                }
            }
        }
        Type {
            id: warning
            objectName: "editor-warning"
            x: 25; y: parent.height-height-77; width: parent.width-50; wrapMode: Text.Wrap
            text: editor.issue ? Skin.message(editor.issue) : (editor.removing ? Skin.t("Remove %1 from your settings?").arg(editor.key) : "")
            elide: Text.ElideNone
            color: Skin.error; font.pixelSize: 12
        }
        Button {
            objectName: "editor-remove"
            visible: !editor.adding && !editor.prefs; text: Skin.t(editor.removing ? "Confirm removal" : "Remove")
            plain: true; danger: true; x: 18; y: parent.height - 55
            onClicked: editor.commit(true)
        }
        Row {
            anchors.right: parent.right; anchors.rightMargin: 25; y: parent.height - 55; spacing: 8
            Button { text: Skin.t("Cancel"); onClicked: editor.shown = false }
            Button {
                objectName: "editor-save"; text: Skin.t("Save"); primary: true
                enabled: !editor.targets || !editor.modelsLoading
                onClicked: editor.commit(false)
            }
        }
    }
}
