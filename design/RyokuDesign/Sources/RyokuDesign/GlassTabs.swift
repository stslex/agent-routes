import SwiftUI

public struct RyokuTab: Identifiable, Sendable {
    public let id: Int
    public let title: String
    public let symbol: String
    public let count: Int

    public init(id: Int, title: String, symbol: String, count: Int) {
        self.id = id
        self.title = title
        self.symbol = symbol
        self.count = count
    }
}

extension View {
    /// Keep a page's state alive without drawing two sets of labels on top
    /// of each other. Only the newly visible content settles into place.
    public func ryokuTabPage(active: Bool) -> some View {
        modifier(TabPage(active: active))
    }
}

private struct TabPage: ViewModifier {
    let active: Bool
    @Environment(\.ryokuMotion) private var motion
    @FocusState private var containsFocus: Bool

    func body(content: Content) -> some View {
        content
            .focused($containsFocus)
            .onChange(of: active) {
                if !active && containsFocus { containsFocus = false }
            }
            .transaction(value: active) { $0.animation = nil }
            .offset(y: active || !motion.enabled ? 0 : 6)
            .animation(active ? motion.settle : nil, value: active)
            .opacity(active ? 1 : 0)
            .transaction(value: active) { $0.animation = nil }
            .disabled(!active)
            .allowsHitTesting(active)
            .accessibilityHidden(!active)
    }
}

/// Landing points for a host that shares its symbols and counters with the tab bar.
public struct RyokuTabAnchors: PreferenceKey {
    public enum Part: Hashable, Sendable {
        case symbol(Int)
        case count(Int)
        case trackStart, trackEnd
    }
    public static var defaultValue: [Part: Anchor<CGPoint>] { [:] }
    public static func reduce(
        value: inout [Part: Anchor<CGPoint>], nextValue: () -> [Part: Anchor<CGPoint>]
    ) {
        value.merge(nextValue()) { _, new in new }
    }
}

/// Equal-width targets keep the pointer over the same tab as its count changes.
public struct GlassTabs: View {
    @Environment(\.ryokuMotion) private var motion
    @Environment(\.ryokuPalette) private var palette
    @Environment(\.layoutDirection) private var direction
    @FocusState private var focused: Int?
    private let items: [RyokuTab]
    @Binding private var selection: Int

    public init(_ items: [RyokuTab], selection: Binding<Int>) {
        self.items = items
        self._selection = selection
    }

    public var body: some View {
        GlassTrack(
            ids: items.map(\.id), slot: items.firstIndex { $0.id == selection },
            height: RyokuMetrics.control
        ) { width in
            ForEach(items) { item in
                let selected = item.id == selection
                Button {
                    if !selected { selection = item.id }
                } label: {
                    label(item, selected, icon: width >= 115)
                        .lineLimit(1)
                        .frame(width: width, height: RyokuMetrics.control)
                        .contentShape(Rectangle())
                }
                .buttonStyle(ControlPressStyle())
                .focusable()
                .focused($focused, equals: item.id)
                .accessibilityLabel(item.title)
                .accessibilityValue(String(item.count))
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }
        .onKeyPress(keys: [.leftArrow, .rightArrow]) { press in
            guard let index = items.firstIndex(where: { $0.id == (focused ?? selection) }) else {
                return .ignored
            }
            let forward = (press.key == .rightArrow) == (direction == .leftToRight)
            let next = (index + (forward ? 1 : items.count - 1)) % items.count
            focused = items[next].id
            selection = items[next].id
            return .handled
        }
        .transformAnchorPreference(key: RyokuTabAnchors.self, value: .topLeading) { $0[.trackStart] = $1 }
        .transformAnchorPreference(key: RyokuTabAnchors.self, value: .bottomTrailing) { $0[.trackEnd] = $1 }
        .accessibilityElement(children: .contain)
    }

    private func label(_ item: RyokuTab, _ selected: Bool, icon: Bool) -> some View {
        HStack(spacing: 6) {
            if icon {
                Image(systemName: item.symbol)
                    .font(.system(size: 13, weight: .medium))
                    .anchorPreference(key: RyokuTabAnchors.self, value: .center) { [.symbol(item.id): $0] }
                    .symbolEffect(.bounce, options: .nonRepeating, value: selected)
                    .symbolEffectsRemoved(!motion.enabled || !selected)
            }
            Text(item.title).font(.system(size: 13, weight: .medium))
            CountText(item.count)
                .font(RyokuType.badge)
                .padding(.horizontal, 5).frame(minWidth: 18, minHeight: 17)
                .background(.primary.opacity(0.075), in: Capsule())
                .anchorPreference(key: RyokuTabAnchors.self, value: .center) { [.count(item.id): $0] }
        }
        .foregroundStyle(selected ? palette.selection : palette.primary)
        .animation(motion.quick, value: selected)
    }
}

/// The same moving surface and equal hit targets for tabs and ordinary value pickers.
struct GlassTrack<ID: Hashable, Content: View>: View {
    let ids: [ID]
    let slot: Int?
    let height: CGFloat
    @ViewBuilder let content: (CGFloat) -> Content
    @Environment(\.ryokuPalette) private var palette
    @Environment(\.colorScheme) private var scheme
    @Environment(\.accessibilityReduceTransparency) private var opaque
    @Environment(\.colorSchemeContrast) private var contrast
    @Environment(\.layoutDirection) private var direction

    var body: some View {
        GeometryReader { proxy in
            let width = proxy.size.width / CGFloat(max(1, ids.count))
            if let slot {
                GlassSelection(
                    position: CGFloat(direction == .rightToLeft ? ids.count - slot - 1 : slot),
                    width: width, trackWidth: proxy.size.width,
                    height: proxy.size.height, opaque: opaque, outlined: contrast == .increased
                )
                // Changing the available choices is a new layout, not a selection change.
                .id(ids)
                .environment(\.layoutDirection, .leftToRight)
                .frame(width: proxy.size.width, height: proxy.size.height)
                .allowsHitTesting(false)
                .accessibilityHidden(true)
            }
            HStack(spacing: 0) { content(width) }
        }
        .frame(height: height)
        .padding(3)
        .background(palette.primary.opacity(scheme == .dark ? 0.07 : 0.115), in: Capsule())
        .clipShape(Capsule())
        // A form may animate the insertion of the next row. Never interpolate
        // the position of this track's children a second time in that transaction.
        .transaction { $0.animation = nil }
    }
}

private struct GlassSelection: View {
    @Environment(\.ryokuMotion) private var motion
    let position: CGFloat
    let width: CGFloat
    let trackWidth: CGFloat
    let height: CGFloat
    let opaque: Bool
    let outlined: Bool

    private struct Pose {
        var slot: CGFloat
        var stretch: CGFloat = 0
    }

    private struct Flight {
        let start: Date
        let track: KeyframeTimeline<Pose>

        init(at date: Date, from pose: Pose, to destination: CGFloat) {
            start = date
            let distance = min(2, abs(destination - pose.slot))
            let peak = 0.54 * min(distance, 1) + 0.16 * max(distance - 1, 0)
            track = KeyframeTimeline(initialValue: pose) {
                KeyframeTrack(\.slot) {
                    CubicKeyframe(destination, duration: 0.32, startVelocity: 0, endVelocity: 0)
                }
                KeyframeTrack(\.stretch) {
                    CubicKeyframe(peak, duration: 0.15, endVelocity: 0)
                    CubicKeyframe(-0.085, duration: 0.17, endVelocity: 0)
                    CubicKeyframe(0.022, duration: 0.08, endVelocity: 0)
                    CubicKeyframe(0, duration: 0.07, endVelocity: 0)
                }
            }
        }

        func pose(at date: Date) -> Pose {
            track.value(time: min(track.duration, max(0, date.timeIntervalSince(start))))
        }
    }

    @State private var restingSlot: CGFloat?
    @State private var flight: Flight?

    var body: some View {
        TimelineView(.animation(paused: flight == nil || !motion.enabled)) { context in
            let rest = Pose(slot: restingSlot ?? position)
            plate(motion.enabled ? flight?.pose(at: context.date) ?? rest : Pose(slot: position))
        }
        // Keep the presented slot until the first sample, even in a parent animation.
        .onChange(of: position, initial: true) { previous, next in
            restingSlot = next
            guard motion.enabled, previous != next else { return }
            let now = Date()
            let from = flight?.pose(at: now) ?? Pose(slot: previous)
            flight = Flight(at: now, from: from, to: next)
        }
        .onChange(of: motion.enabled) { flight = nil }
        .task(id: flight?.start) {
            guard let current = flight else { return }
            do { try await Task.sleep(for: .seconds(current.track.duration)) } catch { return }
            if current.start == flight?.start { flight = nil }
        }
    }

    private func plate(_ pose: Pose) -> some View {
        // Keep the caps round as the leading edge pulls away and the trailing edge catches up.
        let stretch = min(0.9, max(-0.1, pose.stretch))
        let span = min(trackWidth, width * (1 + stretch))
        let center = min(trackWidth - span / 2, max(span / 2, width * (pose.slot + 0.5)))
        let thickness = min(height + 3, height * (1 - stretch * (stretch < 0 ? 0.8 : 0.23)))
        return Capsule()
            .fill(
                LinearGradient(
                    colors: [
                        .white.opacity(opaque ? 0 : 0.18 + 0.2 * stretch),
                        .clear, RyokuInk.accent.opacity(opaque ? 0 : 0.07),
                    ],
                    startPoint: .topLeading, endPoint: .bottomTrailing)
            )
            .frame(width: span, height: thickness)
            .modifier(ControlSurface(opaque: opaque, outlined: outlined))
            .offset(x: center - trackWidth / 2)
            .transaction { $0.animation = nil }
    }
}
