import SwiftUI

/// A horizontal rule on a themed surface. A native divider can inherit
/// the secondary label color and turn solid white on a dark material.
public struct RyokuDivider: View {
    @Environment(\.ryokuPalette) private var palette
    @Environment(\.colorSchemeContrast) private var contrast
    @Environment(\.displayScale) private var scale

    public init() {}

    public var body: some View {
        Rectangle()
            .fill(palette.primary.opacity(contrast == .increased ? 0.4 : 0.16))
            .frame(height: 1 / max(1, scale))
            .accessibilityHidden(true)
    }
}

/// Keep the semantic color in a separate layer. macOS desaturates a native
/// tinted glass effect as soon as the application loses focus.
public struct RyokuGlass<Contour: InsettableShape>: View {
    @Environment(\.accessibilityReduceTransparency) private var opaque
    @Environment(\.colorScheme) private var scheme
    private let shape: Contour
    private let tint: Color

    public init(in shape: Contour, tint: Color = .clear) {
        self.shape = shape
        self.tint = tint
    }

    public var body: some View {
        ZStack {
            if opaque {
                shape.fill(Color(nsColor: .controlBackgroundColor))
            } else {
                ControlGlassMaterial()
                    .clipShape(shape)
                shape.fill(.white.opacity(scheme == .dark ? 0.11 : 0.70))
            }
            shape.fill(tint)
        }
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}

// Limit active appearance to the backdrop. Keyboard focus, hover and the
// enabled state of the controls still follow the window.
private struct ControlGlassMaterial: NSViewRepresentable {
    func makeNSView(context: Context) -> NSVisualEffectView {
        let view = NSVisualEffectView()
        view.blendingMode = .withinWindow
        view.material = .popover
        view.state = .active
        return view
    }

    func updateNSView(_ view: NSVisualEffectView, context: Context) {}
}

/// A single shared material for related controls. Content rows stay on the base surface.
public struct GlassBar<Content: View>: View {
    @Environment(\.accessibilityReduceTransparency) private var opaque
    @Environment(\.colorSchemeContrast) private var contrast
    private let content: Content
    public init(@ViewBuilder content: () -> Content) { self.content = content() }

    public var body: some View {
        HStack(spacing: 2) { content }
            .padding(3)
            .ryokuTheme()
            .background {
                Color.clear.modifier(ControlSurface(opaque: opaque, outlined: contrast == .increased))
            }
    }
}

struct ControlSurface: ViewModifier {
    @Environment(\.colorScheme) private var scheme
    @Environment(\.ryokuPalette) private var palette
    let opaque: Bool
    let outlined: Bool
    func body(content: Content) -> some View {
        content
            .background { RyokuGlass(in: Capsule()) }
            .overlay {
                if !opaque {
                    Capsule().strokeBorder(
                        LinearGradient(
                            colors: [
                                .white.opacity(scheme == .dark ? 0.30 : 0.85),
                                .white.opacity(0.03), .white.opacity(0.15),
                            ],
                            startPoint: .top, endPoint: .bottom), lineWidth: 0.8
                    )
                    .allowsHitTesting(false)
                }
            }
            .shadow(color: .black.opacity(opaque ? 0 : scheme == .dark ? 0.15 : 0.09), radius: 3, y: 1)
            .overlay {
                if outlined || opaque {
                    Capsule().strokeBorder(palette.primary.opacity(outlined ? 0.55 : 0.19)).allowsHitTesting(
                        false)
                }
            }
    }
}

/// Keeps the hit area still while the label responds to the pointer.
public struct ControlPressStyle: ButtonStyle {
    private let active: Bool
    public init(active: Bool = false) { self.active = active }
    public func makeBody(configuration: Configuration) -> some View {
        Press(configuration: configuration, active: active)
    }

    private struct Press: View {
        @Environment(\.ryokuMotion) var motion
        @Environment(\.ryokuPalette) var palette
        @Environment(\.isEnabled) var enabled
        @State private var hovered = false
        let configuration: Configuration
        let active: Bool
        var body: some View {
            configuration.label
                .scaleEffect(motion.enabled && configuration.isPressed ? 0.93 : 1)
                .foregroundStyle(active ? palette.selection : palette.primary)
                .background {
                    Capsule().fill(active ? palette.selection.opacity(0.15) : Color.clear)
                    Capsule().fill(
                        palette.primary.opacity(
                            configuration.isPressed ? 0.12 : hovered && enabled ? 0.07 : 0))
                }
                .contentShape(Rectangle())
                .opacity(enabled ? 1 : 0.55)
                .onHover { hovered = $0 }
                .animation(motion.quick, value: hovered)
                .animation(motion.quick, value: configuration.isPressed)
        }
    }
}

public struct StatusGlyph: View {
    @Environment(\.ryokuMotion) private var motion
    @Environment(\.colorSchemeContrast) private var contrast
    private let symbol: String
    private let tint: Color
    private let size: CGFloat

    public init(_ symbol: String, tint: Color, size: CGFloat = 30) {
        self.symbol = symbol
        self.tint = tint
        self.size = size
    }

    public var body: some View {
        let shape = RoundedRectangle(cornerRadius: size * 0.32, style: .continuous)
        Image(systemName: symbol)
            .font(.system(size: size * 0.51, weight: .semibold))
            .symbolRenderingMode(.hierarchical)
            .foregroundStyle(contrast == .increased ? .primary : tint)
            .contentTransition(motion.enabled ? .symbolEffect(.replace) : .identity)
            .animation(motion.settle, value: symbol)
            .frame(width: size, height: size)
            .background(tint.gradient.opacity(0.14), in: shape)
            .overlay(shape.strokeBorder(tint.opacity(contrast == .increased ? 0.7 : 0.13), lineWidth: 0.75))
    }
}

public struct ProgressRing<Content: View>: View {
    @Environment(\.ryokuMotion) private var motion
    private let fraction: Double
    private let tint: Color
    private let start: Color
    private let segments: Int?
    private let content: Content
    public init(
        value: Double, tint: Color = RyokuInk.accent, start: Color? = nil, segments: Int? = nil,
        @ViewBuilder content: () -> Content
    ) {
        self.segments = segments
        self.start = start ?? tint
        self.fraction = value.isFinite ? min(1, max(0, value)) : 0
        self.tint = tint
        self.content = content()
    }

    public var body: some View {
        ZStack {
            if let count = segments, count > 1 {
                let gradient = AngularGradient(
                    colors: [start, tint], center: .center, startAngle: .degrees(-90), endAngle: .degrees(270)
                )
                let ring = RingSegments(
                    fraction: fraction, count: count, firstCenter: .degrees(-90 + 180 / Double(count)),
                    gap: .degrees(7), lineWidth: 3, cornerRadius: 0.8)
                ring.track.fill(tint.opacity(0.16))
                ring.fill(gradient).animation(motion.emphasis, value: fraction)
            } else {
                let gradient = AngularGradient(colors: [start, tint], center: .center)
                Circle().strokeBorder(tint.opacity(0.16), lineWidth: 3)
                Circle().inset(by: 1.5).trim(from: 0, to: fraction)
                    .stroke(gradient, style: StrokeStyle(lineWidth: 3, lineCap: .round))
                    .rotationEffect(.degrees(-90))
                    .animation(motion.emphasis, value: fraction)
            }
            content
        }.aspectRatio(1, contentMode: .fit)
    }
}

/// An animatable fraction of a full ring. The end faces are radial and only
/// their corners are rounded, so adjacent segments remain distinct at small sizes.
public struct RingSegments: Shape {
    public var fraction: Double
    private let count: Int
    private let firstCenter: Angle
    private let gap: Angle
    private let lineWidth: CGFloat
    private let cornerRadius: CGFloat

    public init(
        fraction: Double, count: Int, firstCenter: Angle, gap: Angle,
        lineWidth: CGFloat, cornerRadius: CGFloat
    ) {
        self.fraction = fraction
        self.count = count
        self.firstCenter = firstCenter
        self.gap = gap
        self.lineWidth = lineWidth
        self.cornerRadius = cornerRadius
    }

    public var track: Self {
        var copy = self
        copy.fraction = 1
        return copy
    }

    public var animatableData: Double {
        get { fraction }
        set { fraction = newValue }
    }

    public func path(in rect: CGRect) -> Path {
        let outer = min(rect.width, rect.height) / 2
        let inner = outer - lineWidth
        guard count > 0, fraction.isFinite, fraction > 0, inner > 0, lineWidth > 0 else { return Path() }
        let center = CGPoint(x: rect.midX, y: rect.midY)
        func point(_ radius: CGFloat, _ angle: Double) -> CGPoint {
            CGPoint(x: center.x + radius * cos(angle), y: center.y + radius * sin(angle))
        }
        // Bound path complexity when the requested steps are smaller than a point.
        let count = min(self.count, max(1, Int(2 * Double.pi * inner)))
        let step = 2 * Double.pi / Double(count)
        let span = step - min(step * 0.32, max(0, gap.radians))
        let filled = min(1, fraction) * Double(count)
        var path = Path()
        for index in 0..<count {
            let length = span * min(1, filled - Double(index))
            if length < 1e-8 { break }
            let start = firstCenter.radians + Double(index) * step - span / 2
            let end = start + length
            // A partial segment can be narrower than the normal corner radius.
            let r = min(max(0, cornerRadius), lineWidth / 2, inner * length * 0.45)
            let a = r / outer
            let b = r / inner
            path.move(to: point(outer - r, start))
            path.addQuadCurve(to: point(outer, start + a), control: point(outer, start))
            path.addArc(
                center: center, radius: outer,
                startAngle: .radians(start + a), endAngle: .radians(end - a), clockwise: false)
            path.addQuadCurve(to: point(outer - r, end), control: point(outer, end))
            path.addLine(to: point(inner + r, end))
            path.addQuadCurve(to: point(inner, end - b), control: point(inner, end))
            path.addArc(
                center: center, radius: inner,
                startAngle: .radians(end - b), endAngle: .radians(start + b), clockwise: true)
            path.addQuadCurve(to: point(inner + r, start), control: point(inner, start))
            path.closeSubpath()
        }
        return path
    }
}

public struct ActivityRing: View {
    @Environment(\.ryokuMotion) private var motion
    private let size: CGFloat
    public init(size: CGFloat = 16) { self.size = size }

    public var body: some View {
        TimelineView(.animation(minimumInterval: 1 / 30, paused: !motion.enabled)) { context in
            let phase = context.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 1)
            Circle().trim(from: 0.04, to: 0.96)
                .stroke(
                    AngularGradient(
                        colors: [RyokuInk.accent.opacity(0.08), RyokuInk.accent],
                        center: .center), style: StrokeStyle(lineWidth: size * 0.115, lineCap: .round)
                )
                .rotationEffect(.degrees(motion.enabled ? 360 * phase : 0))
                .padding(size * 0.06)
        }.frame(width: size, height: size).accessibilityHidden(true)
    }
}
