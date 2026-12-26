import SwiftUI
import SlexUi

struct WorkflowSummary: View {
    @Environment(Panel.self) var p
    let id: String
    let entry: Doc
    let edit: () -> Void
    let remove: () -> Void

    private var graph: Doc { entry["graph"] }
    private var multi: Bool { graph["kind"].str == "multi" }
    private var items: [Doc] { graph[multi ? "workflows" : "nodes"].list }
    private var command: String {
        "$" + (entry["conflict_name"].str.isEmpty ? id : entry["conflict_name"].str)
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 12) {
                        heading.fixedSize(horizontal: true, vertical: false)
                        Spacer(minLength: 0)
                        actions
                    }
                    VStack(alignment: .leading, spacing: 14) {
                        heading
                        actions
                    }
                }
                if !graph["description"].str.isEmpty {
                    Text(graph["description"].str).lineSpacing(3).textSelection(.enabled)
                }
                if !entry["variants"].list.isEmpty {
                    Label(p.t("Choose a variant in the editor", "Выберите вариант в редакторе"),
                          systemImage: "exclamationmark.triangle").foregroundStyle(SlexInk.caution)
                }
                VStack(alignment: .leading, spacing: 12) {
                    HStack {
                        Text(multi ? p.t("Included workflows", "В наборе") : p.t("Steps", "Шаги"))
                        CountText(items.count).foregroundStyle(SlexInk.secondary)
                    }.font(SlexType.section)
                    if multi {
                        WorkflowSetHint()
                        ForEach(items.indices, id: \.self) { i in
                            let id = items[i].str
                            let member = p.catalog["workflows"][id]
                            let available = member["graph"]["kind"].str == "workflow" && member["variants"].list.isEmpty
                            Button { p.workflows.load(id, p) } label: {
                                WorkflowMember(id: id, entry: member, available: available)
                            }
                            .buttonStyle(SlexActionStyle(.row))
                            .disabled(!available || p.workflows.busy || p.workflows.dirty)
                        }
                    } else {
                        steps
                    }
                }
            }.padding(22).frame(maxWidth: .infinity, alignment: .leading)
        }.frame(minWidth: 350, maxWidth: .infinity)
    }

    private var heading: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(spacing: 7) {
                Label(multi ? p.t("Workflow set", "Набор сценариев") : p.t("Workflow", "Сценарий"),
                      systemImage: multi ? "square.stack.3d.up" : "point.3.connected.trianglepath.dotted")
                Text(command).font(SlexType.identifier).textSelection(.enabled)
            }.font(SlexType.detail).foregroundStyle(SlexInk.secondary)
            Text(entry["name"].str.isEmpty ? id : entry["name"].str).font(SlexType.title)
            if !entry["installed"].yes {
                Label(p.t("Command not installed", "Команда не установлена"), systemImage: "terminal")
                    .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
            }
        }
    }

    private var actions: some View {
        HStack(spacing: 10) {
            Button(p.t("Delete", "Удалить"), systemImage: "trash", role: .destructive, action: remove)
                .buttonStyle(SlexActionStyle(.destructive))
            Button(p.t("Edit", "Редактировать"), systemImage: "pencil", action: edit)
                .buttonStyle(SlexActionStyle(.prominent)).accessibilityIdentifier("workflow.edit")
        }.fixedSize()
    }

    private var steps: some View {
        VStack(spacing: 0) {
            ForEach(items.indices, id: \.self) { i in
                if i > 0 { SlexDivider().padding(.leading, 56) }
                let item = items[i]
                let phase = item["phase"].str
                HStack(spacing: 12) {
                    WorkflowGlyph(phase: phase)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(item["id"].str).font(SlexType.rowTitle)
                        if !item["outcome"].str.isEmpty {
                            Text(item["outcome"].str).font(SlexType.detail)
                                .foregroundStyle(SlexInk.secondary).lineLimit(2)
                        }
                    }
                    Spacer(minLength: 4)
                    Text(p.label(phase)).font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                }.padding(13)
            }
        }.background(.primary.opacity(0.045), in: SlexMetrics.formShape)
    }
}

/// A phase is identified by its glyph and label, with color confined to the glyph.
struct WorkflowGlyph: View {
    let phase: String
    var side: CGFloat = 32
    var active = false
    @Environment(\.slexMotion) private var motion

    private var symbol: String {
        switch phase {
        case "implement": "chevron.left.forwardslash.chevron.right"
        case "review": "checkmark.shield"
        case "workflow": "point.3.connected.trianglepath.dotted"
        default: "magnifyingglass"
        }
    }

    private var tone: Color {
        switch phase {
        case "implement": SlexInk.teal
        case "review": SlexInk.review
        default: .primary
        }
    }

    var body: some View {
        Image(systemName: symbol)
            .font(.system(size: side * 0.47, weight: .semibold)).foregroundStyle(tone)
            .symbolEffect(.bounce, options: .nonRepeating.speed(1.3), value: active)
            .symbolEffectsRemoved(!motion.enabled || !active)
            .frame(width: side, height: side)
            .background(tone.opacity(0.09), in: RoundedRectangle(cornerRadius: side * 0.32))
            .accessibilityHidden(true)
    }
}
