import RyokuDesign
import SwiftUI

@main
struct DesignGallery: App {
    var body: some Scene {
        Window("Галерея Ryoku", id: "gallery") {
            Gallery().frame(width: 472, height: 506)
        }.windowResizability(.contentSize)
    }
}

private struct Gallery: View {
    @Environment(\.colorScheme) private var scheme
    @Environment(\.accessibilityReduceMotion) private var systemReduction
    @State private var appearance: ColorScheme?
    @State private var reduceMotion = false

    var body: some View {
        VStack(spacing: RyokuMetrics.inset) {
            RenderQueue()
            RyokuDivider()
            HStack(spacing: 12) {
                Toggle(
                    "Тёмная тема",
                    isOn: Binding(
                        get: { (appearance ?? scheme) == .dark },
                        set: { appearance = $0 ? .dark : .light }
                    ))
                Toggle("Уменьшить движение", isOn: systemReduction ? .constant(true) : $reduceMotion)
                    .disabled(systemReduction)
            }
            .toggleStyle(RyokuSwitchStyle(height: RyokuMetrics.control, inset: 8))
            .controlSize(.small)
        }
        .padding(RyokuMetrics.inset)
        .ryokuTheme()
        .ryokuMotion(!reduceMotion)
        .preferredColorScheme(appearance)
    }
}

/// Simulates an export queue entirely in memory.
private struct RenderQueue: View {
    @State private var tab = 0
    @State private var expanded: Int?
    @State private var playing = false
    @State private var progress = 240
    private let clips = [
        ("Свет над Невой", "00:42", "4K"), ("Развод мостов", "01:06", "4K"),
        ("Белые ночи", "00:58", "4K"), ("Первый трамвай", "00:26", "1080p"),
        ("Утро на набережной", "00:34", "1080p"),
    ]
    private var done: Int { progress / 100 }
    private var finished: Bool { done == clips.count }
    private var visible: [Int] {
        clips.indices.filter { tab == 0 || (tab == 1 ? $0 >= done : $0 < done) }
    }

    var body: some View {
        HStack(spacing: 12) {
            ProgressRing(
                value: Double(progress) / Double(clips.count * 100),
                tint: finished ? RyokuInk.positive : RyokuInk.accent,
                segments: clips.count
            ) {
                HStack(spacing: 0) {
                    CountText(progress / clips.count)
                    Text("%")
                }.font(RyokuType.badge)
            }.frame(width: 48, height: 48)
            VStack(alignment: .leading, spacing: 3) {
                Text("Экспорт видео").font(RyokuType.title)
                Text("Демо · Готово \(done) из \(clips.count)").font(RyokuType.detail)
                    .foregroundStyle(RyokuInk.secondary)
            }
            Spacer()
            GlassBar {
                Button {
                    if finished {
                        progress = 0
                        tab = 0
                    }
                    playing.toggle()
                } label: {
                    Image(systemName: playing ? "pause.fill" : "play.fill").frame(width: 34, height: 32)
                }.buttonStyle(ControlPressStyle(active: playing)).accessibilityLabel(
                    playing ? "Пауза" : "Запустить")
                Button {
                    playing = false
                    progress = 240
                    tab = 0
                    expanded = nil
                } label: {
                    Image(systemName: "arrow.counterclockwise").frame(width: 34, height: 32)
                }.buttonStyle(ControlPressStyle()).accessibilityLabel("Сбросить демо")
            }
        }
        .task(id: playing) {
            while playing && !Task.isCancelled {
                do { try await Task.sleep(for: .milliseconds(350)) } catch { return }
                progress = min(progress + 5, clips.count * 100)
                if finished { playing = false }
            }
        }
        GlassTabs(
            [
                RyokuTab(id: 0, title: "Все", symbol: "film", count: clips.count),
                RyokuTab(id: 1, title: "Осталось", symbol: "clock", count: clips.count - done),
                RyokuTab(id: 2, title: "Готово", symbol: "checkmark", count: done),
            ], selection: $tab)
        ScrollView {
            VStack(spacing: 2) {
                ForEach(visible, id: \.self) { index in row(index) }
            }
        }
        .ryokuDisclosureScroll()
        .overlay {
            if visible.isEmpty {
                ContentUnavailableView(
                    tab == 1 ? "Очередь пуста" : "Готовых видео пока нет", systemImage: "film.stack")
            }
        }
    }

    private func row(_ index: Int) -> some View {
        let open = expanded == index
        let (title, duration, resolution) = clips[index]
        let complete = index < done
        let current = index == done
        let glyph = complete ? "checkmark" : current ? (playing ? "waveform" : "pause.fill") : "clock"
        let state = complete ? "Готово" : current ? (playing ? "Экспорт" : "Пауза") : "В очереди"
        let tint: Color = complete ? RyokuInk.positive : current ? RyokuInk.accent : .secondary
        let metrics = RyokuMetrics()
        let inset: CGFloat = 10
        return VStack(alignment: .leading, spacing: 0) {
            RyokuRowButton(height: metrics.rowHeight, inset: inset) {
                expanded = open ? nil : index
            } label: {
                HStack(spacing: metrics.rowGap) {
                    StatusGlyph(glyph, tint: tint, size: metrics.glyphSize).accessibilityHidden(true)
                    Text(title).font(RyokuType.rowTitle)
                    Spacer()
                    HStack(spacing: 0) {
                        Text(state)
                        if current {
                            CountText(progress % 100).padding(.leading, 6)
                            Text("%")
                        }
                    }.font(RyokuType.detail).foregroundStyle(RyokuInk.secondary)
                    DisclosureMark(expanded: open).foregroundStyle(RyokuInk.secondary)
                }
            }
            .accessibilityValue(open ? "Развёрнуто" : "Свёрнуто")
            DisclosureContent(expanded: open) {
                Text("\(duration)  ·  \(resolution)  ·  HEVC")
                    .font(RyokuType.detail).foregroundStyle(RyokuInk.secondary)
                    .padding(.leading, inset + metrics.glyphSize + metrics.rowGap)
                    .padding(.bottom, 12)
            }
        }
        .ryokuRowSurface(open ? tint.opacity(0.09) : .clear)
        .ryokuRevealOnExpansion(open)
    }
}
