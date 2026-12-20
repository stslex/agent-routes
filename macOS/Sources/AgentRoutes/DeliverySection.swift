import SwiftUI

extension WorkflowView {
    @ViewBuilder func quotaLabel(_ key: String) -> some View {
        if let item = overview?.catalog.first(where: { $0.integration == key }) {
            Text(item.quota?.label ?? ui("Remaining quota unknown")).font(.caption).foregroundStyle(.secondary)
            if item.canRefreshQuota == true {
                Button(ui("Refresh quota")) { request("quota-refresh", ["integration": key]) }
            }
        }
    }
}

struct DeliverySection: View {
    @Binding var summary: DeliverySummary?
    let workflows: [String]
    let initial: String?
    let submit: ([String: Any]) -> Void
    @State private var workflow = ""
    @State private var editing = false
    @State private var intent = ""
    @State private var key = ""
    @State private var text = ""
    @State private var tasks = ""
    @State private var selectors = [DeliverySummary.Selector]()
    @State private var removedSelectors = [String]()
    @State private var existing = false
    @State private var reviews = ""
    @State private var required = true
    @State private var manual = false
    @State private var reasons = [String: String]()

    private func send(_ mode: String, _ fields: [String: Any] = [:]) {
        var request = fields
        request["workflow"] = workflow
        request["mode"] = mode
        request["proof"] = summary?.proof
        request["revision"] = summary?.revision
        submit(request)
        editing = false
    }

    private func edit(_ row: DeliverySummary.Criterion?) {
        intent = summary?.intent ?? ""
        key = row?.id ?? ""
        text = row?.text ?? ""
        tasks = row?.tasks ?? ""
        selectors = row?.selectors ?? []
        removedSelectors = []
        existing = row != nil
        reviews = row?.reviews ?? ""
        required = row?.required ?? true
        manual = row?.manual ?? false
        editing = true
    }

    @ViewBuilder private var editor: some View {
        TextField(ui("Original intent"), text: $intent, axis: .vertical)
        TextField(ui("Stable ID"), text: $key).disabled(existing)
        TextField(ui("Requirement"), text: $text, axis: .vertical)
        TextField(ui("Result task IDs, comma separated"), text: $tasks)
        ForEach($selectors) { $selector in
            HStack {
                TextField(ui("Check"), text: $selector.check)
                TextField(ui("Variant"), text: $selector.variant)
                TextField(ui("Whole check"), text: $selector.test)
                TextField(ui("Any environment"), text: $selector.environment)
                Button(ui("Up")) {
                    if let i = selectors.firstIndex(where: { $0.id == selector.id }), i > 0 {
                        selectors.swapAt(i, i - 1)
                    }
                }.disabled(selectors.first?.id == selector.id)
                Button(ui("Remove")) {
                    let id = selector.id
                    if !id.hasPrefix("new-") { removedSelectors.append(id) }
                    selectors.removeAll { $0.id == id }
                }
            }
            if selector.environment.isEmpty {
                Text(ui("Any environment can satisfy this check.")).font(.caption)
            }
        }
        Button(ui("Add check")) { selectors.append(.init()) }
        if !removedSelectors.isEmpty {
            Text(ui("Saving removes %1 check(s) and invalidates previous confirmation.").replacingOccurrences(of: "%1", with: String(removedSelectors.count)))
        }
        TextField(ui("Review task IDs, comma separated"), text: $reviews)
        Toggle(ui("Required"), isOn: $required)
        Toggle(ui("Host inspection"), isOn: $manual)
        HStack {
            Button(ui("Save criterion")) {
                send("save", ["intent": intent, "id": key, "text": text, "tasks": tasks,
                              "selectors": selectors.map(\.payload), "removedSelectors": removedSelectors,
                              "reviews": reviews, "manual": manual, "required": required])
            }.buttonStyle(.borderedProminent)
            Button(ui("Cancel")) { editing = false }
        }
    }

    private func criterion(_ row: DeliverySummary.Criterion) -> some View {
        DisclosureGroup(row.title) {
            Text(row.detail).textSelection(.enabled)
            HStack {
                Button(ui(row.removed ? "Restore" : "Edit")) { edit(row) }
                if !row.removed {
                    Button(ui("Mark removed")) {
                        send("remove", ["id": row.id, "intent": summary?.intent ?? ""])
                    }
                }
                if row.canAccept {
                    Button(ui("Confirm")) { send("accept", ["id": row.id]) }
                }
                TextField(ui("Exception reason"), text: Binding(get: { reasons[row.id] ?? "" },
                                                           set: { reasons[row.id] = $0 }))
                Button(ui("Record exception")) {
                    send("except", ["id": row.id, "reason": reasons[row.id] ?? ""])
                }.disabled((reasons[row.id] ?? "").isEmpty)
            }
        }
    }

    var body: some View {
        Section(ui("Delivery")) {
            HStack {
                TextField(ui("Workflow ID"), text: $workflow)
                if !workflows.isEmpty {
                    Menu(ui("Runs")) {
                        ForEach(workflows, id: \.self) { name in Button(name) { workflow = name } }
                    }
                }
                Button(ui("Open delivery")) { send("open") }.disabled(workflow.isEmpty)
            }
            if let summary, summary.workflow == workflow {
                Text(summary.title).font(.headline)
                Text(summary.detail).textSelection(.enabled)
                Text(summary.intent)
                ForEach(summary.replacements, id: \.handle) { item in
                    Button(ui("Preview replacement") + " · \(item.task) · #\(item.generation)") {
                        send("preview-replacement", ["handle": item.handle, "task": item.task,
                                                     "generation": item.generation])
                    }
                }
                if let plan = summary.replacement {
                    Text(plan.detail).font(.system(.body, design: .monospaced)).textSelection(.enabled)
                    HStack {
                        Button(ui("Accept this manual replacement")) {
                            send("accept-replacement", plan.acceptance)
                        }
                        Button(ui("Cancel")) { send("open") }
                    }
                }
                ForEach(summary.renew, id: \.handle) { item in
                    Button(ui("Allow new review") + " · \(item.task) · " + ui("after") + " #\(item.generation)") {
                        send("renew", ["handle": item.handle, "generation": item.generation])
                    }
                }
                ForEach(summary.rows) { row in
                    criterion(row)
                    Text(row.next).foregroundStyle(.secondary)
                }
                if editing { editor } else { Button(ui("Add criterion")) { edit(nil) } }
                Text(ui("Run checks locally with") + " agent-routes coordinate verify --workflow \(workflow) --check unit --variant debug --environment local -- <command>. " + ui("Reopen Delivery to refresh."))
                    .textSelection(.enabled).font(.caption)
            }
        }
        .onAppear { if workflow.isEmpty { workflow = initial ?? workflows.first ?? "" } }
        .onChange(of: workflow) { _, _ in summary = nil; editing = false; reasons = [:] }
    }
}
