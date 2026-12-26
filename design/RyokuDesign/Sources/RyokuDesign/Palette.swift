import SwiftUI

/// Label colors belong to the window's appearance. In particular, a material
/// changing vibrancy when the window resigns key must not recolor the text.
public struct RyokuPalette: Equatable, Sendable {
    public let primary: Color
    public let secondary: Color
    public let selection: Color

    public init(scheme: ColorScheme, contrast: ColorSchemeContrast) {
        let dark = scheme == .dark
        let strong = contrast == .increased
        primary = strong ? (dark ? .white : .black) : Color(white: dark ? 0.94 : 0.105)
        secondary = Color(white: strong ? (dark ? 0.88 : 0.20) : (dark ? 0.73 : 0.345))
        selection = strong ? primary : RyokuInk.selectionColor(dark: dark)
    }
}

extension EnvironmentValues {
    @Entry fileprivate var ryokuWindowPalette: RyokuPalette?
    public var ryokuPalette: RyokuPalette {
        ryokuWindowPalette ?? RyokuPalette(scheme: colorScheme, contrast: colorSchemeContrast)
    }
}

extension View {
    /// Resolve once per window, before a sidebar or glass can override local styling.
    public func ryokuTheme() -> some View { modifier(RyokuTheme()) }
}

private struct RyokuTheme: ViewModifier {
    @Environment(\.ryokuPalette) private var palette

    func body(content: Content) -> some View {
        content.foregroundStyle(palette.primary)
            .environment(\.ryokuWindowPalette, palette)
            .transaction(value: palette) { $0.animation = nil }
    }
}

private struct DetailInk: ShapeStyle {
    func resolve(in environment: EnvironmentValues) -> Color {
        environment.ryokuPalette.secondary
    }
}

/// Semantic inks for small symbols and short text on window and popover materials.
public enum RyokuInk {
    // Set on detail labels only. Setting a second foreground style on an entire
    // form would also override AppKit's checkboxes, dividers and SF Symbol fills.
    public static var secondary: some ShapeStyle { DetailInk() }
    private static let blue = (light: 0x075ec6, dark: 0x78baff)
    public static let accent = adaptive(blue.light, blue.dark)
    public static let positive = adaptive(0x137543, 0x60dea0)
    public static let caution = adaptive(0xa34b00, 0xffb35d)
    public static let critical = adaptive(0xc42739, 0xff828b)
    public static let review = adaptive(0x7343c8, 0xc3a0ff)
    public static let teal = adaptive(0x006f78, 0x64d9da)

    fileprivate static func selectionColor(dark: Bool) -> Color {
        Color(nsColor: srgb(dark ? blue.dark : blue.light))
    }

    private static func srgb(_ rgb: Int) -> NSColor {
        NSColor(
            srgbRed: CGFloat(rgb >> 16) / 255, green: CGFloat((rgb >> 8) & 255) / 255,
            blue: CGFloat(rgb & 255) / 255, alpha: 1)
    }

    private static func adaptive(_ light: Int, _ dark: Int) -> Color {
        Color(
            nsColor: NSColor(name: nil) { appearance in
                srgb(appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? dark : light)
            })
    }
}
