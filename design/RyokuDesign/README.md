# RyokuDesign

A SwiftUI component library for macOS 26+ with no third-party dependencies. The library has no knowledge of Sprint, its services, or its data. Run the separate gallery to try the same controls in a video export queue. All gallery events happen in memory.

~~~sh
swift run --package-path RyokuDesign DesignGallery
~~~

## Use in another project

In Xcode, add the local `RyokuDesign` package and select its library product. With Swift Package Manager, add `.package(path: "../RyokuDesign")` to the package dependencies, adjusting the path as needed. Add `"RyokuDesign"` to the app target's dependencies. For a standalone copy, include this directory and the repository's MIT license.

~~~swift
import RyokuDesign
import SwiftUI

struct LibraryTabs: View {
    @State private var page = 0

    var body: some View {
        GlassTabs([
            RyokuTab(id: 0, title: "Albums", symbol: "square.stack", count: 12),
            RyokuTab(id: 1, title: "Favorites", symbol: "heart", count: 3),
        ], selection: $page)
        .accessibilityLabel("Library")
        .padding(RyokuMetrics.inset)
        .ryokuTheme()
    }
}
~~~

## Components

Apply `.ryokuTheme()` to the content of each window, above split views and materials. The palette follows the window's light or dark appearance and Increase Contrast. Text keeps its colors as the window gains and loses focus. Use `RyokuInk.secondary` on detail labels and `@Environment(\.ryokuPalette)` for custom controls. `RyokuDivider()` draws a one-pixel separator.

| Use | Components and intent |
| --- | --- |
| Navigation | `GlassTabs` moves a single glass highlight between stable integer IDs. The highlight stretches during travel while hit targets stay fixed. Give it two or three short titles. Symbols disappear together when space is limited. |
| Single selection | `GlassSegments("Size", choices: [(0, "Small"), (1, "Large")], selection: $size)` uses the same sliding highlight with short text labels. Use stable IDs and a binding. Left and right arrow keys move the selection. |
| Actions | Use `.buttonStyle(RyokuActionStyle())` for a glass button with a label and an optional SF Symbol. Use `.prominent` for the main action, `.icon` for a toolbar symbol and `.row` for a clickable row. A destructive button role changes the tint. |
| Commands | `GlassBar` groups related controls on one material. Use `ControlPressStyle` with 32 pt labels. Give icon buttons an accessibility label. |
| Forms | `RyokuFormRows` separates and aligns fields. Clip the outer group once with `.clipShape(RyokuMetrics.formShape)` so adjacent highlights meet at the divider. Apply `.ryokuFullRow()` to a direct child that owns its insets. Use this on a `Toggle` for a 40 pt row with a clickable label and a native switch. Use `RyokuSwitchStyle(height:inset:)` outside a form. |
| Lists | Put `DisclosureRowLabel` inside `RyokuRowButton(inset:)`. Include padding in the label so blank space responds to clicks. Place links, switches and other actions outside that button. Use `.ryokuRowSurface(fill)` on the stack enclosing a standalone row and its details. Use `RyokuMetrics.rowShape` for the focus ring. The caller owns expansion and its accessibility value. Wrap the details in `DisclosureContent(expanded:)` to animate height changes while keeping the summary still. Set `expandable: false` for static rows and `running: true` for visible, active work. Provide the reason for action in text. |
| State | `StatusGlyph` uses SF Symbols. Pair `RyokuInk` colors with distinct symbols and labels. Keep decorative symbols hidden from VoiceOver. |
| Progress | `ProgressRing` takes a fraction and arbitrary center content. Pass `segments:` for equal steps. For custom artwork, `RingSegments` provides a filled shape with a matching `.track`. Set the first segment’s center angle, gap, width and corner radius. Provide a numeric equivalent. Use `CountText` for changing integers and `ActivityRing` while the duration is unknown. |
| Sizing | `RyokuMetrics` provides a 16 pt inset, 8 pt gap and 52/40 pt rows with 30/24 pt glyphs. `RyokuType` uses system type, rounded headings and monospaced IDs. |

Use the system popover or window as the base. Use `RyokuGlass(in:tint:)` for button and selection backgrounds. It keeps the AppKit blur active across app switches and draws the tint separately. Apply it only to the background to preserve the control's focus behavior. Keep the list on a stable surface. Reduce Transparency uses an opaque control background. Increase Contrast adds outlines.

## Motion

Read `@Environment(\.ryokuMotion) private var motion` in the view that owns the interaction. Set `.ryokuMotion(false)` on its parent to opt out. System Reduce Motion takes precedence. Animate the specific value that changed, preserving IDs through refreshes.

| Token | Use |
| --- | --- |
| `quick` · 120 ms | Pointer feedback and label color |
| `settle` · 210 ms | Scrolling, digits and layout. Use `reveal` for independent overlays. |
| `emphasis` · 290 ms | Spring for symbols and progress |
| `disclosure` · 300 ms | Reveal or collapse content and rotate its chevron together. |

Use a stack with zero spacing for the header and `DisclosureContent`. Put spacing inside the expanding content. Apply `.ryokuRevealOnExpansion(isOpen)` to the stack and `.ryokuDisclosureScroll()` to the enclosing vertical scroll view. Pass `reader:` if you already have a `ScrollViewReader` and `active:` for pages that stay mounted offscreen. The view scrolls only far enough to reveal the expanded group. If it is taller than the viewport, the header stays at the top. Manual scrolling cancels a pending reveal.

`GlassTabs` and `GlassSegments` move the selection in 320 ms. The leading edge stretches during travel and both edges settle by 470 ms. The buttons retain their original hit areas throughout. A second click redirects the highlight from its current position. Reordering or hiding choices resets the track to the current ID. With motion disabled the new selection appears immediately.

For pages that should keep their state, place one view per stable tab ID in a `ZStack`. Apply `.ryokuTabPage(active: page.id == selection)` to each page. Only the active page receives input or appears in the accessibility tree. The stack reserves space for the tallest page.

Check light and dark appearances, keyboard navigation, narrow layouts and long labels. Check reduced motion and increased contrast on the host. A busy indicator should stop once work finishes.
