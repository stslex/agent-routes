import AppKit
import SwiftUI

struct GrantPreview: Decodable {
    let summary, token: String
    let changed: Int
}

private struct ProjectScan: Decodable {
    let roots: [String]
    let skipped: Int
}

@MainActor
struct BulkGrants: View {
    @ObservedObject var store: Store
    @Environment(\.dismiss) private var dismiss
    @State private var discovered = Set<String>()
    @State private var roots = Set<String>()
    @State private var hosts = Set<String>()
    @State private var workers = Set<String>()
    @State private var group = ""
    @State private var saveAs = ""
    @State private var revoke = false
    @State private var restricted = false
    @State private var unverified = false
    @State private var review: GrantPreview?
    @State private var undoToken: String?
    @State private var busy = false
    @State private var message = ""

    private let hostIDs = ["codex", "agy", "opencode", "zcode"]
    private var projects: Set<String> { discovered.union(store.catalog.projects.keys) }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text(review == nil ? "Bulk project access" : "Review project access").font(.title2.bold())
                Spacer()
                if busy { ProgressView().controlSize(.small) }
                if review == nil {
                    Button(ui("Select Everything")) {
                        roots = projects
                        hosts = Set(hostIDs)
                        workers = Set(store.catalog.targets.keys)
                        group = ""
                    }.help(ui("All current projects, hosts and workers. Review exceptions before applying."))
                }
                Button(ui("Close")) { dismiss() }.keyboardShortcut(.cancelAction)
            }
            if let review {
                ScrollView {
                    Text(verbatim: review.summary).textSelection(.enabled).lineSpacing(4)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            } else {
                HStack(alignment: .top, spacing: 16) {
                    repositoryList
                    Divider()
                    destinations
                }
            }
            if !message.isEmpty { Text(message).foregroundStyle(.secondary).textSelection(.enabled) }
            HStack {
                if let review {
                    Button(ui("Back")) { self.review = nil }
                    Spacer()
                    Button(ui("Apply Batch")) { write(review.token, undo: false) }
                        .buttonStyle(.borderedProminent).disabled(review.token.isEmpty)
                } else {
                    Toggle(ui("Revoke selected access, including restricted projects"), isOn: $revoke)
                    Spacer()
                    if let undoToken { Button(ui("Undo Last Batch")) { write(undoToken, undo: true) } }
                    Button(ui("Review Changes")) { preview() }.buttonStyle(.borderedProminent)
                        .disabled(roots.isEmpty || (hosts.isEmpty && workers.isEmpty))
                }
            }
        }
        .padding(24).frame(width: 825, height: 552)
        .disabled(busy).interactiveDismissDisabled(busy)
        .onChange(of: store.session) { _, _ in
            review = nil
            undoToken = nil
            message = "The engine session changed. Reopen project access."
        }
    }

    private var repositoryList: some View {
        VStack(alignment: .leading) {
            Text("Git roots · \(roots.count) selected").font(.headline)
            HStack {
                Button(ui("Scan Folder…")) { scan() }
                Button(ui("All Current Projects")) { roots = projects }
                Button(ui("Clear")) { roots = [] }
            }
            List(projects.sorted(), id: \.self) { path in
                Toggle(isOn: selected(path, in: $roots, destination: false)) {
                    Text(verbatim: path).font(.callout.monospaced()).textSelection(.enabled)
                }
            }
        }
    }

    private var destinations: some View {
        Form {
            Section(ui("Coordinating hosts")) {
                Button(ui("All Hosts")) { hosts = Set(hostIDs); group = "" }
                ForEach(hostIDs, id: \.self) { key in
                    Toggle(key, isOn: selected(key, in: $hosts))
                }
            }
            Section(ui("Worker destinations")) {
                HStack {
                    Button(ui("All Current Destinations")) { workers = Set(store.catalog.targets.keys); group = "" }
                    Button(ui("Clear")) { workers = []; group = "" }
                }
                Menu(ui("Select a route including reviewers")) {
                    ForEach(store.catalog.routes.keys.sorted(), id: \.self) { key in
                        Button("$" + key) { workers = Set(store.catalog.routes[key]?.members ?? []); group = "" }
                    }
                }
                ForEach(["work", "personal"], id: \.self) { name in
                    if let policy = store.catalog.grant_groups?[name] {
                        Button("Use " + name.capitalized) {
                            group = name
                            hosts = Set(policy.hosts)
                            workers = Set(policy.workers.keys)
                        }
                    }
                }
                ForEach(store.catalog.targets.keys.sorted(), id: \.self) { key in
                    Toggle(key + " · " + (store.catalog.targets[key]?.model ?? ""), isOn: selected(key, in: $workers))
                }
            }
            if !revoke {
                Section(ui("Grant options")) {
                    Toggle(ui("Also grant on existing restricted projects"), isOn: $restricted)
                    Toggle(ui("Allow destination pins with unverified account IDs"), isOn: $unverified)
                    Picker(ui("Save selection"), selection: $saveAs) {
                        Text(ui("Don't save")).tag("")
                        Text(ui("Work")).tag("work")
                        Text(ui("Personal")).tag("personal")
                    }
                }
            }
        }.formStyle(.grouped).toggleStyle(.checkbox)
    }

    private func selected(_ key: String, in values: Binding<Set<String>>, destination: Bool = true) -> Binding<Bool> {
        Binding(get: { values.wrappedValue.contains(key) }, set: { value in
            if destination { group = "" }
            if value { values.wrappedValue.insert(key) } else { values.wrappedValue.remove(key) }
        })
    }

    private func scan() {
        let picker = NSOpenPanel()
        picker.canChooseFiles = false
        picker.canChooseDirectories = true
        guard picker.runModal() == .OK, let folder = picker.url?.path, let session = store.session else { return }
        busy = true
        message = ""
        Task {
            defer { busy = false }
            do {
                let scan: ProjectScan = try await store.engine.call("scanProjects", ["folder": folder], session: session)
                guard session == store.session else { return }
                let added = Set(scan.roots).subtracting(projects)
                discovered.formUnion(added)
                message = "\(added.count) new roots found · \(scan.skipped) skipped. Select the roots to include."
            } catch { message = error.localizedDescription }
        }
    }

    private func preview() {
        guard let session = store.session else { return }
        let selection: [String: Any] = [
            "roots": roots.sorted(), "hosts": hosts.sorted(), "workers": workers.sorted(),
            "group": group, "save_as": revoke ? "" : saveAs, "mode": revoke ? "revoke" : "grant",
            "include_restricted": restricted, "allow_unverified": unverified
        ]
        busy = true
        message = ""
        Task {
            defer { busy = false }
            do {
                let plan: GrantPreview = try await store.engine.call("previewGrants", ["selection": selection], session: session)
                guard session == store.session else { return }
                review = plan
            } catch { message = error.localizedDescription }
        }
    }

    private func write(_ token: String, undo: Bool) {
        guard let session = store.session else { return }
        busy = true
        message = ""
        Task {
            defer { busy = false; review = nil }
            do {
                try await store.writeCatalog(undo ? "undoGrants" : "applyGrants", ["token": token], session: session)
                guard session == store.session else { return }
                undoToken = undo ? nil : token
                message = undo ? "Restored previous settings." : "Saved · \(review?.changed ?? 0) projects changed."
            } catch {
                message = error is EngineDisconnected ? (store.issue ?? error.localizedDescription) : error.localizedDescription
            }
        }
    }
}
