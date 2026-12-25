import SwiftUI

/// One full-width label beside a real macOS switch. The two targets are
/// siblings so the native drag, keyboard and VoiceOver actions run only once.
public struct RyokuSwitchStyle: ToggleStyle {
    private let height: CGFloat
    private let inset: CGFloat

    public init(height: CGFloat = RyokuMetrics.formRow, inset: CGFloat = RyokuMetrics.inset) {
        self.height = height
        self.inset = inset
    }

    public func makeBody(configuration: Configuration) -> some View {
        ZStack(alignment: .trailing) {
            Button {
                configuration.isOn.toggle()
            } label: {
                configuration.label
                    .padding(.leading, inset)
                    .padding(.trailing, inset + 48)
                    .frame(maxWidth: .infinity, minHeight: height, alignment: .leading)
                    .contentShape(Rectangle())
            }
            .buttonStyle(RyokuActionStyle(.row))
            .focusable(false)
            .accessibilityHidden(true)

            Toggle(configuration)
                .toggleStyle(.switch)
                .labelsHidden()
                .fixedSize()
                .padding(.trailing, inset)
        }
    }
}

/// Set the row's layout and its hit area together, inside the button label.
public struct RyokuRowButton<Label: View>: View {
    private let height: CGFloat
    private let inset: CGFloat
    private let action: () -> Void
    private let label: Label

    public init(
        height: CGFloat = RyokuMetrics.control, inset: CGFloat = 0, action: @escaping () -> Void,
        @ViewBuilder label: () -> Label
    ) {
        self.height = height
        self.inset = inset
        self.action = action
        self.label = label()
    }

    public var body: some View {
        Button(action: action) {
            label
                .padding(.horizontal, inset)
                .frame(maxWidth: .infinity, minHeight: height, alignment: .leading)
                .contentShape(Rectangle())
        }
        .buttonStyle(RyokuActionStyle(.row))
    }
}

extension EnvironmentValues {
    // When the parent owns the outline, adjoining highlights meet at the divider.
    @Entry var ryokuFlushRow = false
}

extension ContainerValues {
    @Entry fileprivate var fillsFormRow = false
}

private struct RowSurface: ViewModifier {
    @Environment(\.ryokuMotion) private var motion
    let fill: Color

    func body(content: Content) -> some View {
        content
            .environment(\.ryokuFlushRow, true)
            .clipShape(RyokuMetrics.rowShape)
            .background {
                RyokuMetrics.rowShape.fill(fill)
                    .animation(motion.disclosure, value: fill)
                    .allowsHitTesting(false)
            }
    }
}

extension View {
    /// Share a single outline between a row's header, selection and expanded details.
    public func ryokuRowSurface(_ fill: Color = .clear) -> some View {
        modifier(RowSurface(fill: fill))
    }

    /// Let an interactive row own the insets so the whole row handles clicks.
    public func ryokuFullRow() -> some View {
        environment(\.ryokuFlushRow, true)
            .containerValue(\.fillsFormRow, true)
    }
}

public struct RyokuFormRows<Content: View>: View {
    private let content: Content

    public init(@ViewBuilder content: () -> Content) {
        self.content = content()
    }

    public var body: some View {
        Group(subviews: content) { items in
            VStack(spacing: 0) {
                ForEach(items) { item in
                    if item.id != items.first?.id {
                        RyokuDivider().padding(.horizontal, RyokuMetrics.inset)
                    }
                    if item.containerValues.fillsFormRow {
                        item
                    } else {
                        item.frame(maxWidth: .infinity, minHeight: RyokuMetrics.control, alignment: .leading)
                            .padding(.vertical, (RyokuMetrics.formRow - RyokuMetrics.control) / 2)
                            .padding(.horizontal, RyokuMetrics.inset)
                    }
                }
            }
        }
        .toggleStyle(RyokuSwitchStyle())
    }
}
