import AppKit
import SwiftUI

struct PresetPreview: Decodable {
    let roles: [String]
    let summary: String
    let ready: Bool
}

private struct PresetInput {
    let text: String
    let bindings: [String]
    var args: [String: Any] { ["text": text, "bindings": bindings] }
}

// Plain JSON must keep literal quotes and double hyphens even when the
// system's smart substitutions are on for prose editing.
private struct PresetEditor: NSViewRepresentable {
    @Binding var text: String

    final class Coordinator: NSObject, NSTextViewDelegate {
        var binding: Binding<String>
        init(_ binding: Binding<String>) { self.binding = binding }

        func textDidChange(_ notification: Notification) {
            guard let editor = notification.object as? NSTextView else { return }
            binding.wrappedValue = editor.string
        }
    }

    func makeCoordinator() -> Coordinator { Coordinator($text) }

    func makeNSView(context: Context) -> NSScrollView {
        let scroll = NSTextView.scrollableTextView()
        guard let editor = scroll.documentView as? NSTextView else { return scroll }
        editor.isRichText = false
        editor.importsGraphics = false
        editor.isAutomaticQuoteSubstitutionEnabled = false
        editor.isAutomaticDashSubstitutionEnabled = false
        editor.isAutomaticTextReplacementEnabled = false
        editor.isAutomaticSpellingCorrectionEnabled = false
        editor.font = .monospacedSystemFont(ofSize: NSFont.systemFontSize, weight: .regular)
        editor.setAccessibilityLabel("Preset JSON")
        editor.delegate = context.coordinator
        return scroll
    }

    func updateNSView(_ scroll: NSScrollView, context: Context) {
        context.coordinator.binding = $text
        guard let editor = scroll.documentView as? NSTextView else { return }
        editor.isEditable = context.environment.isEnabled
        if !editor.string.utf8.elementsEqual(text.utf8) { editor.string = text }
    }
}

@MainActor
struct PresetImport: View {
    @ObservedObject var store: Store
    @Environment(\.dismiss) private var dismiss
    @State private var text = ""
    @State private var roles: [String] = []
    @State private var bindings: [String] = []
    @State private var result: (preview: PresetPreview, input: PresetInput, session: UUID)?
    @State private var previewID: UUID?
    @State private var issue: String?
    @State private var importing = false

    var body: some View {
        VStack(spacing: 0) {
            Text(ui("Import Route Preset")).font(.title2.bold()).padding(.top, 22)
            Form {
                Section(ui("Preset JSON")) {
                    Text(ui("Paste JSON below. You can edit the id and public_instructions fields before previewing."))
                        .foregroundStyle(.secondary)
                    PresetEditor(text: input).frame(height: 130)
                    Button(ui("Preview Preset")) { checkPreview() }
                        .disabled(text.isEmpty || previewID != nil)
                }
                if !roles.isEmpty {
                    Section(ui("Bind roles to local integrations")) {
                        ForEach(Array(roles.enumerated()), id: \.offset) { index, role in
                            Picker("Role \(index + 1): \(role)", selection: localBinding(at: index)) {
                                Text(ui("Unbound")).tag("")
                                ForEach(store.catalog.targets.keys.sorted(), id: \.self) { id in
                                    Text(verbatim: "\(store.catalog.targets[id]?.name ?? id) (\(id))").tag(id)
                                }
                            }
                        }
                    }
                }
                if let preview = result?.preview {
                    Section(ui("Preview")) {
                        Text(preview.ready ? "Ready to create" : "Not ready to create").font(.headline)
                        Text(verbatim: preview.summary).textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                } else if previewID != nil {
                    ProgressView(ui("Checking preset…")).controlSize(.small)
                }
                if let issue {
                    Text(verbatim: issue).foregroundStyle(.red).textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }.formStyle(.grouped).disabled(importing)
            Text(ui("New routes start disabled. To enable one, open it with Edit in Routes, turn on Enabled, and save."))
                .font(.callout).foregroundStyle(.secondary).padding(.horizontal, 20)
            HStack {
                Spacer()
                Button(ui("Close")) { dismiss() }.keyboardShortcut(.cancelAction)
                Button(importing ? "Creating…" : "Create Disabled Route") { create() }
                    .buttonStyle(.borderedProminent).disabled(readyInput == nil)
            }.disabled(importing).padding(20)
        }
        .frame(width: 560, height: 565).interactiveDismissDisabled(importing)
        .onDisappear { previewID = nil }
        .onChange(of: store.session) { _, _ in
            guard !importing, result != nil || previewID != nil else { return }
            previewID = nil
            result = nil
            issue = "Settings were reloaded. Preview this preset again."
        }
    }

    private var readyInput: PresetInput? {
        guard !importing, let result, result.preview.ready, result.session == store.session,
              !bindings.isEmpty, result.input.bindings == bindings,
              result.input.text.utf8.elementsEqual(text.utf8),
              bindings.allSatisfy({ !$0.isEmpty && store.catalog.targets[$0] != nil }) else { return nil }
        return result.input
    }

    private var input: Binding<String> {
        Binding(get: { text }, set: { updated in
            guard !importing, !text.utf8.elementsEqual(updated.utf8) else { return }
            text = updated
            roles = []
            bindings = []
            result = nil
            previewID = nil
            issue = nil
        })
    }

    private func localBinding(at index: Int) -> Binding<String> {
        Binding(get: { bindings.indices.contains(index) ? bindings[index] : "" }, set: { id in
            guard !importing, bindings.indices.contains(index), bindings[index] != id else { return }
            bindings[index] = id
            checkPreview()
        })
    }

    private func checkPreview() {
        guard !importing, !text.isEmpty, let session = store.session else { return }
        let id = UUID(), request = PresetInput(text: text, bindings: bindings)
        result = nil
        issue = nil
        previewID = id
        Task {
            guard previewID == id else { return }
            defer { if previewID == id { previewID = nil } }
            do {
                let preview: PresetPreview = try await store.engine.call("previewPreset", request.args, session: session)
                guard previewID == id, store.session == session else { return }
                if preview.roles != roles {
                    roles = preview.roles
                    bindings = Array(repeating: "", count: roles.count)
                }
                result = (preview, request, session)
            } catch {
                guard previewID == id else { return }
                issue = error.localizedDescription
            }
        }
    }

    private func create() {
        guard let request = readyInput, let session = result?.session else { return }
        importing = true
        issue = nil
        Task {
            defer { importing = false }
            do {
                try await store.writeCatalog("importPreset", request.args, session: session)
                store.notice = "Route created disabled. Use Edit in Routes to enable it when ready."
                dismiss()
            } catch {
                result = nil
                issue = error is EngineDisconnected ? store.issue : error.localizedDescription
            }
        }
    }
}

@MainActor
struct PresetExport: View {
    @ObservedObject var store: Store
    @Environment(\.dismiss) private var dismiss
    @State private var key = ""
    @State private var json: String?
    @State private var exportID: UUID?
    @State private var issue: String?
    @State private var copied = false

    var body: some View {
        VStack(spacing: 0) {
            Text(ui("Export Route Preset")).font(.title2.bold()).padding(.top, 22)
            Form {
                Section(ui("Saved route")) {
                    Picker(ui("Route"), selection: selectedRoute) {
                        Text(ui("Choose a route")).tag("")
                        ForEach(store.catalog.routes.keys.sorted(), id: \.self) { id in
                            Text(verbatim: "\(store.catalog.routes[id]?.name ?? id) ($\(id))").tag(id)
                        }
                    }
                    Text(ui("The route ID and public instructions may contain private information. Review the complete JSON before copying or sharing it."))
                        .foregroundStyle(.secondary)
                    Button(ui("Show JSON")) { fetch() }.disabled(key.isEmpty || exportID != nil)
                }
                if let json {
                    Section(ui("JSON to share")) {
                        Text(verbatim: json).font(.body.monospaced()).textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                        Button(copied ? "Copy JSON Again" : "Copy JSON") { copy() }
                        if copied { Text(ui("Copied to clipboard")).foregroundStyle(.secondary) }
                    }
                } else if exportID != nil {
                    ProgressView(ui("Loading preset…")).controlSize(.small)
                }
                if let issue {
                    Text(verbatim: issue).foregroundStyle(.red).textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }.formStyle(.grouped)
            HStack {
                Spacer()
                Button(ui("Close")) { dismiss() }.keyboardShortcut(.cancelAction)
            }.padding(20)
        }
        .frame(width: 560, height: 565)
        .onDisappear { exportID = nil }
    }

    private var selectedRoute: Binding<String> {
        Binding(get: { key }, set: { selected in
            guard key != selected else { return }
            key = selected
            json = nil
            exportID = nil
            issue = nil
            copied = false
        })
    }

    private func fetch() {
        guard !key.isEmpty else { return }
        let id = UUID(), selected = key
        exportID = id
        json = nil
        issue = nil
        copied = false
        Task {
            guard exportID == id else { return }
            defer { if exportID == id { exportID = nil } }
            do {
                let result: String = try await store.engine.call("exportPreset", ["key": selected])
                guard exportID == id else { return }
                json = result
            } catch {
                guard exportID == id else { return }
                issue = error.localizedDescription
            }
        }
    }

    private func copy() {
        guard let json else { return }
        let clipboard = NSPasteboard.general
        clipboard.clearContents()
        copied = clipboard.setString(json, forType: .string)
        issue = copied ? nil : "Could not copy the preset JSON."
    }
}
