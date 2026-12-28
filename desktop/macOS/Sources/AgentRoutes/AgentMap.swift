import SwiftUI
import SlexUi

struct AgentState {
    let key: String
    init(_ key: String) { self.key = key }
    var symbol: String {
        switch key {
        case "running": "waveform"
        case "completed", "accepted": "checkmark.circle.fill"
        case "failed", "rejected": "exclamationmark.triangle.fill"
        case "queued": "clock"
        case "cancelling": "stop.circle"
        case "cancelled": "xmark.circle"
        case "interrupted": "pause.circle"
        case "skipped": "minus.circle"
        default: "circle.dotted"
        }
    }
    var color: Color {
        switch key {
        case "running": SlexInk.teal
        case "completed", "accepted": SlexInk.positive
        case "failed", "rejected": SlexInk.critical
        case "queued", "interrupted": SlexInk.caution
        case "cancelling": SlexInk.review
        default: .secondary
        }
    }
}

struct AgentBadge: View {
    @Environment(Panel.self) private var p
    let state: AgentState
    var pill = false

    var body: some View {
        Label(p.label(state.key), systemImage: state.symbol)
            .font(pill ? SlexType.section : SlexType.badge)
            .foregroundStyle(state.color)
            .padding(.horizontal, pill ? 11 : 0)
            .padding(.vertical, pill ? 6 : 0)
            .background(state.color.opacity(pill ? 0.1 : 0), in: Capsule())
    }
}

extension Doc {
    func canStop(worker: Doc) -> Bool {
        let cancellable = ["queued", "running"]
        return !self["simulation"].yes && !self["legacy"].yes && !self["finished"].yes
            && self["decision"] == .null && cancellable.contains(self["state"].str)
            && cancellable.contains(worker["state"].str)
    }
}

struct AgentMap: View {
    let run: Doc
    let active: Bool
    let reservedSlots: Int
    var compact = false
    @Environment(Panel.self) private var p
    @Environment(\.slexMotion) private var motion
    @State private var selectedByRun: [String: Int] = [:]
    private var jobs: [Doc] { run["workers"].list }
    private var current: Int {
        guard let index = selectedByRun[run.runID], jobs.indices.contains(index) else { return 0 }
        return index
    }
    private var completed: Int { jobs.filter { ["completed","accepted"].contains($0["state"].str) }.count }
    private let stride: CGFloat = 66

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            if jobs.isEmpty {
                Label(p.t("Lead", "Ведущий") + " · " + run.activityLead, systemImage: "person.crop.circle")
            } else if compact {
                if jobs.count > 1 {
                    VStack(spacing: 8) {
                        ForEach(jobs.indices, id: \.self) { i in node(i) }
                    }
                    .background(alignment: .top) {
                        SlexListSelection(index: current, rowHeight: stride - 8, spacing: 8)
                    }
                    .id(run.runID)
                }
                details(current).id(run.runID)
            } else {
                HStack {
                    Text(p.t("Agents", "Агенты")).font(SlexType.section)
                    Spacer()
                    Text("\(completed) / \(jobs.count)").font(SlexType.identifier).foregroundStyle(SlexInk.secondary)
                }
                GeometryReader { geo in
                    let width = geo.size.width
                    let branch = min(228, width * 0.52)
                    let hub = min(132, width * 0.31)
                    let height = geo.size.height
                    let center = CGPoint(x: hub, y: height / 2)
                    ZStack(alignment: .leading) {
                        ForEach(jobs.indices, id: \.self) { i in
                            let state = AgentState(jobs[i]["state"].str)
                            FlowLink(start: center, end: CGPoint(x: width - branch, y: height / 2 + (CGFloat(i) - CGFloat(jobs.count - 1) / 2) * stride),
                                     color: state.color, running: active && state.key == "running")
                        }
                        VStack(spacing: 7) {
                            ProgressRing(value: Double(completed) / Double(max(1, jobs.count)), segments: jobs.count) {
                                Image(systemName: "point.3.connected.trianglepath.dotted").font(.title2)
                            }.frame(width: 50, height: 50)
                            Text(run.activityLead).font(SlexType.rowTitle).lineLimit(1)
                            Text(p.t("Lead","Ведущий")).font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                        }.padding(.vertical, 12).frame(width: hub)
                            .background { SlexGlass(in: SlexMetrics.formShape) }
                            .overlay(SlexMetrics.formShape.strokeBorder(.primary.opacity(0.1)))
                            .help(run["lead_model"].str)
                        VStack(spacing: 8) {
                            ForEach(jobs.indices, id: \.self) { i in
                                node(i)
                            }
                        }
                        .frame(width: branch)
                        .background(alignment: .top) {
                            SlexListSelection(index: current, rowHeight: stride - 8, spacing: 8)
                        }
                        // Travel and status animation are meaningful only within one team.
                        .id(run.runID)
                        .frame(maxWidth: .infinity, alignment: .trailing)
                    }.frame(width: width, height: height)
                }
                // Keep the hub and detail card still when a small team hands off to
                // a single worker. Larger teams only take the space they need.
                .frame(height: max(134, CGFloat(max(jobs.count, min(reservedSlots, 3))) * stride))
                .padding(16)
                .background(.primary.opacity(0.028), in: SlexMetrics.formShape)
                .overlay(SlexMetrics.formShape.strokeBorder(.primary.opacity(0.07)))
                details(current)
                    .modifier(LibraryArrival(selection: String(current)))
                    .id(run.runID)
            }
            if !run["lead_model"].str.isEmpty {
                Text(p.t("Lead model", "Модель ведущего") + " · " + run["lead_model"].str)
                    .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
            }
        }
    }

    private func name(_ job: Doc, _ index: Int) -> String {
        if job["lead"].yes { return p.t("Lead","Ведущий") }
        return [job["name"].str, job["integration"].str, "#\(index + 1)"].first { !$0.isEmpty } ?? ""
    }

    private func node(_ i: Int) -> some View {
        let job = jobs[i], state = AgentState(job["state"].str)
        let progress = state.key == "running" ? p.progressLabel(job["progress"]) : ""
        let status = progress.isEmpty ? p.label(state.key) : progress
        return Button { selectedByRun[run.runID] = i } label: {
            HStack(spacing: 10) {
                Image(systemName: state.symbol)
                    .font(.system(size: 17, weight: .medium))
                    .symbolEffect(.variableColor.iterative, options: .repeating,
                                  isActive: motion.enabled && active && state.key == "running")
                    .contentTransition(motion.enabled ? .symbolEffect(.replace) : .identity)
                    .foregroundStyle(state.color).frame(width: 32, height: 32)
                    .background(state.color.opacity(0.1), in: Circle())
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 3) {
                    Text(name(job, i)).font(SlexType.rowTitle).lineLimit(1)
                    Text(status).foregroundStyle(state.color).font(SlexType.detail).lineLimit(1)
                }
                Spacer(minLength: 0)
                if i == current { Image(systemName: "chevron.right").font(.caption2).foregroundStyle(SlexInk.secondary) }
            }
            .padding(.horizontal, 12)
            .frame(height: stride - 8)
            .background(.primary.opacity(0.035), in: SlexMetrics.rowShape)
            .contentShape(Rectangle())
        }
        .buttonStyle(SlexActionStyle(.row))
        .accessibilityLabel(name(job, i))
        .accessibilityValue(status)
        .accessibilityRemoveTraits(i == current ? [] : .isSelected)
        .accessibilityAddTraits(i == current ? .isSelected : [])
        .animation(motion.settle, value: state.key)
    }

    private func details(_ i: Int) -> some View {
        let job = jobs[i], destination = job["recipient"]
        let number = job["worker"].int > 0 ? job["worker"].int : i+1
        let args: [String: Doc] = ["run_id":run["run_id"], "worker":.number(number)]
        let meta = [destination["provider"].str, destination["profile"].str, destination["funding"].str,
                    String(job["participant_id"].str.suffix(8))].filter { !$0.isEmpty }
        let state = AgentState(job["state"].str)
        let progress = job["progress"]
        return VStack(alignment: .leading, spacing: 9) {
            HStack {
                Text("#\(number)  " + name(job, i)).font(SlexType.rowTitle)
                Spacer()
                AgentBadge(state: state)
            }
            if state.key == "running" && progress["at"].int > 0 {
                let time = Date(timeIntervalSince1970: Double(progress["at"].int))
                let updated = p.t("Updated ", "Обновлено в ") + time.formatted(date: .omitted, time: .standard)
                let usage = progress["size"].int > 0 && progress["used"] != .null
                    ? p.t("Context ", "Контекст ") + "\(progress["used"].int) / \(progress["size"].int)" : ""
                Text([p.progressLabel(progress), updated, usage].filter { !$0.isEmpty }.joined(separator: " · "))
                    .foregroundStyle(SlexInk.teal)
            }
            Text([destination["model"].str, destination["effort"].str, job["specialization"].str]
                .filter { !$0.isEmpty }.joined(separator:" · ")).font(SlexType.section)
            if !meta.isEmpty {
                Text(meta.joined(separator:" · ")).foregroundStyle(SlexInk.secondary)
            }
            if !job["paths"].list.isEmpty {
                Text(p.t("Patch", "Патч") + " · " + job["paths"].list.map(\.str).joined(separator:", ")).textSelection(.enabled)
            }
            if job["attempt_id"] != .null && run["winner"]["attempt_id"] == job["attempt_id"] {
                Label(p.t("Integrated", "Применён"), systemImage:"checkmark.circle")
            }
            #if DEBUG && AGENT_ROUTES_DEMO
            if run["simulation"].yes {
                Text(job["detail"].str).foregroundStyle(SlexInk.secondary)
            }
            #endif
            if !run["simulation"].yes {
                if run.canStop(worker: job) {
                    Button(role: .destructive) { p.send("stop",args) } label: {
                        Label(job["lead"].yes ? p.t("Cancel step", "Отменить шаг") : p.t("Stop","Стоп"), systemImage: "stop.fill")
                    }.buttonStyle(SlexActionStyle(.destructive))
                    if job["lead"].yes {
                        Text(p.t("Cancelling closes the step in Agent Routes. To stop the reply, use the chat.",
                                 "Отмена закроет шаг в Agent Routes. Чтобы остановить ответ ведущего, используйте чат."))
                            .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                    }
                }
                if !job["lead"].yes && state.key == "completed" {
                    Button { p.send("inspect",args) } label: {
                        Label(p.t("Result","Результат"), systemImage: "doc.text")
                    }.buttonStyle(SlexActionStyle()).disabled(run.reviewLocked)
                        .accessibilityLabel(p.t("Result for worker ", "Результат исполнителя ") + String(number))
                }
            }
        }
        .padding(16).frame(maxWidth: .infinity, alignment: .leading)
        .background(.primary.opacity(0.045), in: SlexMetrics.formShape)
    }
}

private struct FlowLink: View {
    let start: CGPoint
    let end: CGPoint
    let color: Color
    let running: Bool
    @Environment(\.slexMotion) private var motion

    var body: some View {
        let mid = (start.x + end.x) / 2
        let link = Path { path in
            path.move(to: start)
            path.addCurve(to: end, control1: CGPoint(x: mid, y: start.y), control2: CGPoint(x: mid, y: end.y))
        }
        link.stroke(color.opacity(0.35), lineWidth: 1.5)
            .overlay {
                if running && motion.enabled {
                    TimelineView(.animation(minimumInterval: 1 / 30)) { tick in
                        let phase = tick.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 1)
                        link.stroke(color, style: StrokeStyle(lineWidth: 2, lineCap: .round, dash: [4, 14], dashPhase: -18 * phase))
                    }
                }
            }
            .allowsHitTesting(false)
            .accessibilityHidden(true)
    }
}
