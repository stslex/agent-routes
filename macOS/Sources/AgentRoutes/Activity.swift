import SwiftUI

struct Dashboard: View {
    @ObservedObject var store: Store
    @ObservedObject var updates: Updates
    @State private var visibility = NavigationSplitViewVisibility.all

    var body: some View {
        NavigationSplitView(columnVisibility: $visibility) {
            List(selection: $store.page) {
                Section {
                    item(.activity, badge: store.snapshot.active)
                }
                Section("Configuration") {
                    ForEach([Page.routes, .targets, .projects, .hosts]) { item($0) }
                }
                Section { item(.preferences, badge: updates.available == nil ? 0 : 1) }
            }
            .listStyle(.sidebar)
            .navigationTitle(store.catalog.name)
            .navigationSplitViewColumnWidth(min: 168, ideal: 190, max: 260)
            .safeAreaInset(edge: .bottom) {
                HStack(spacing: 7) {
                    Circle().fill(store.snapshot.failed ? .orange : store.snapshot.active > 0 ? .green : Color.secondary.opacity(0.5))
                        .frame(width: 8, height: 8)
                    Text(store.snapshot.active == 0 ? "No active workers" :
                         store.snapshot.activityCounts.joined(separator: "\n"))
                        .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                    Spacer()
                    Button { Task { await store.load(); await store.refresh(reloadDetails: true) } } label: {
                        Image(systemName: "arrow.clockwise")
                    }.buttonStyle(.plain).help("Reload settings and history").keyboardShortcut("r")
                }.font(.callout).padding(16)
            }
        } detail: {
            Group {
                if !store.hasCatalog && store.page != .activity {
                    ContentUnavailableView("Connecting to the local engine", systemImage: "ellipsis.circle")
                } else {
                    switch store.page {
                    case .activity: Activity(store: store)
                    case .routes, .targets, .projects, .hosts: Library(store: store).id(store.page)
                    case .preferences: Preferences(store: store, updates: updates)
                    }
                }
            }
            .navigationTitle(store.page.rawValue)
            .safeAreaInset(edge: .top, spacing: 0) {
                if let message = store.issue ?? store.notice {
                    HStack {
                        Image(systemName: store.issue == nil ? "checkmark.circle" : "exclamationmark.triangle")
                        Text(message).textSelection(.enabled)
                        Spacer()
                        Button("Dismiss") { store.issue = nil; store.notice = nil }
                    }.padding(12).background(.bar)
                }
            }
        }
    }

    private func item(_ page: Page, badge: Int = 0) -> some View {
        Label(page.rawValue, systemImage: page.symbol)
            .badge(badge)
            .contentShape(Rectangle())
            .tag(page)
    }
}

struct Activity: View {
    @ObservedObject var store: Store
    @State private var search = ""
    @State private var showsAnalytics = false

    var body: some View {
        content
            .toolbar {
                Button("Analytics", systemImage: "chart.bar.xaxis") { showsAnalytics = true }
            }
            .task { await store.refresh(reloadDetails: true) }
            .sheet(isPresented: $showsAnalytics, onDismiss: {
                Task { await store.refresh(reloadDetails: true) }
            }) { Analytics(engine: store.engine) }
    }

    @ViewBuilder private var content: some View {
        if store.snapshot.workers.isEmpty {
            GeometryReader { viewport in
                ScrollView {
                    welcome.frame(maxWidth: .infinity).frame(minHeight: viewport.size.height)
                }
            }
        } else {
            let rows = store.snapshot.workers.filter {
                search.isEmpty || [$0.origin, $0.name, $0.task, $0.state].joined(separator: " ")
                    .localizedCaseInsensitiveContains(search)
            }
            let running = rows.filter { $0.live && !$0.isQueued }
            let queued = rows.filter { $0.live && $0.isQueued }
            let recent = rows.filter { !$0.live }
            HSplitView {
                List(selection: Binding(get: { store.selection }, set: { id in
                    if let row = store.snapshot.workers.first(where: { $0.id == id }) { store.select(row) }
                })) {
                    workerSection("Running", rows: running)
                    workerSection("Queued", rows: queued)
                    workerSection("Recent", rows: recent)
                }
                // Rebuild only when the section structure changes. Moving the
                // same row between new sections can reenter NSTableView layout.
                .id([running.isEmpty, queued.isEmpty, recent.isEmpty])
                .listStyle(.inset).frame(minWidth: 250, idealWidth: 310, maxWidth: 440)
                if let selected = store.selected {
                    Inspector(worker: selected, store: store).id(selected.id).frame(minWidth: 390)
                } else {
                    ContentUnavailableView("Select a worker", systemImage: "cursorarrow.click")
                }
            }
            .searchable(text: $search, placement: .toolbar, prompt: "Filter workers")
        }
    }

    @ViewBuilder private func workerSection(_ title: String, rows: [Worker]) -> some View {
        if !rows.isEmpty {
            Section(title) {
                ForEach(rows) { row in WorkerLine(worker: row).tag(row.id) }
            }
        }
    }

    private var welcome: some View {
        VStack(spacing: 24) {
            Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 96, height: 96)
            VStack(spacing: 8) {
                Text("Ready for your first run").font(.title.weight(.semibold))
                Text("Set up a route, then call it from your MCP host.").foregroundStyle(.secondary)
            }
            VStack(spacing: 0) {
                link(.targets, "Choose a client and model", "\(store.catalog.targets.count) integrations")
                Divider()
                link(.projects, "Allow a Git repository", "\(store.catalog.projects.count) projects")
                Divider()
                link(.hosts, "Connect an MCP host", "\(store.hosts.filter { $0.state == "installed" }.count) installed")
                Divider()
                link(.routes, "Review route commands", "\(store.catalog.routes.values.filter(\.enabled).count) enabled")
            }
            .padding(.horizontal, 16).background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 16))
            .frame(maxWidth: 420)
            if let route = store.catalog.routes.keys.sorted().first(where: { store.catalog.routes[$0]?.enabled == true }) {
                Text("$\(route) review my changes against HEAD")
                    .font(.system(.callout, design: .monospaced)).textSelection(.enabled)
            }
        }
    }

    func link(_ page: Page, _ title: String, _ detail: String) -> some View {
        Button { store.page = page } label: {
            HStack(spacing: 12) {
                Image(systemName: page.symbol).foregroundStyle(Color.accentColor).frame(width: 20)
                Text(title)
                Spacer()
                Text(detail).foregroundStyle(.secondary)
                Image(systemName: "chevron.right").font(.caption).foregroundStyle(.tertiary)
            }.padding(.vertical, 13).contentShape(Rectangle())
        }.buttonStyle(.plain)
    }
}

struct WorkerLine: View {
    let worker: Worker
    var body: some View {
        HStack(alignment: .top, spacing: 9) {
            Image(systemName: worker.symbol).foregroundStyle(worker.color).font(.title3)
            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Text(worker.name).fontWeight(.semibold)
                    if worker.live {
                        Text(worker.assignment).font(.caption.monospacedDigit())
                            .foregroundStyle(.secondary).layoutPriority(1)
                    }
                    Spacer()
                    Text(worker.isQueued ? "Queued" : worker.elapsed)
                        .monospacedDigit().foregroundStyle(.secondary).layoutPriority(1)
                }
                Text(worker.origin).foregroundStyle(.secondary).font(.callout)
                Text(worker.phase.capitalized + " · " + worker.task).font(.callout)
                if worker.live, !worker.isQueued, let step = worker.steps.first {
                    Label([step.tool.capitalized, step.file].filter { !$0.isEmpty }.joined(separator: "  "),
                          systemImage: "chevron.right").font(.caption).foregroundStyle(.secondary)
                }
            }
        }.lineLimit(1).padding(.vertical, 5).contentShape(Rectangle())
    }
}

struct Inspector: View {
    let worker: Worker
    @ObservedObject var store: Store
    @State private var copied = false
    @State private var stopBatch = false
    @State private var approve = false
    private var completed: Int { store.details?.completed ?? worker.completed }
    private var count: Int { store.details?.count ?? worker.count }
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                HStack {
                    Label(worker.state.capitalized, systemImage: worker.symbol).foregroundStyle(worker.color)
                    Spacer()
                    if !worker.isQueued { Text(worker.elapsed).monospacedDigit() }
                }
                if worker.isQueued {
                    Text("Waiting for a worker slot.").foregroundStyle(.secondary)
                }
                if let stopActionTitle = worker.stopActionTitle {
                    HStack {
                        Button(stopActionTitle, role: .destructive) { store.perform("stop", worker.args) }
                        if worker.count > 1 {
                            Button("Stop Run…") { stopBatch = true }
                                .confirmationDialog("Stop this run?", isPresented: $stopBatch) {
                                    Button("Stop Run", role: .destructive) { store.perform("stopRun", worker.args) }
                                } message: {
                                    Text("This stops running workers and cancels queued tasks in this run.")
                                }
                        }
                    }
                }
                Text(worker.task).font(.title2.weight(.semibold)).textSelection(.enabled)
                Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 7) {
                    field("Origin", worker.origin)
                    field("Worker", "\(worker.name) #\(worker.worker)  ·  \(worker.model ?? "—")  ·  \(worker.effort)")
                    field("Run", "\(worker.phase.capitalized)  ·  \(completed)/\(count) done  ·  \(worker.run)")
                    if worker.phase == "review" {
                        field("Review role", worker.review_role?.capitalized ?? "General")
                        field("Review scope", worker.diff_bytes.map { "Full diff · \($0.formatted()) bytes" } ?? "Not recorded")
                    }
                    if !worker.isQueued && worker.never_started != true {
                        field("Started", Date(timeIntervalSince1970: worker.started).formatted())
                    }
                    field("Tokens", store.details?.tokenSummary ?? worker.tokenSummary ?? "—")
                    if let root = store.details?.root { field("Project", root) }
                }
                if worker.size > 0 {
                    ProgressView(value: Double(min(worker.used, worker.size)), total: Double(worker.size)) {
                        Text("Context  ·  \(worker.used) / \(worker.size)").font(.caption)
                    }
                }
                if let message = worker.error ?? store.details?.issue { Text(message).foregroundStyle(.red).textSelection(.enabled) }
                if store.details?.locked ?? worker.locked {
                    Label("Findings unlock when all reviewers finish.", systemImage: "lock").foregroundStyle(.secondary)
                } else if store.details?.review_incomplete ?? worker.review_incomplete ?? false {
                    Label("\(completed) of \(count) reviewers completed successfully", systemImage: "exclamationmark.triangle")
                        .foregroundStyle(.orange)
                }
                if let missing = store.details?.missingReviewers {
                    Text("Missing results · " + missing).foregroundStyle(.secondary)
                }
                RetryView(worker: worker, store: store)
                if let info = store.details {
                    if let draft = info.draft {
                        Divider()
                        Text("Proposed Hermes skill").font(.headline)
                        Text(draft).font(.body.monospaced()).textSelection(.enabled)
                        HStack {
                            Button("Dismiss") { store.perform("reject", worker.args) }
                            Button("Save Skill…") { approve = true }
                                .confirmationDialog("Write this skill to the original Hermes profile?", isPresented: $approve) {
                                    Button("Save Skill") { store.perform("accept", worker.args) }
                                }
                        }
                    }
                    if let report = info.report {
                        Divider()
                        Text("Report").font(.headline)
                        if let summary = info.reviewSummary { Text(summary).foregroundStyle(.secondary) }
                        Text(verbatim: report).textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                        if let patch = info.patch {
                            Text(info.changed?.joined(separator: "\n") ?? "").font(.body.monospaced()).textSelection(.enabled)
                            if let hash = info.sha256 { Text("SHA-256  " + hash).font(.caption.monospaced()).textSelection(.enabled) }
                            Button(copied ? "Path Copied" : "Copy Patch Path") {
                                NSPasteboard.general.clearContents()
                                NSPasteboard.general.setString(patch, forType: .string)
                                copied = true
                            }
                        }
                    }
                    if let findings = info.editableFindings(for: worker), !findings.isEmpty {
                        Divider()
                        findingDecisions(findings)
                    }
                    Divider()
                    Text("Tool activity  ·  \(info.total ?? 0)").font(.headline)
                    if let steps = info.steps, !steps.isEmpty {
                        ForEach(Array(steps.enumerated()), id: \.offset) { _, step in
                            HStack {
                                Text(Date(timeIntervalSince1970: step.time), style: .time).monospacedDigit().foregroundStyle(.secondary)
                                Text(step.tool.capitalized).fontWeight(.medium)
                                Text(step.file).lineLimit(1).truncationMode(.middle)
                                Spacer()
                                Text(step.state.replacingOccurrences(of: "_", with: " ")).foregroundStyle(.secondary)
                            }.font(.callout)
                        }
                    } else { Text("No tool calls recorded.").foregroundStyle(.secondary) }
                }
            }.padding(22).frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func findingDecisions(_ findings: [Finding]) -> some View {
        let saving = store.findingSaves.contains(worker.id)
        return VStack(alignment: .leading, spacing: 12) {
            Text("Finding decisions").font(.headline)
            if saving { ProgressView("Saving decision…").controlSize(.small) }
            ForEach(findings) { finding in
                VStack(alignment: .leading, spacing: 5) {
                    Text(verbatim: finding.label).textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                    if let saved = finding.savedDecision {
                        Picker("Decision", selection: Binding(
                            get: { saved }, set: { store.setFinding($0, for: finding, on: worker) }
                        )) {
                            ForEach(FindingDecision.allCases, id: \.self) { decision in
                                Text(decision.label).tag(decision)
                            }
                        }
                        .pickerStyle(.menu)
                        .accessibilityLabel(Text(verbatim: "Decision for \(finding.label)"))
                        .disabled(saving)
                    } else {
                        Text("Decision unavailable").foregroundStyle(.secondary)
                    }
                }
            }
        }
    }

    func field(_ label: String, _ value: String) -> some View {
        GridRow {
            Text(label).foregroundStyle(.secondary)
            Text(value).textSelection(.enabled)
        }
    }
}

enum IndicatorLayout {
    // Padding, header, dividers and footer, plus room for the optional update button.
    static func controlsHeight(hasUpdate: Bool) -> CGFloat { hasUpdate ? 134 : 104 }
    static let minimumBodyHeight: CGFloat = 50

    static func contentSize(in visibleFrame: NSRect, below anchor: NSRect,
                            rowCount: Int, hasUpdate: Bool) -> NSSize {
        let body = rowCount == 0 ? minimumBodyHeight : min(415, CGFloat(rowCount) * 88)
        let desiredHeight = controlsHeight(hasUpdate: hasUpdate) + body
        let belowButton = min(anchor.minY, visibleFrame.maxY) - visibleFrame.minY
        // The popover window measured 26 pt wider than its content on macOS.
        // Reserve room on both axes for the arrow and AppKit's window chrome.
        let chrome: CGFloat = 32
        return NSSize(width: max(1, min(350, floor(visibleFrame.width - chrome))),
                      height: max(1, min(desiredHeight, floor(belowButton - chrome))))
    }
}

struct Indicator: View {
    @ObservedObject var store: Store
    @ObservedObject var updates: Updates

    var body: some View {
        GeometryReader { viewport in
            let minimumHeight = IndicatorLayout.controlsHeight(hasUpdate: updates.available != nil)
                + IndicatorLayout.minimumBodyHeight
            // Usually only the worker list scrolls. If the screen cannot fit even
            // the controls and a short list viewport, let the entire panel scroll.
            ScrollView {
                panel.frame(height: max(viewport.size.height, minimumHeight))
            }
        }
    }

    private var panel: some View {
        let rows = store.snapshot.menu
        return VStack(spacing: 8) {
            HStack {
                Text(store.catalog.name).font(.headline).lineLimit(1)
                Spacer()
                Text(store.snapshot.activitySummary).foregroundStyle(.secondary).lineLimit(1)
                Button { store.reveal(.preferences) } label: { Image(systemName: "gearshape") }
                    .buttonStyle(.plain).help("Settings").accessibilityLabel("Settings")
            }.layoutPriority(1)
            Divider()
            if rows.isEmpty {
                Label("No recent activity", systemImage: "moon.zzz").foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollView {
                    VStack(spacing: 1) {
                        ForEach(rows) { worker in
                            Button { store.select(worker); store.reveal(.activity) } label: {
                                WorkerLine(worker: worker)
                            }.buttonStyle(.plain).help("Inspect worker")
                            if worker.id != rows.last?.id { Divider() }
                        }
                    }.padding(.trailing, 4)
                }.frame(maxHeight: .infinity)
            }
            if let release = updates.available {
                Button("Update to \(release.version)…") { store.reveal(.preferences) }
                    .lineLimit(1).layoutPriority(1)
            }
            Divider()
            HStack {
                Button("Open Activity") { store.reveal(.activity) }.keyboardShortcut(.return)
                Spacer()
                Button("Quit") { NSApp.terminate(nil) }.keyboardShortcut("q")
            }.lineLimit(1).layoutPriority(1)
        }.padding(14).frame(maxWidth: .infinity)
    }
}
