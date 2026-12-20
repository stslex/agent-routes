import SwiftUI

struct ConnectionReport: Decodable {
    struct Check: Identifiable, Decodable {
        let id, status, detail, repair: String
    }
    let checks: [Check]
}

struct ConnectionView: View {
    @ObservedObject var store: Store
    let key: String
    @Environment(\.dismiss) private var dismiss
    @State private var host = "codex"
    @State private var project = ""
    @State private var report: ConnectionReport?
    @State private var message = ""
    @State private var confirm = false
    @State private var busy = false

    var body: some View {
        VStack {
            Text("Antigravity · " + key).font(.title2.bold())
            Form {
                if report != nil, let target = store.catalog.targets[key], target.kind == "agy" {
                    let login = target.antigravityLogin
                    Section(ui("Saved connection")) {
                        LabeledContent(ui("Protocol"), value: "ACP (agy acp)")
                        LabeledContent(ui("Saved login"), value: login.rawValue)
                        LabeledContent(ui("Quota source"), value: login.quotaSource)
                    }
                }
                Section(ui("Local checks · desktop app environment")) {
                    Picker(ui("Coordinating host"), selection: $host) {
                        ForEach(["codex", "agy", "opencode", "zcode"], id: \.self) {
                            Text(Integration.label($0)).tag($0)
                        }
                    }
                    Picker(ui("Project grants"), selection: $project) {
                        Text(ui("Skip project checks")).tag("")
                        ForEach(store.catalog.projects.keys.sorted(), id: \.self) { Text(verbatim: $0).tag($0) }
                    }
                    Text(ui("The MCP process can use a different environment. Run routes_diagnose in the host to compare."))
                        .foregroundStyle(.secondary)
                    ForEach(report?.checks ?? []) { check in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(check.status.capitalized + " · " + check.detail)
                            if !check.repair.isEmpty { Text(check.repair).foregroundStyle(.secondary) }
                        }.fixedSize(horizontal: false, vertical: true)
                    }
                }
                if report != nil, let target = store.catalog.targets[key], target.kind == "agy" {
                    Section(ui("Optional account check")) {
                        LabeledContent(ui("Model"), value: target.model)
                        LabeledContent(ui("Implementation effort"), value: target.effectiveEffort(for: .implement))
                        Text(ui("Routes can override this effort. Verification may use quota or incur charges."))
                            .foregroundStyle(.secondary)
                        Button(ui("Verify model with Google…")) { confirm = true }
                            .confirmationDialog(ui("Contact Google using the saved login?"), isPresented: $confirm) {
                                Button(ui("Verify model and effort")) { Task { await checkAccount() } }
                                Button(ui("Cancel"), role: .cancel) {}
                            } message: {
                                Text(ui("This may use quota or incur charges. The client opens an empty workspace and sends no project files or task prompt."))
                            }
                    }
                }
                if !message.isEmpty { Text(message).textSelection(.enabled) }
            }.formStyle(.grouped).disabled(busy)
            HStack {
                if busy { ProgressView().controlSize(.small) }
                Spacer()
                Button(ui("Done")) { dismiss() }.keyboardShortcut(.cancelAction)
            }
        }.padding().frame(width: 520, height: 515)
        .task(id: [host, project, store.session?.uuidString ?? ""]) {
            busy = true
            report = nil
            message = ""
            var args = ["host": host, "integration": key]
            if !project.isEmpty { args["project"] = project }
            let value: ConnectionReport? = try? await store.probe("test_connection", args, session: store.session)
            guard !Task.isCancelled else { return }
            report = value
            message = value == nil ? "Reload the integration and repeat the local checks." : ""
            busy = false
        }
    }

    private func checkAccount() async {
        busy = true
        defer { busy = false }
        do {
            let result: ModelDiscovery = try await store.probe(
                "confirm_connection", ["integration": key, "confirmed": true], session: store.session
            )
            message = result.choices.first?.source == .confirmed
                ? "ACP confirmed the model and implementation effort. Remaining quota is unverified."
                : result.reason
        } catch { message = "Could not confirm the connection. Reload settings and check the selected login." }
    }
}
