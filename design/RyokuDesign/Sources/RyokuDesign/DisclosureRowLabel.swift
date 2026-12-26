import SwiftUI

/// The accessory and disclosure indicator share a column across compact and regular lists.
public struct DisclosureRowLabel: View {
    @Environment(\.ryokuMotion) private var motion
    @Environment(\.ryokuPalette) private var palette
    @State private var visible = false
    private let title: String
    private let detail: String
    private let identifier: String
    private let glyph: StatusGlyph
    private let metrics: RyokuMetrics
    private let expanded: Bool
    private let expandable: Bool
    private let running: Bool
    private let important: Bool
    private let tint: Color

    public init(
        title: String, detail: String, identifier: String = "", symbol: String, tint: Color,
        metrics: RyokuMetrics = .init(), expanded: Bool = false, important: Bool = false,
        expandable: Bool = true, running: Bool = false
    ) {
        self.tint = tint
        self.title = title
        self.detail = detail
        self.identifier = identifier
        self.glyph = StatusGlyph(symbol, tint: tint, size: metrics.glyphSize)
        self.metrics = metrics
        self.expanded = expanded
        self.expandable = expandable
        self.running = running
        self.important = important
    }

    public var body: some View {
        HStack(spacing: metrics.rowGap) {
            if running && motion.enabled {
                glyph
                    .symbolEffect(.variableColor.iterative.reversing, options: .repeating, isActive: visible)
                    .onAppear { visible = true }
                    .onScrollVisibilityChange(threshold: 0.1) { visible = $0 }
                    .onDisappear { visible = false }
                    .accessibilityHidden(true)
            } else {
                glyph.accessibilityHidden(true)
            }
            VStack(alignment: .leading, spacing: 3) {
                HStack(alignment: .firstTextBaseline, spacing: RyokuMetrics.gap) {
                    Text(title).font(RyokuType.rowTitle)
                        .foregroundStyle(palette.primary)
                        .lineLimit(expanded || !expandable ? nil : metrics.compact ? 1 : 2)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if !identifier.isEmpty {
                        Text(identifier).font(RyokuType.identifier).foregroundStyle(palette.secondary)
                            .lineLimit(1).truncationMode(.middle).layoutPriority(1)
                    }
                }
                if !detail.isEmpty {
                    Text(detail).font(RyokuType.detail)
                        .foregroundStyle(important ? tint : palette.secondary)
                        .lineLimit(expanded || !expandable ? nil : 2)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            if expandable { DisclosureMark(expanded: expanded).foregroundStyle(palette.secondary) }
        }
        .multilineTextAlignment(.leading)
        .padding(.vertical, metrics.compact ? 2 : 5)
        .frame(minHeight: metrics.rowHeight)
        .contentShape(Rectangle())
    }
}
