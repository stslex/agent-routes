import SwiftUI
import SlexUi

struct WorkflowSetHint: View {
    @Environment(Panel.self) var p

    var body: some View {
        Label {
            Text(p.t("The lead can switch between these workflows, resume an unfinished step, or run one again as results come in.",
                     "Ведущий выбирает сценарии по ходу работы. Получив результат, он может вернуться к незавершённому шагу или запустить сценарий ещё раз."))
                .lineSpacing(2).fixedSize(horizontal: false, vertical: true)
        } icon: {
            Image(systemName: "arrow.triangle.branch")
        }
        .font(SlexType.detail)
        .foregroundStyle(SlexInk.secondary)
    }
}

struct WorkflowSet: View {
    @Environment(Panel.self) var p
    @Environment(\.slexMotion) private var motion
    @ObservedObject var editor: EditorSession
    @Binding var members: Doc

    var body: some View {
        let catalog = p.catalog["workflows"]
        let allowed = editor.allowedWorkflows(in: catalog)
        let missing = editor.unavailableWorkflows(in: catalog)
        let selected = Set(members.list.map(\.str)).intersection(allowed).count
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 12) {
                WorkflowSetHint().padding(.bottom, 4)
                if !missing.isEmpty {
                    Label(p.t("Unavailable · click to remove", "Недоступны · нажмите, чтобы убрать"),
                          systemImage: "exclamationmark.triangle")
                        .foregroundStyle(SlexInk.caution).font(SlexType.section)
                    ForEach(missing, id: \.self) { id in
                        member(id, available: false)
                    }
                }
                if allowed.isEmpty {
                    ContentUnavailableView {
                        Label(p.t("No available workflows", "Нет доступных сценариев"),
                              systemImage: "square.stack.3d.up.slash")
                    } description: {
                        Text(p.t("Save a workflow before adding it to a set.",
                                 "Сохраните обычный сценарий, чтобы добавить его в набор."))
                    }
                } else {
                    HStack {
                        Text(p.t("Selected", "Выбрано"))
                        CountText(selected)
                        Text(p.t("of", "из") + " \(allowed.count)")
                    }.font(SlexType.section)
                    ForEach(allowed, id: \.self) { id in
                        member(id, available: true)
                    }
                    if selected == 0 {
                        Label(p.t("Select at least one workflow to use this command.",
                                  "Выберите хотя бы один сценарий для запуска команды."),
                              systemImage: "info.circle")
                            .font(SlexType.detail).foregroundStyle(SlexInk.caution)
                    }
                }
            }.padding(18)
        }
    }

    private func member(_ id: String, available: Bool) -> some View {
        let included = $members.includes(id)
        return Button {
            withAnimation(motion.settle) { included.wrappedValue = available && !included.wrappedValue }
        } label: {
            WorkflowMember(id: id, entry: p.catalog["workflows"][id],
                           available: available, selected: included.wrappedValue)
        }
        .buttonStyle(SlexActionStyle(.row))
        .accessibilityAddTraits(included.wrappedValue ? .isSelected : [])
        .accessibilityIdentifier("workflow.member." + id)
        .help(available && !included.wrappedValue ? p.t("Add to set", "Добавить в набор")
                                                  : p.t("Remove from set", "Убрать из набора"))
    }
}

/// The order preserves catalog discoverability. It never schedules a run.
struct WorkflowMember: View {
    @Environment(Panel.self) var p
    @Environment(\.slexMotion) private var motion
    let id: String
    let entry: Doc
    let available: Bool
    var selected: Bool?

    var body: some View {
        let graph = entry["graph"]
        let active = selected == true && available
        HStack(spacing: 12) {
            WorkflowGlyph(phase: "workflow", active: active)
            VStack(alignment: .leading, spacing: 5) {
                Text(entry["name"].str.isEmpty ? id : entry["name"].str).font(SlexType.rowTitle)
                if !graph["description"].str.isEmpty {
                    Text(graph["description"].str).font(SlexType.detail)
                        .foregroundStyle(SlexInk.secondary).fixedSize(horizontal: false, vertical: true)
                }
                HStack(spacing: 8) {
                    let alias = entry["conflict_name"].str
                    Text(alias.isEmpty ? "$" + id : "$" + alias + " · ID " + id)
                        .font(SlexType.identifier).lineLimit(1).truncationMode(.middle)
                    if available {
                        Text(p.t("Steps", "Шаги") + " · \(graph["nodes"].list.count)")
                    } else {
                        Text(p.t("Unavailable", "Недоступен")).foregroundStyle(SlexInk.caution)
                    }
                }.font(SlexType.detail).foregroundStyle(SlexInk.secondary)
            }
            Spacer(minLength: 0)
            if let selected {
                Image(systemName: !available ? "minus.circle" : selected ? "checkmark.circle.fill" : "circle")
                    .font(.system(size: 20, weight: .medium))
                    .foregroundStyle(available ? Color.primary.opacity(active ? 1 : 0.4) : SlexInk.caution)
                    .contentTransition(motion.enabled ? .symbolEffect(.replace) : .identity)
                    .accessibilityHidden(true)
            } else if available {
                Image(systemName: "chevron.right").foregroundStyle(SlexInk.secondary).accessibilityHidden(true)
            }
        }
        .padding(14).frame(maxWidth: .infinity, alignment: .leading)
        .background {
            if active { SlexSelection(in: SlexMetrics.rowShape) }
            else { SlexMetrics.rowShape.fill(.primary.opacity(0.03)) }
        }
        .overlay {
            SlexMetrics.rowShape.strokeBorder(.primary.opacity(active ? 0 : 0.08), lineWidth: 1)
        }
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }
}
