import SwiftUI

extension View {
    /// Install on a vertical scroll view. Each scroll view owns its pending request.
    public func ryokuDisclosureScroll(active: Bool = true, reader: ScrollViewProxy? = nil) -> some View {
        modifier(DisclosureScroll(active: active, reader: reader))
    }

    /// Include the header and the expanding content in the target.
    public func ryokuRevealOnExpansion(_ expanded: Bool) -> some View {
        modifier(DisclosureTarget(expanded: expanded))
    }
}

@MainActor private final class RevealRequest {
    var pending: Namespace.ID?
}

private struct DisclosureContext {
    let proxy: ScrollViewProxy
    let request: RevealRequest
}

extension EnvironmentValues {
    @Entry fileprivate var disclosureContext: DisclosureContext?
}

private struct DisclosureScroll: ViewModifier {
    let active: Bool
    let reader: ScrollViewProxy?
    @State private var request = RevealRequest()

    func body(content: Content) -> some View {
        if let reader {
            container(content, reader)
        } else {
            ScrollViewReader { container(content, $0) }
        }
    }

    private func container(_ content: Content, _ reader: ScrollViewProxy) -> some View {
        content
            .environment(
                \.disclosureContext,
                active ? DisclosureContext(proxy: reader, request: request) : nil
            )
            .onScrollPhaseChange { _, phase in
                if phase == .interacting || phase == .tracking { request.pending = nil }
            }
            .onChange(of: active) { request.pending = nil }
            .onDisappear { request.pending = nil }
    }
}

private struct DisclosureTarget: ViewModifier {
    let expanded: Bool
    @Namespace private var id
    @Environment(\.disclosureContext) private var context
    @Environment(\.ryokuMotion) private var motion
    @State private var visibility = Visibility.visible

    private enum Visibility { case visible, clipped, oversized }

    func body(content: Content) -> some View {
        content
            .id(id)
            .onGeometryChange(for: Visibility.self) { geometry in
                guard let viewport = geometry.bounds(of: .scrollView),
                    geometry.size.height > viewport.maxY
                else { return .visible }
                return geometry.size.height > viewport.height ? .oversized : .clipped
            } action: {
                visibility = $0
            }
            .onChange(of: expanded) {
                guard let request = context?.request else { return }
                if expanded {
                    request.pending = id
                } else if request.pending == id {
                    request.pending = nil
                }
            }
            .onDisappear {
                if context?.request.pending == id { context?.request.pending = nil }
            }
            .onPreferenceChange(DisclosureReady.self) { ready in
                // Read the final geometry after the layout pass, including the
                // single-pass case when the user has turned motion off.
                guard ready else { return }
                Task { @MainActor in
                    guard let context, context.request.pending == id else { return }
                    context.request.pending = nil
                    guard visibility != .visible else { return }
                    let anchor: UnitPoint? = visibility == .oversized ? .top : nil
                    withAnimation(motion.settle) { context.proxy.scrollTo(id, anchor: anchor) }
                }
            }
            // Nested disclosures own their requests independently.
            .transformPreference(DisclosureReady.self) { $0 = false }
    }
}

struct DisclosureReady: PreferenceKey {
    static let defaultValue = false

    static func reduce(value: inout Bool, nextValue: () -> Bool) {
        value = value || nextValue()
    }
}
