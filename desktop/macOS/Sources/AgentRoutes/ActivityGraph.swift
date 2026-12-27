import SwiftUI
import SlexUi

struct ActivityDiagram {
    let entry: Doc
    let latest: [String: Doc]
    let saved: Bool

    init?(run: Doc, group: [Doc], catalog: Doc) {
        let workflow = run["workflow"].str
        guard !workflow.isEmpty, !run["step"].str.isEmpty else { return nil }
        let saved = run["workflow_graph"] != .null
        let entry = saved ? run["workflow_graph"] : catalog["workflows"][workflow]
        let nodes = entry["graph"]["nodes"].list
        let steps = Doc.orderedSteps(group).filter {
            $0["workflow"].str == workflow && $0["workflow_call_id"].str == run["workflow_call_id"].str
        }
        let matching = steps.filter { step in
            nodes.contains { $0["id"] == step["step"] && $0["phase"] == step["phase"] }
        }
        guard matching.contains(where: { $0.runID == run.runID }),
              saved || matching.count == steps.count else { return nil }
        self.saved = saved
        self.entry = entry
        let byID = Dictionary(matching.map { ($0.runID, $0) }, uniquingKeysWith: { _, last in last })
        self.latest = Dictionary(matching.map { ($0["step"].str, byID[$0["accepted_run"].str] ?? $0) },
                                 uniquingKeysWith: { _, last in last })
    }
}

struct ActivityGraph: View {
    @Environment(Panel.self) private var p
    let diagram: ActivityDiagram
    let run: Doc
    let picked: (String) -> Void

    var body: some View {
        let nodes = diagram.entry["graph"]["nodes"].list
        let points = GraphCanvas.points(in: diagram.entry)
        let left = (points.map(\.x).min() ?? 0) - 68
        let top = (points.map(\.y).min() ?? 0) - 28
        let width = (points.map(\.x).max() ?? 0) + 68 - left
        let height = (points.map(\.y).max() ?? 0) + 28 - top
        let selected = nodes.firstIndex { $0["id"] == run["step"] } ?? -1
        GeometryReader { geo in
            let scale = max(0.85, min(1, (geo.size.width - 72) / width, 298 / height))
            let extent = max(geo.size.width, width * scale + 72)
            let centers = points.map { point in
                CGPoint(x: (extent - width * scale) / 2 + (point.x - left) * scale, y: 18 + (point.y - top) * scale)
            }
            let edges = GraphCanvas.edges(nodes, centers: centers, scale: scale, selection: selected)
            ScrollViewReader { reader in
                ScrollView([.horizontal, .vertical]) {
                    ZStack(alignment: .topLeading) {
                        Canvas { context, _ in
                            for edge in edges {
                                edge.link.draw(in: &context, scale: scale,
                                    color: edge.active ? SlexInk.teal : .primary.opacity(0.46), active: edge.active)
                            }
                        }.allowsHitTesting(false)
                        ForEach(nodes.indices, id: \.self) { i in
                            let id = nodes[i]["id"].str
                            card(id, selected: i == selected)
                                .scaleEffect(scale).position(centers[i]).id(id)
                        }
                    }.frame(width: extent, height: height * scale + 36)
                }
                .onChange(of: run.runID, initial: true) {
                    reader.scrollTo(run["step"].str, anchor: .center)
                }
            }
        }
        .frame(height: min(height + 36, 334))
        .background(.primary.opacity(0.028), in: SlexMetrics.formShape)
        .overlay(SlexMetrics.formShape.strokeBorder(.primary.opacity(0.07)))
    }

    private func card(_ id: String, selected: Bool) -> some View {
        let step = diagram.latest[id]
        let state = AgentState(step?["state"].str ?? "")
        let status = step == nil ? p.t("Not started", "Нет запуска") : p.label(state.key)
        return Button {
            if let step { picked(step.runID) }
        } label: {
            HStack(spacing: 7) {
                Image(systemName: state.symbol).foregroundStyle(state.color)
                VStack(alignment: .leading, spacing: 2) {
                    Text(id).font(.system(size: 12, weight: .semibold))
                    Text(status).font(.system(size: 11)).foregroundStyle(state.color)
                }.lineLimit(1).minimumScaleFactor(0.85)
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 10).frame(width: 136, height: 56)
            .background(state.color.opacity(state.key == "running" ? 0.15 : 0.05), in: SlexMetrics.rowShape)
            .overlay(SlexMetrics.rowShape.strokeBorder(selected ? Color.primary : state.color.opacity(0.42),
                                                        lineWidth: selected ? 2 : 1))
            .contentShape(Rectangle())
        }.buttonStyle(.plain)
        .disabled(step == nil)
        .accessibilityAddTraits(selected ? .isSelected : [])
        .help(id + " · " + status)
    }
}
