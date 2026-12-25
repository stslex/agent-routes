import AppKit
import SwiftUI

struct SetupOptions: Decodable {
    struct Host: Decodable, Identifiable {
        let id, name, state: String

        var status: String {
            switch state {
            case "installed": return "MCP installed"
            case "available": return "MCP not installed"
            case "missing": return "Not detected"
            case "conflict": return "Check config"
            case "managed": return "Managed"
            case "disabled": return "Disabled"
            default: return "Unknown"
            }
        }
    }

    struct Scenario: Decodable, Identifiable {
        let id, title, detail: String

        var symbol: String {
            switch id {
            case "routes": return "arrow.triangle.branch"
            case "workflow": return "checklist"
            case "mcp": return "cable.connector"
            default: return "slider.horizontal.3"
            }
        }
    }

    let hosts: [Host]
    let projects: [String]
    let scenarios: [Scenario]
    let summaryAvailable: Bool
}

struct SetupSelection {
    var host = ""
    var project = ""
    var includeSummary = true

    func arguments(for scenario: String, language: String) -> [String: Any] {
        ["scenario": scenario, "host": host, "project": includeSummary ? project : "",
         "language": language, "includeSummary": includeSummary]
    }
}

@MainActor
struct SetupAssistant: View {
    @ObservedObject var store: Store
    @Environment(\.dismiss) private var dismiss
    @State private var options: SetupOptions?
    @State private var selection = SetupSelection()
    @State private var scenario: SetupOptions.Scenario?
    @State private var prompt = ""
    @State private var busy = false
    @State private var issue: String?
    @State private var copied = false

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Label(ui("Setup assistant"), systemImage: "wand.and.stars")
                    .font(.title2.bold()).accessibilityAddTraits(.isHeader)
                Spacer()
                if scenario == nil {
                    InterfaceLanguagePicker().fixedSize().disabled(busy)
                }
            }
            if let scenario {
                preview(scenario)
            } else {
                choices.task(id: store.session) { await loadOptions() }
            }
            Divider()
            HStack {
                if scenario != nil {
                    Button(ui("Back")) {
                        scenario = nil
                        prompt = ""
                        copied = false
                        issue = nil
                    }
                }
                if busy { ProgressView().controlSize(.small) }
                Spacer()
                if copied { Label(ui("Copied"), systemImage: "checkmark").foregroundStyle(.secondary) }
                Button(ui(scenario == nil ? "Not now" : "Close")) { dismiss() }
                    .keyboardShortcut(.cancelAction)
                if scenario != nil {
                    Button(ui("Copy prompt"), systemImage: "doc.on.doc", action: copy)
                        .buttonStyle(.borderedProminent)
                        .disabled(prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
        }
        .padding(24)
        .frame(width: 660, height: 520)
    }

    private var choices: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text(ui("Build a prompt for your AI assistant. You decide what to copy and send."))
                    .foregroundStyle(.secondary)
                if let options {
                    Picker(ui("Leading host"), selection: $selection.host) {
                        Text(ui("Help me choose")).tag("")
                        ForEach(options.hosts) { host in
                            Text(verbatim: host.name + " · " + ui(host.status)).tag(host.id)
                        }
                    }
                    if !options.projects.isEmpty {
                        Picker(ui("Project"), selection: $selection.project) {
                            Text(ui("No specific project")).tag("")
                            ForEach(options.projects, id: \.self) { Text(verbatim: $0).tag($0) }
                        }.disabled(!selection.includeSummary)
                    }
                    Toggle(isOn: $selection.includeSummary) {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(ui("Include local summary"))
                            Text(ui(options.summaryAvailable
                                    ? "Host status, counts and access settings. No paths, credentials or project files."
                                    : "Saved settings could not be read. You can still create a prompt without a summary."))
                                .font(.callout).foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }.toggleStyle(.checkbox).disabled(!options.summaryAvailable)
                    LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 10) {
                        ForEach(options.scenarios) { item in
                            Button { generate(item) } label: {
                                VStack(alignment: .leading, spacing: 6) {
                                    Label(ui(item.title), systemImage: item.symbol).font(.headline)
                                    Text(ui(item.detail)).foregroundStyle(.secondary)
                                        .multilineTextAlignment(.leading)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                                .frame(maxWidth: .infinity, minHeight: 66, alignment: .leading)
                                .padding(8)
                                .contentShape(Rectangle())
                            }.buttonStyle(.bordered)
                        }
                    }
                }
                if let issue {
                    Text(verbatim: issue).foregroundStyle(.red).textSelection(.enabled)
                    Button(ui("Try again")) { Task { await loadOptions() } }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(4)
            .disabled(busy)
        }
    }

    private func preview(_ scenario: SetupOptions.Scenario) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            let host = options?.hosts.first { $0.id == selection.host }?.name
            Text(ui(scenario.title) + (host.map { " · " + $0 } ?? "")).font(.headline)
            Text(ui("Edit the prompt, then copy it into your AI chat.")).foregroundStyle(.secondary)
            TextEditor(text: $prompt)
                .font(.body.monospaced())
                .autocorrectionDisabled()
                .accessibilityLabel(ui(scenario.title))
                .padding(8)
                .background(.background, in: RoundedRectangle(cornerRadius: 8))
                .overlay { RoundedRectangle(cornerRadius: 8).stroke(.quaternary) }
                .onChange(of: prompt) { _, _ in
                    copied = false
                    issue = nil
                }
            if let issue { Text(verbatim: issue).foregroundStyle(.red) }
        }
    }

    private func loadOptions() async {
        options = nil
        issue = nil
        let session = store.session
        busy = true
        defer { busy = false }
        do {
            let result: SetupOptions = try await store.engine.call("setupOptions", session: session)
            guard !Task.isCancelled, store.session == session else { return }
            if !result.hosts.contains(where: { $0.id == selection.host }) { selection.host = "" }
            if !result.projects.contains(selection.project) { selection.project = "" }
            if !result.summaryAvailable { selection.includeSummary = false }
            options = result
        } catch {
            if !Task.isCancelled, store.session == session { issue = ui("Could not read the saved settings.") }
        }
    }

    private func generate(_ item: SetupOptions.Scenario) {
        guard !busy else { return }
        let session = store.session
        busy = true
        issue = nil
        let args = selection.arguments(for: item.id, language: InterfaceSettings.shared.language)
        Task {
            defer { busy = false }
            do {
                let text: String = try await store.engine.call("setupPrompt", args, session: session)
                guard store.session == session else { return }
                prompt = text
                scenario = item
            } catch {
                if store.session == session { issue = ui("Check the saved settings and reopen the setup assistant.") }
            }
        }
    }

    private func copy() {
        let clipboard = NSPasteboard.general
        clipboard.clearContents()
        copied = clipboard.setString(prompt, forType: .string)
        issue = copied ? nil : ui("Could not copy the prompt.")
    }
}
