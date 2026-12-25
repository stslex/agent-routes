import SwiftUI

/// A compact, single-selection control. Each choice has a stable value and a localized title.
public struct GlassSegments<Value: Hashable>: View {
    private let title: String
    private let choices: [(Value, String)]
    @Binding private var selection: Value
    @FocusState private var focused: Value?
    @Environment(\.controlSize) private var size
    @Environment(\.layoutDirection) private var direction
    @Environment(\.ryokuMotion) private var motion
    @Environment(\.ryokuPalette) private var palette

    public init(_ title: String, choices: [(Value, String)], selection: Binding<Value>) {
        self.title = title
        self.choices = choices
        self._selection = selection
    }

    private var height: CGFloat {
        switch size {
        case .mini: 22
        case .small: 26
        case .regular: 28
        default: RyokuMetrics.control
        }
    }

    public var body: some View {
        let slot = choices.firstIndex { $0.0 == selection }
        if !choices.isEmpty {
            GlassTrack(ids: choices.map(\.0), slot: slot, height: height) { width in
                ForEach(choices, id: \.0) { value, label in
                    let selected = value == selection
                    Button {
                        if !selected { selection = value }
                    } label: {
                        Text(verbatim: label)
                            .font(
                                .system(
                                    size: size == .mini ? 11 : 12, weight: selected ? .semibold : .medium)
                            )
                            .lineLimit(1).minimumScaleFactor(0.85)
                            .padding(.horizontal, 6)
                            .frame(width: width, height: height)
                            .contentShape(Rectangle())
                            .foregroundStyle(selected ? palette.selection : palette.primary)
                            .animation(motion.quick, value: selected)
                    }
                    .buttonStyle(ControlPressStyle())
                    .focused($focused, equals: value)
                    .accessibilityAddTraits(selected ? .isSelected : [])
                }
            }
            .onKeyPress(keys: [.leftArrow, .rightArrow]) { press in
                let forward = (press.key == .rightArrow) == (direction == .leftToRight)
                let index = choices.firstIndex { $0.0 == focused } ?? slot ?? 0
                let next = index + (forward ? 1 : -1)
                if choices.indices.contains(next) {
                    let value = choices[next].0
                    focused = value
                    if selection != value { selection = value }
                }
                return .handled
            }
            .accessibilityElement(children: .contain)
            .accessibilityLabel(title)
            .accessibilityValue(slot.map { choices[$0].1 } ?? "")
        }
    }
}
