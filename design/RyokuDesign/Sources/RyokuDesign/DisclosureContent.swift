import SwiftUI

/// The animated height participates in layout on every frame. Adjacent disclosures
/// can open and close together without drawing on top of each other.
public struct DisclosureContent<Content: View>: View {
    @Environment(\.ryokuMotion) private var motion
    private let expanded: Bool
    private let content: () -> Content

    public init(expanded: Bool, @ViewBuilder content: @escaping () -> Content) {
        self.expanded = expanded
        self.content = content
    }

    public var body: some View {
        Reveal(amount: expanded ? 1 : 0, content: content)
            .animation(motion.disclosure, value: expanded)
            .environment(\.ryokuFlushRow, false)
            .allowsHitTesting(expanded)
            .accessibilityHidden(!expanded)
    }

    private struct Reveal: View, Animatable {
        var amount: CGFloat
        let content: () -> Content
        nonisolated var animatableData: CGFloat {
            get { amount }
            set { amount = newValue }
        }

        var body: some View {
            if amount > 0 {
                VisibleHeight(amount: amount) {
                    VStack(alignment: .leading, spacing: 0) { content() }
                }
                .clipped()
                // A clip alone leaves the full-sized descendants in the hit-test tree.
                .contentShape(.interaction, Rectangle())
                .opacity(min(1, amount * 1.5))
                .preference(key: DisclosureReady.self, value: amount >= 1)
                .transition(.identity)
            }
        }
    }

    private struct VisibleHeight: Layout {
        let amount: CGFloat
        func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
            let ideal = subviews[0].sizeThatFits(.init(width: proposal.width, height: nil))
            return CGSize(width: ideal.width, height: ideal.height * amount)
        }
        func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ())
        {
            subviews[0].place(
                at: bounds.origin, anchor: .topLeading, proposal: .init(width: proposal.width, height: nil))
        }
    }
}
