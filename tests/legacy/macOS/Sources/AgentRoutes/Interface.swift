import AppKit
import SwiftUI

// The app ships both resources in its signed bundle. SwiftPM runs tests
// directly from the checkout, without an application bundle.
func interfaceResource(_ name: String, _ ext: String) -> URL? {
    if Bundle.main.bundleURL.pathExtension == "app" {
        return Bundle.main.url(forResource: name, withExtension: ext)
    }
    return URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        .appendingPathComponent("../../../agent_routes/ui/\(name).\(ext)")
}

// Only translate presentation strings. Model identifiers, paths, prompts and
// workflow documents go straight to the engine in their original form.
struct InterfaceCatalog: Decodable {
    struct Swatch: Decodable {
        let name, light, dark: String

        var color: Color {
            func rgb(_ hex: String) -> NSColor {
                let value = Int(hex.dropFirst(), radix: 16) ?? 0
                return NSColor(srgbRed: CGFloat(value >> 16) / 255,
                               green: CGFloat(value >> 8 & 255) / 255,
                               blue: CGFloat(value & 255) / 255, alpha: 1)
            }
            let day = rgb(light), night = rgb(dark)
            return Color(nsColor: NSColor(name: nil) { appearance in
                appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? night : day
            })
        }
    }

    let colors: [Swatch]
    let labels, ru: [String: String]

    static let shared: InterfaceCatalog = {
        let url = interfaceResource("interface", "json")
        if let url, let data = try? Data(contentsOf: url),
           let catalog = try? JSONDecoder().decode(Self.self, from: data) { return catalog }
        return InterfaceCatalog(colors: [], labels: [:], ru: [:])
    }()
}

@Observable
final class InterfaceSettings {
    static let shared = InterfaceSettings()
    let catalog = InterfaceCatalog.shared
    private let defaults: UserDefaults
    var language: String {
        didSet { defaults.set(language, forKey: "interfaceLanguage") }
    }
    private(set) var colors: [String: Int] {
        didSet { defaults.set(colors, forKey: "ownerColors") }
    }
    private let swatches = InterfaceCatalog.shared.colors.map(\.color)
    private(set) var assigned = [String: Int]()
    @ObservationIgnored private var targets: [String] = []
    @ObservationIgnored private var workflowTargets = Set<String>()

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        language = defaults.string(forKey: "interfaceLanguage") == "ru" ? "ru" : "en"
        colors = defaults.dictionary(forKey: "ownerColors") as? [String: Int] ?? [:]
    }

    func text(_ key: String) -> String {
        language == "ru" ? catalog.ru[key] ?? key : key
    }

    func colorIndex(_ key: String) -> Int {
        if let i = colors[key], swatches.indices.contains(i) { return i }
        if let role = ["self", "native", "route"].firstIndex(of: key) { return role }
        return assigned[key] ?? preferred(key)
    }

    private func preferred(_ key: String) -> Int {
        // Integration IDs are ASCII. Use the same stable 32-bit hash as Qt.
        let hash = key.utf8.reduce(UInt32(0)) { $0 &* 67 &+ UInt32($1) }
        return 3 + Int(hash) % max(1, swatches.count - 3)
    }

    // Resolve collisions in stable ID order, keeping the three role colors
    // separate. Only explicit choices are written to preferences.
    func assignColors(to ids: [String]) {
        targets = ids.sorted()
        let count = swatches.count - 3
        guard count > 0 else { return }
        var result = [String: Int]()
        let unbound = workflowTargets.subtracting(targets).sorted()
        var used = Set(["self", "native", "route"].compactMap { colors[$0] })
        // Allocate configured integrations first so opening a template keeps their colors.
        for group in [targets, unbound] {
            let keys = group.map { "target:" + $0 }
            used.formUnion(keys.compactMap { colors[$0] })
            for key in keys where !(colors[key].map(swatches.indices.contains) ?? false) {
                let start = preferred(key)
                for i in 0..<count {
                    let index = 3 + (start - 3 + i) % count
                    if used.insert(index).inserted {
                        result[key] = index
                        break
                    }
                }
            }
        }
        if assigned != result { assigned = result }
    }

    func assignWorkflowColors(to ids: [String]) {
        workflowTargets = Set(ids)
        assignColors(to: targets)
    }

    func tint(_ key: String) -> Color {
        let i = colorIndex(key)
        return swatches.indices.contains(i) ? swatches[i] : .accentColor
    }

    func setColor(_ key: String, _ index: Int?) {
        guard index.map(swatches.indices.contains) ?? true else { return }
        colors[key] = index
        assignColors(to: targets)
    }
}

func ui(_ text: String) -> String { InterfaceSettings.shared.text(text) }

func uiMessage(_ text: String) -> String {
    text.components(separatedBy: "\n").map { line in
        line.components(separatedBy: " · ").map(ui).joined(separator: " · ")
    }.joined(separator: "\n")
}

func uiLabel(_ key: String) -> String {
    ui(InterfaceCatalog.shared.labels[key] ?? key)
}

struct OwnerColorPicker: View {
    let owner: String
    let name: String
    private let settings = InterfaceSettings.shared
    @State private var open = false

    var body: some View {
        let catalog = settings.catalog
        let current = settings.colorIndex(owner)
        Button { open.toggle() } label: {
            Circle().fill(settings.tint(owner)).frame(width: 14, height: 14)
                .padding(4).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help(ui("Change color") + " · " + name)
        .accessibilityLabel(ui("Change color") + " · " + name)
        .accessibilityValue(catalog.colors.indices.contains(current) ? ui(catalog.colors[current].name) : "")
        .popover(isPresented: $open) {
            VStack(alignment: .leading, spacing: 12) {
                Text(name).font(.headline)
                LazyVGrid(columns: Array(repeating: GridItem(.fixed(30)), count: 5)) {
                    ForEach(catalog.colors.indices, id: \.self) { i in
                        let swatch = catalog.colors[i]
                        Button { settings.setColor(owner, i); open = false } label: {
                            Circle().fill(swatch.color).frame(width: 24, height: 24)
                                .overlay {
                                    if i == current { Image(systemName: "checkmark").bold().foregroundStyle(Color(nsColor: .windowBackgroundColor)) }
                                }
                        }
                        .buttonStyle(.plain).help(ui(swatch.name))
                        .accessibilityLabel(ui(swatch.name))
                        .accessibilityAddTraits(i == current ? .isSelected : [])
                    }
                }
                Button(ui("Use default color")) { settings.setColor(owner, nil); open = false }
            }.padding(16).frame(width: 222)
        }
    }
}

struct InterfaceLanguagePicker: View {
    @Bindable private var settings = InterfaceSettings.shared
    var body: some View {
        Picker(ui("Language"), selection: $settings.language) {
            Text(verbatim: "English").tag("en")
            Text(verbatim: "Русский").tag("ru")
        }
    }
}

struct InterfacePreferences: View {
    let targets: [String: Integration]
    var body: some View {
        Section(ui("Appearance")) {
            InterfaceLanguagePicker()
            DisclosureGroup(ui("Workflow colors")) {
                ForEach(["self", "native", "route"], id: \.self) { key in
                    LabeledContent(uiLabel(key)) { OwnerColorPicker(owner: key, name: uiLabel(key)) }
                }
                ForEach(targets.keys.sorted(), id: \.self) { key in
                    let name = (targets[key]?.name ?? key) + " · " + key
                    LabeledContent(name) { OwnerColorPicker(owner: "target:" + key, name: name) }
                }
            }
        }
    }
}
