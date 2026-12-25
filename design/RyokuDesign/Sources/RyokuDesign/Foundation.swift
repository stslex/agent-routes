import SwiftUI

public struct RyokuMetrics: Sendable {
    public static let inset: CGFloat = 16
    public static let gap: CGFloat = 8
    public static let control: CGFloat = 32
    public static let formRow: CGFloat = 40
    public static let rowRadius: CGFloat = 13
    public static var rowShape: RoundedRectangle {
        RoundedRectangle(cornerRadius: rowRadius, style: .continuous)
    }
    public static var formShape: RoundedRectangle {
        RoundedRectangle(cornerRadius: 17, style: .continuous)
    }

    public let compact: Bool
    public init(compact: Bool = false) { self.compact = compact }
    public var rowHeight: CGFloat { compact ? 40 : 52 }
    public var glyphSize: CGFloat { compact ? 24 : 30 }
    public var rowGap: CGFloat { 10 }
}

public enum RyokuType {
    public static let title = Font.system(size: 20, weight: .semibold, design: .rounded)
    public static let section = Font.system(size: 13, weight: .semibold)
    public static let rowTitle = Font.system(size: 14, weight: .medium)
    public static let detail = Font.system(size: 12)
    public static let identifier = Font.system(size: 11, weight: .medium, design: .monospaced)
    public static let badge = Font.system(size: 11, weight: .semibold, design: .rounded)
}

/// Animate a change in meaning, never a polling cycle.
public struct RyokuMotion: Sendable {
    public let enabled: Bool
    public var quick: Animation? { enabled ? .easeOut(duration: 0.12) : nil }
    public var settle: Animation? { enabled ? .smooth(duration: 0.21) : nil }
    public var emphasis: Animation? { enabled ? .spring(duration: 0.29, bounce: 0.12) : nil }
    public var disclosure: Animation? {
        enabled ? .timingCurve(0.28, 0.03, 0.18, 1, duration: 0.30) : nil
    }
    public var reveal: AnyTransition {
        enabled ? .opacity.combined(with: .offset(y: -4)) : .identity
    }
}

extension EnvironmentValues {
    @Entry fileprivate var ryokuMotionEnabled = true
    public var ryokuMotion: RyokuMotion {
        RyokuMotion(enabled: ryokuMotionEnabled && !accessibilityReduceMotion)
    }
}

extension View {
    /// An app may opt out. The system Reduce Motion preference always wins.
    public func ryokuMotion(_ enabled: Bool) -> some View {
        environment(\.ryokuMotionEnabled, enabled)
    }
}

public struct CountText: View {
    @Environment(\.ryokuMotion) private var motion
    private let value: Int
    public init(_ value: Int) { self.value = value }
    public var body: some View {
        Text(verbatim: String(value)).monospacedDigit()
            .contentTransition(motion.enabled ? .numericText(value: Double(value)) : .identity)
            .animation(motion.settle, value: value)
    }
}

public struct DisclosureMark: View {
    @Environment(\.ryokuMotion) private var motion
    @Environment(\.layoutDirection) private var direction
    private let expanded: Bool
    public init(expanded: Bool) { self.expanded = expanded }
    public var body: some View {
        Image(systemName: "chevron.forward")
            .font(.system(size: 10, weight: .bold)).frame(width: 12, height: 12)
            .rotationEffect(.degrees(expanded ? (direction == .rightToLeft ? -90 : 90) : 0))
            .animation(motion.disclosure, value: expanded)
            .accessibilityHidden(true)
    }
}
