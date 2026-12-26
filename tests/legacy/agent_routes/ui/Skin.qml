pragma Singleton
import QtQuick

QtObject {
    property var palette: ({})
    property string language: "en"
    property var strings: ({})
    property var overrides: ({})
    property var targets: []
    property var unbound: []
    readonly property var assigned: {
        const used = new Set(["self", "native", "route"].map(k => overrides[k]))
        const result = {}, count = colors.length - 3
        // Opening a template must not reassign the configured integrations.
        for (const group of [targets, unbound]) {
            const keys = group.map(id => "target:" + id)
            for (const key of keys) used.add(overrides[key])
            for (const key of keys) {
                if (validIndex(overrides[key])) continue
                const start = preferred(key)
                for (let i = 0; i < count; ++i) {
                    const index = 3 + (start - 3 + i) % count
                    if (!used.has(index)) {
                        used.add(index)
                        result[key] = index
                        break
                    }
                }
            }
        }
        return result
    }
    readonly property var colors: strings.colors || []
    readonly property bool dark: base.hslLightness < .5
    function t(key) {
        return language === "ru" ? strings.ru?.[key] ?? key : key
    }
    function label(key) {
        return t(strings.labels?.[key] ?? key)
    }
    function message(text) {
        return text.split("\n").map(line=>line.split(" · ").map(value=>t(value)).join(" · ")).join("\n")
    }
    function swatch(i) {
        const c = colors[i]
        return c ? (dark ? c.dark : c.light) : accent
    }
    function validIndex(i) { return Number.isInteger(i) && i >= 0 && i < colors.length }
    function colorIndex(key) {
        const saved = overrides[key]
        if (validIndex(saved)) return saved
        const role = ["self","native","route"].indexOf(key)
        if (role >= 0) return role
        return assigned[key] ?? preferred(key)
    }
    function preferred(key) {
        let hash = 0
        for (let i = 0; i < key.length; ++i) hash = (hash * 67 + key.charCodeAt(i)) >>> 0
        return 3 + hash % Math.max(1, colors.length - 3)
    }
    function tint(key) {
        return swatch(colorIndex(key))
    }
    readonly property SystemPalette platform: SystemPalette {}
    readonly property color base: palette.surface ?? platform.window
    readonly property color rail: palette.surfaceContainerLow ?? Qt.tint(base, alpha(ink, .025))
    readonly property color paper: palette.surfaceContainerLowest ?? (palette.surface ? Qt.tint(base, alpha(ink, .04)) : platform.base)
    readonly property color ink: palette.onSurface ?? platform.windowText
    readonly property color accent: palette.primary ?? platform.highlight
    readonly property color contrast: palette.onPrimary ?? platform.highlightedText
    readonly property color quiet: alpha(ink, .70)
    readonly property color muted: alpha(ink, .57)
    readonly property color hair: alpha(ink, .12)
    readonly property color hover: alpha(ink, .056)
    readonly property color chosen: alpha(accent, .14)
    readonly property color error: palette.error ?? (dark ? "#ffb4ab" : "#a32a25")
    readonly property string mono: "JetBrains Mono"
    function alpha(c: color, opacity: real): color {
        return Qt.rgba(c.r,c.g,c.b,opacity)
    }
    function duration(n) {
        const s = Math.max(0, Math.floor(n))
        return (s >= 3600 ? Math.floor(s/3600) + ":" : "") +
            String(Math.floor(s/60) % 60).padStart(2,"0") + ":" + String(s % 60).padStart(2,"0")
    }
    function roleLabel(role) {
        return typeof role === "string" ? t(role.charAt(0).toUpperCase() + role.slice(1)) : ""
    }
    function action(name) {
        return t(({read:"Read", edit:"Edit", write:"Write", execute:"Run", mcp:"MCP call",
            search:"Search", move:"Move", delete:"Delete", fetch:"Fetch", think:"Think"})[name] || "Tool")
    }
    function state(w) {
        return t(({queued:"Queued", preparing:"Preparing", connecting:"Connecting",
            done:"Done", failed:"Failed", cancelled:"Cancelled", interrupted:"Interrupted"})[w.state]
            || ({implement:"Coding", review:"Reviewing", investigate:"Investigating"})[w.phase] || "Working")
    }
    function symbol(w, now) {
        if (!w.live) return w.state || "branch"
        if (w.phase === "review" && w.tool === "read") return "review"
        const busy = ["pending","running","in_progress"].includes(w.toolStatus)
        const age = now - (w.steps?.[0]?.time ?? 0)
        if ((busy || (age < 4 && w.toolStatus !== "failed")) &&
                ["read","edit","write","mcp","search","execute"].includes(w.tool)) return w.tool
        return ({review:"review",investigate:"search"})[w.phase] || "branch"
    }
}
