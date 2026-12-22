pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C

Item {
    id: hosts
    required property var app
    readonly property var rows: app.bridge.mcpHosts
    readonly property int count: rows.filter(h=>h.state === "installed").length
    readonly property var states: ({available:"Detected",installed:"Installed",
        missing:"Not detected",conflict:"Check config",managed:"Managed",disabled:"Disabled"})

    Item {
        x: 32; y: 29; width: parent.width - 64; height: 110
        Type { caps: true; color: Skin.accent; text: Skin.t("05    /    Configuration") }
        Type {
            y: 22; text: Skin.t("MCP hosts"); font.pixelSize: 28; font.weight: Font.DemiBold; font.letterSpacing: -.7
        }
        Button {
            anchors.right: parent.right; y: 22; text: Skin.t("Refresh")
            objectName: "refresh-hosts"
            onClicked: hosts.app.bridge.detectHosts()
        }
        Type {
            y: 70; width: parent.width; color: Skin.quiet; wrapMode: Text.Wrap
            text: hosts.app.cfg.allow_all
                ? Skin.t("Allow all is on. Route commands ignore project rules and account restrictions.")
                : Skin.t("Start a route from a chat in these apps. Installation adds a local MCP server. Choose repository access in Projects.")
            lineHeight: 1.26
        }
    }

    Flickable {
        id: list
        x: 32; y: 154; width: parent.width-54; height: parent.height-y-50
        clip: true; boundsBehavior: Flickable.StopAtBounds
        contentHeight: entries.implicitHeight
        C.ScrollBar.vertical: C.ScrollBar {}
        Column {
            id: entries
            width: list.width - 10
            Repeater {
                model: hosts.rows
                delegate: Item {
                    id: host
                    required property var modelData
                    readonly property bool installed: modelData.state === "installed"
                    readonly property bool available: modelData.state === "available"
                    width: entries.width; height: Math.max(90,meta.implicitHeight+30)
                    Rectangle { width: parent.width; height: 1; color: Skin.hair }
                    Column {
                        id: meta
                        x: 0; width: action.x - 15; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                        Row {
                            spacing: 14
                            Type { text: host.modelData.name; font.pixelSize: 16; font.weight: Font.DemiBold }
                            Type {
                                height: parent.height; font.pixelSize: 11; mono: true
                                color: host.installed ? Skin.accent : Skin.quiet
                                text: hosts.states[host.modelData.state] || ""
                            }
                        }
                        Type {
                            text: host.modelData.path; mono: true; font.pixelSize: 11
                            width: parent.width; elide: Text.ElideMiddle; color: Skin.muted
                        }
                        Type {
                            visible: !!text; color: Skin.quiet; width: parent.width; wrapMode: Text.Wrap
                            font.pixelSize: 12
                            text: host.installed ? "Open a new chat to load the tools." :
                                  host.available ? "" : host.modelData.message
                        }
                    }
                    Button {
                        id: action
                        anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                        objectName: "install-" + host.modelData.id
                        width: 116; visible: host.available; enabled: visible
                        text: Skin.t("Install MCP"); primary: hovered || visualFocus
                        onClicked: {
                            const name = host.modelData.name
                            const error = hosts.app.bridge.installHost(host.modelData.id)
                            if (error) hosts.app.showError("Could not install MCP", name, error)
                            else hosts.app.notify("Installed in " + name + ". Open a new chat.")
                        }
                    }
                    Type {
                        visible: host.installed; anchors.right: parent.right; anchors.rightMargin: 12
                        height: parent.height; text: "✓"; font.pixelSize: 18; color: Skin.accent
                    }
                }
            }
        }
    }
    Rectangle { x: 32; width: parent.width-64; height: 1; y: parent.height - 50; color: Skin.hair }
    Type {
        x: 32; y: parent.height - 34; color: Skin.quiet; font.pixelSize: 12
        text: hosts.count + " of " + hosts.rows.length + " installed   ·   Local stdio"
    }
    Button {
        anchors.right: parent.right; anchors.rightMargin: 30; y: parent.height - 41
        text: Skin.t("Project access  ›"); plain: true
        onClicked: hosts.app.page = 3
    }
}
