pragma Singleton
import QtQuick

QtObject {
    property var palette: ({})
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
    readonly property color error: palette.error ?? ink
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
        return typeof role === "string" ? role.charAt(0).toUpperCase() + role.slice(1) : ""
    }
    function action(name) {
        return ({read:"Read", edit:"Edit", write:"Write", execute:"Run", mcp:"MCP call",
            search:"Search", move:"Move", delete:"Delete", fetch:"Fetch", think:"Think"})[name] || "Tool"
    }
    function state(w) {
        return ({queued:"Queued", preparing:"Preparing", connecting:"Connecting",
            done:"Done", failed:"Failed", cancelled:"Cancelled", interrupted:"Interrupted"})[w.state]
            || ({implement:"Coding", review:"Reviewing", investigate:"Investigating"})[w.phase] || "Working"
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
