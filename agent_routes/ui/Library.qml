pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C

Item {
    id: library
    required property var app
    readonly property int page: app.page
    readonly property string group: app.groups[page]
    readonly property var cfg: app.cfg
    readonly property bool projectsAllowAll: page === 3 && cfg.allow_all === true
    readonly property var catalog: cfg[group] || ({})
    readonly property var keys: page === 4 ? ["name", "timeout_minutes", "tray", "allow_all"] : Object.keys(catalog)
    readonly property var kinds: ["","route","integration","project","preferences","host"]
    readonly property bool preferences: page === 4
    property var listings: ({})
    function readModels() {
        listings = page === 2 ? app.bridge.modelOptions() : ({})
    }
    onCatalogChanged: readModels()
    Connections {
        target: library.app.bridge
        function onModelChoicesReady() { if (library.page === 2) library.readModels() }
    }
    function targetEffort(item, phase) {
        const pe = item?.phase_effort
        if (pe && typeof pe === "object" && pe[phase]) return pe[phase]
        return phase === "implement" ? (item?.effort || "") : (item?.deep || "")
    }
    function describe(item, key) {
        if (page === 1) {
            const specialized = item.review_mode === "specialized"
            const roles = item.review_roles || ({})
            const members = (item.members || []).map(m => {
                const target = cfg.targets[m]
                const name = target?.name || m
                const role = specialized ? Skin.roleLabel(roles[m]) : ""
                const member = role ? name + " (" + role + ")" : name
                if (item.host_choice) return member
                const pin = item.member_models?.[m]
                const model = !pin && target?.host_choice ? Skin.t("Host choice")
                    : pin || target?.model || Skin.t("Unbound model")
                return member + " · " + model
            }).join("    →    ")
            return item.host_choice ? [Skin.t("Host choice"), members].filter(Boolean).join(" · ") : members
        }
        if (page === 2) {
            if (item.kind === "hermes") return item.codex_login ? "Hermes · " + Skin.t("Codex login") : "Hermes · " + Skin.t("Profile") + " " + item.profile
            if (item.kind === "agy") return "Antigravity · ACP · " + (item.google_login
                ? Skin.t("Google login (agy)") : Qt.platform.os === "linux" ? Skin.t("System keyring") : Skin.t("Gemini API key"))
            return ({opencode:"OpenCode",codex:"Codex",zai:"Z.ai    /    OpenCode"})[item.kind] || ""
        }
        if (page === 3) return key
        return Skin.t(({name:"Title in the window and tray menu",timeout_minutes:"Maximum time per worker",
            tray:"Use a separate icon in the system tray",allow_all:"Project access for route commands"})[key] || "")
    }
    function title(item, key) {
        if (page === 3) return key.split("/").pop()
        if (preferences) return Skin.t(({name:"Display name",timeout_minutes:"Timeout",
            tray:"Tray indicator",allow_all:"Allow all"})[key])
        return item.name
    }
    function value(item, key) {
        if (page === 1) {
            const limit = item.limit ?? 2
            if (Skin.language === "ru") return "Параллельных агентов до " + limit
            return "Max " + limit + (limit === 1 ? " concurrent worker" : " concurrent workers")
        }
        if (page === 2) return item.host_choice ? Skin.t("Host choice") : item.model || Skin.t("Unbound model")
        if (page === 3) {
            if (projectsAllowAll) return ""
            const policy = cfg.policies?.[key]
            if (policy) {
                const hosts = (policy.hosts || []).length
                const workers = Object.keys(policy.workers || {}).length
                return Skin.t(hosts || workers ? "Strict policy" : "Strict · Deny all")
            }
            const count = (cfg.access?.[key] ?? []).length + (item ? 1 : 0)
            if (Skin.language === "ru" && count) return "Дополнительных прав · " + count
            return count ? count + " extra " + (count === 1 ? "permission" : "permissions") : Skin.t("Hermes only")
        }
        if (preferences) {
            if (key === "name") return cfg.name
            if (key === "timeout_minutes") return cfg.timeout_minutes + " " + Skin.t("min")
            return Skin.t(cfg[key] === true ? "On" : "Off")
        }
        return ""
    }
    function detail(item, key) {
        if (page === 1) {
            const policy = item.review_policy === "manual" ? "Manual" : "Always"
            const mode = item.review_mode === "specialized" ? "Specialized" : "Independent"
            return "$" + key + "  ·  " + Skin.t(policy) + " · " + Skin.t(mode)
        }
        if (page === 2) {
            const network = !item.proxy || item.proxy === "default" ? "" :
                item.proxy === "direct" ? Skin.t(" · Direct") :
                item.proxy.startsWith("@") ? " · " + item.proxy : Skin.t(" · Local proxy")
            if (item.host_choice) return network.slice(3)
            if (item.kind === "zai") return Skin.t("Model default") + network
            const impl = targetEffort(item, "implement")
            const inv = targetEffort(item, "investigate")
            const rev = targetEffort(item, "review")
            if (Skin.language === "ru" && (impl || inv || rev))
                return "Реализация " + Skin.label(impl) + " · Анализ " + Skin.label(inv) + " · Ревью " + Skin.label(rev) + network
            if (impl || inv || rev) return "Build " + impl + " · Investigate " + inv + " · Review " + rev + network
        }
        if (page === 3 && !projectsAllowAll) {
            const policy = cfg.policies?.[key]
            if (!policy) return ""
            const hosts = (policy.hosts || []).length
            const workers = Object.keys(policy.workers || {}).length
            if (!hosts && !workers) return ""
            if (Skin.language === "ru") return "Ведущих · " + hosts + "   /   Агентов · " + workers
            return hosts + (hosts === 1 ? " host" : " hosts") + "   /   " +
                workers + (workers === 1 ? " worker" : " workers")
        }
        return ""
    }
    onPageChanged: if (body) body.contentY = 0

    Item {
        id: header
        x: 32; y: 29; width: parent.width - 64
        height: Math.max(118, intro.y + intro.implicitHeight + 20)
        Type { caps: true; text: "0" + library.page + "    /    " + Skin.t("Configuration"); color: Skin.accent }
        Type {
            y: 22; text: library.app.pages[library.page] || ""
            font.pixelSize: 28; font.weight: Font.DemiBold; font.letterSpacing: -.7
        }
        Row {
            anchors.right: parent.right; y: 23; spacing: 8
            Button { objectName: "routes-workflow"; visible: library.page === 1; text: Skin.t("Workflows"); onClicked: library.app.openWorkflow() }
            Button {
                objectName: "routes-export-preset"
                visible: library.page === 1
                text: Skin.t("Export")
                onClicked: library.app.openPresets("export")
            }
            Button {
                objectName: "routes-import-preset"
                visible: library.page === 1
                text: Skin.t("Import")
                onClicked: library.app.openPresets("import")
            }
            Button {
                objectName: "bulk-open"
                visible: library.page === 3
                text: Skin.t("Bulk access")
                onClicked: library.app.openBulk()
            }
            Button {
                objectName: "setup-open"
                visible: library.preferences
                text: Skin.t("Setup assistant")
                onClicked: library.app.openSetup()
            }
            Button {
                objectName: "library-add"
                primary: true
                text: library.preferences ? Skin.t("Edit preferences") :
                    Skin.language === "ru" ? "+   Добавить" : "+   Add " + library.kinds[library.page]
                onClicked: library.app.edit("")
            }
        }
        Type {
            id: intro
            objectName: "library-intro"
            y: 70; width: parent.width; wrapMode: Text.Wrap
            color: library.projectsAllowAll ? Skin.accent : Skin.quiet
            text: library.projectsAllowAll
                ? Skin.t("Allow all is on. Route commands ignore project rules and account restrictions.")
                : Skin.t(["","A connected host coordinates the route. Set the number of workers that can run at once, the integration order, and the review policy.",
                    "Choose a worker and set model and effort defaults, or let the host choose.",
                    "Register the exact Git root and choose which hosts and workers may use it. To skip registration, enable Allow all in Preferences.",
                    "Changes apply to new runs. Active workers keep their settings.",""][library.page])
        }
    }
    Flickable {
        id: body
        width: parent.width - 44; x: 22; y: header.y + header.height
        height: parent.height-y-16; clip: true
        contentHeight: contents.implicitHeight
        boundsBehavior: Flickable.StopAtBounds
        C.ScrollBar.vertical: C.ScrollBar {}
        Column {
            id: contents
            width: body.width
            InterfacePreferences {
                app: library.app; visible: library.preferences
                x: 10; width: parent.width - 20
            }
            Item { visible: library.preferences; width: 1; height: 20 }
            Type {
                x: 10; visible: !library.keys.length; height: 68; color: Skin.quiet
                text: Skin.t(["", "No routes yet", "No integrations yet", "No projects yet"][library.page] || "")
            }
            Repeater {
                model: library.keys
                delegate: C.AbstractButton {
                    id: entry
                    required property string modelData
                    required property int index
                    readonly property var dataRow: library.catalog[modelData] ?? ({})
                    width: contents.width
                    height: library.page === 1 ? 103 : 86 + (alternatives.visible ? alternatives.implicitHeight + 10 : 0)
                    text: library.title(dataRow,modelData) || ""
                    onClicked: library.app.edit(library.preferences ? "" : modelData)
                    background: Rectangle {
                        radius: 11; color: entry.hovered || entry.visualFocus ? Skin.hover : "transparent"
                        Behavior on color { ColorAnimation { duration: 150 } }
                    }
                    Rectangle { x: 10; width: parent.width-20; height: 1; color: Skin.hair }
                    Type {
                        x: 11; height: parent.height
                        mono: true; color: entry.hovered ? Skin.accent : Skin.muted
                        text: String(entry.index+1).padStart(2,"0")
                    }
                    Type {
                        x: 46; y: library.page === 1 ? 17 : 20; width: meta.x-x-12
                        text: entry.text; font.weight: Font.DemiBold; font.pixelSize: 15
                    }
                    Type {
                        visible: library.page === 1
                        objectName: "library-members-" + entry.modelData
                        x: 46; y: 42; width: meta.x-x-12
                        text: {
                            const count = entry.dataRow.members?.length ?? 0
                            if (Skin.language === "ru")
                                return (entry.dataRow.enabled === false ? "Отключено · " : "") + "Интеграций · " + count
                            return (entry.dataRow.enabled === false ? "Disabled · " : "") +
                                count + (count === 1 ? " integration" : " integrations")
                        }
                        color: Skin.quiet; font.pixelSize: 12
                    }
                    Type {
                        objectName: "library-describe-" + library.group + "-" + entry.modelData
                        x: 46; y: library.page === 1 ? 65 : 48; width: meta.x-x-12
                        color: Skin.quiet; font.pixelSize: 12; elide: Text.ElideMiddle; showFull: true
                        text: library.describe(entry.dataRow,entry.modelData)
                    }
                    Type {
                        id: alternatives
                        objectName: "library-models-" + entry.modelData
                        x: 46; y: 73; width: parent.width - x - 40
                        visible: library.page === 2 && !entry.dataRow.host_choice && !!text
                        wrapMode: Text.Wrap
                        elide: Text.ElideNone
                        mono: true; color: Skin.quiet
                        text: (library.listings[entry.modelData]?.choices || [])
                            .filter(c => c.id && c.id !== entry.dataRow.model).map(c => c.id).join("   ·   ")
                    }
                    Column {
                        id: meta
                        width: Math.min(parent.width * .55,
                            Math.max(library.page === 2 ? 270 : 220, parent.width * .38))
                        anchors.right: parent.right; anchors.rightMargin: 40; y: ((library.page === 1 ? 103 : 86) - height) / 2
                        spacing: 7
                        Type {
                            objectName: "library-value-" + library.group + "-" + entry.modelData
                            width: parent.width; horizontalAlignment: Text.AlignRight; showFull: true
                            text: library.value(entry.dataRow,entry.modelData); mono: true; color: Skin.ink
                        }
                        Type {
                            visible: library.page === 1
                            objectName: "library-queue-" + entry.modelData
                            width: parent.width; horizontalAlignment: Text.AlignRight; showFull: true
                            text: Skin.t("Extra tasks wait in a queue"); color: Skin.quiet; font.pixelSize: 12
                        }
                        Type {
                            objectName: "library-detail-" + library.group + "-" + entry.modelData
                            width: parent.width; horizontalAlignment: Text.AlignRight; showFull: true
                            visible: !!text; color: Skin.quiet; mono: library.page !== 2; font.pixelSize: 11
                            text: library.detail(entry.dataRow, entry.modelData)
                        }
                    }
                    Type { anchors.right: parent.right; anchors.rightMargin: 12; height: parent.height
                        text: "›"; color: entry.hovered ? Skin.accent : Skin.muted; font.pixelSize: 21 }
                    HoverHandler { cursorShape: Qt.PointingHandCursor }
                }
            }
        }
    }
}
