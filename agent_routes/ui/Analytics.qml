pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic as C

FocusScope {
    id: analytics
    required property var app
    property bool shown: false
    property bool loaded: false
    property string overview: ""
    property var sections: []
    property string issue: ""
    property real reveal: shown ? 1 : 0
    Behavior on reveal { NumberAnimation { duration: 245; easing.type: Easing.OutCubic } }
    visible: reveal > 0
    enabled: shown
    focus: shown
    Keys.onEscapePressed: shown = false

    onShownChanged: {
        if (!shown) issue = ""
    }

    function open() {
        refresh()
        form.contentY = 0
        shown = true
        forceActiveFocus()
    }

    function refresh() {
        issue = ""
        try {
            const result = app.bridge.analytics()
            if (typeof result?.overview !== "string" || !result.sections)
                throw new Error("Could not load analytics.")
            overview = result.overview
            sections = Array.from(result.sections)
            loaded = true
        } catch (err) {
            overview = ""
            sections = []
            loaded = true
            issue = String(err || "Could not load analytics.")
        }
    }

    Rectangle {
        anchors.fill: parent; opacity: analytics.reveal * .56; color: Skin.paper
        MouseArea { width: drawer.x; height: parent.height; onClicked: analytics.shown = false }
    }

    Rectangle {
        id: drawer
        width: Math.min(520, Math.max(446, Math.round(parent.width * .58)))
        height: parent.height; color: Skin.rail
        x: parent.width - analytics.reveal * width
        Rectangle { width: 1; height: parent.height; color: Skin.hair }

        Type {
            id: heading
            x: 25; y: 23; font.weight: Font.DemiBold; font.pixelSize: 21
            text: Skin.t("Analytics")
        }

        Type {
            id: subtitle
            x: 25; y: heading.y + heading.height + 6; width: parent.width - 50
            wrapMode: Text.Wrap; elide: Text.ElideNone
            textFormat: Text.PlainText
            font.pixelSize: 12; lineHeight: 1.3; color: Skin.quiet
            text: Skin.t("Worker usage and review quality across all completed runs.")
        }

        Rectangle {
            id: divider
            x: 25; y: subtitle.y + subtitle.height + 12
            width: parent.width - 50; height: 1; color: Skin.hair
        }

        Flickable {
            id: form
            objectName: "analytics-form"
            x: 25; y: divider.y + 12; width: parent.width - 35
            height: Math.max(50, warning.y - y - 12); clip: true
            boundsBehavior: Flickable.StopAtBounds
            contentHeight: content.implicitHeight + 16
            C.ScrollBar.vertical: C.ScrollBar {}

            Column {
                id: content
                objectName: "analytics-content"
                width: form.width - 15; spacing: 14

                Rectangle {
                    objectName: "analytics-empty"
                    visible: analytics.loaded && !analytics.overview && analytics.sections.length === 0 && !analytics.issue
                    width: content.width
                    height: emptyLabel.implicitHeight + 24
                    radius: 8; color: Skin.paper
                    border.color: Skin.hair
                    Type {
                        id: emptyLabel
                        x: 12; y: 12; width: parent.width - 24
                        wrapMode: Text.Wrap; elide: Text.ElideNone
                        textFormat: Text.PlainText
                        color: Skin.quiet; font.pixelSize: 12
                        text: Skin.t("No completed runs recorded yet.")
                    }
                }

                Column {
                    visible: !!analytics.overview
                    width: content.width; spacing: 8
                    Type { caps: true; color: Skin.accent; text: Skin.t("Overview") }
                    Rectangle {
                        width: parent.width
                        height: overviewText.implicitHeight + 20
                        radius: 8; color: Skin.paper
                        border.color: Skin.hair
                        Type {
                            id: overviewText
                            objectName: "analytics-overview"
                            x: 10; y: 10; width: parent.width - 20
                            wrapMode: Text.Wrap; elide: Text.ElideNone
                            textFormat: Text.PlainText
                            mono: true; font.pixelSize: 11; lineHeight: 1.38
                            color: Skin.ink
                            text: analytics.overview
                        }
                    }
                }

                Repeater {
                    model: analytics.sections
                    delegate: Column {
                        id: section
                        required property int index
                        required property var modelData
                        readonly property var rows: Array.from(section.modelData?.rows || [])
                        objectName: "analytics-section-" + section.index
                        width: content.width; spacing: 8

                        Type {
                            objectName: "analytics-section-title-" + section.index
                            width: parent.width
                            caps: true; color: Skin.accent
                            wrapMode: Text.Wrap; elide: Text.ElideNone
                            textFormat: Text.PlainText
                            text: section.modelData?.title || ""
                        }

                        Type {
                            visible: section.rows.length === 0
                            width: parent.width
                            color: Skin.quiet; font.pixelSize: 12
                            text: Skin.t("No entries.")
                        }

                        Repeater {
                            model: section.rows
                            delegate: Rectangle {
                                id: rowCard
                                required property int index
                                required property var modelData
                                objectName: "analytics-row-" + section.index + "-" + rowCard.index
                                width: section.width
                                height: rowBody.implicitHeight + 18
                                radius: 8; color: Skin.paper
                                border.color: Skin.hair
                                Column {
                                    id: rowBody
                                    x: 10; y: 9; width: parent.width - 20; spacing: 5
                                    Type {
                                        objectName: "analytics-row-label-" + section.index + "-" + rowCard.index
                                        width: parent.width
                                        wrapMode: Text.Wrap; elide: Text.ElideNone
                                        textFormat: Text.PlainText
                                        font.pixelSize: 12; font.weight: Font.DemiBold
                                        color: Skin.ink
                                        text: rowCard.modelData?.label || ""
                                    }
                                    Type {
                                        objectName: "analytics-row-detail-" + section.index + "-" + rowCard.index
                                        width: parent.width
                                        wrapMode: Text.Wrap; elide: Text.ElideNone
                                        textFormat: Text.PlainText
                                        mono: true; font.pixelSize: 11; lineHeight: 1.38
                                        color: Skin.quiet
                                        text: rowCard.modelData?.detail || ""
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        Type {
            id: warning
            objectName: "analytics-issue"
            x: 25; y: parent.height - height - 77; width: parent.width - 50
            wrapMode: Text.Wrap; elide: Text.ElideNone
            textFormat: Text.PlainText
            text: analytics.issue
            color: Skin.error; font.pixelSize: 12
        }

        Row {
            anchors.right: parent.right; anchors.rightMargin: 25; y: parent.height - 55; spacing: 8
            Button {
                objectName: "analytics-refresh"
                text: Skin.t("Refresh")
                onClicked: analytics.refresh()
            }
            Button {
                objectName: "analytics-close"
                text: Skin.t("Close")
                primary: true
                onClicked: analytics.shown = false
            }
        }
    }
}
