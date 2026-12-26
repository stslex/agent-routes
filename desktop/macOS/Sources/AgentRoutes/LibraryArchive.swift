import SwiftUI
import SlexUi

struct LibraryArchive: View {
    @Environment(Panel.self) private var p
    @Environment(\.dismiss) private var dismiss
    @ObservedObject var editor: EditorSession
    let restore: (Doc) -> Void
    @State private var records: [Doc]?
    @State private var failure = ""

    private var title: String {
        switch editor.group {
        case "routes": p.t("Deleted routes", "Архив маршрутов")
        case "targets": p.t("Deleted integrations", "Архив интеграций")
        default: p.t("Deleted workflows and sets", "Архив сценариев и наборов")
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                Label(title, systemImage: "archivebox").font(SlexType.title)
                Spacer()
                let close = p.t("Close", "Закрыть")
                Button(close, systemImage: "xmark") { dismiss() }
                    .buttonStyle(SlexActionStyle(.icon))
                    .keyboardShortcut(.cancelAction)
                    .help(close).accessibilityLabel(close)
            }.padding(20)
            SlexDivider()
            if !failure.isEmpty {
                ContentUnavailableView(p.t("Couldn’t open archive", "Не удалось открыть архив"),
                                       systemImage: "exclamationmark.triangle", description: Text(failure))
            } else if let records {
                if records.isEmpty {
                    ContentUnavailableView(p.t("Archive is empty", "Архив пуст"), systemImage: "archivebox",
                                           description: Text(p.t("Deleted items will appear here.",
                                                                 "Здесь появятся удалённые записи.")))
                } else {
                    if editor.dirty {
                        Label(p.t("Save or reset your edits before restoring.", "Перед восстановлением сохраните или сбросьте правки."),
                              systemImage: "pencil").foregroundStyle(SlexInk.caution).padding(.top, 14)
                    }
                    ScrollView {
                        LazyVStack(spacing: 0) {
                            ForEach(records.indices, id: \.self) { i in
                                if i > 0 { SlexDivider().padding(.leading, 48) }
                                row(records[i])
                            }
                        }.padding(.horizontal, 20)
                    }
                }
            } else {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .frame(width: 540, height: 394)
        .task {
            do {
                records = try await p.engine.send("archive", ["group": .string(editor.group)]).list
            } catch is CancellationError {
                return
            } catch {
                failure = p.message(error.localizedDescription)
            }
        }
    }

    private func row(_ item: Doc) -> some View {
        let key = item["key"].str
        let name = item["name"].str
        let kind = item["kind"].str
        let symbol = switch editor.group {
        case "routes": "person.2"
        case "targets": IntegrationKind(rawValue: kind)?.symbol ?? "puzzlepiece"
        default: kind == "multi" ? "square.stack.3d.up" : "point.3.connected.trianglepath.dotted"
        }
        let time = Date(timeIntervalSince1970: Double(item["deleted_at"].int) / 1000)
        let conflict = p.catalog[editor.group][key] != .null
        return HStack(spacing: 12) {
            StatusGlyph(symbol, tint: SlexInk.accent, size: 36)
            VStack(alignment: .leading, spacing: 4) {
                Text(name.isEmpty ? key : name).font(SlexType.rowTitle).lineLimit(1).truncationMode(.middle)
                HStack(spacing: 6) {
                    Text(key).font(SlexType.identifier).lineLimit(1).truncationMode(.middle)
                    Text("·")
                    Text(time, format: .dateTime.day().month().year().hour().minute().second()).fixedSize()
                }.font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                if conflict {
                    Text(p.t("Rename the active item with this ID first.", "Сначала измените ID действующей записи."))
                        .font(SlexType.detail).foregroundStyle(SlexInk.caution)
                }
            }.frame(maxWidth: .infinity, alignment: .leading)
            Button(p.t("Restore", "Восстановить"), systemImage: "arrow.uturn.backward") { restore(item) }
                .buttonStyle(SlexActionStyle()).fixedSize()
                .disabled(conflict || editor.dirty || editor.busy)
                .accessibilityIdentifier("archive.restore." + item["id"].str)
        }.padding(.vertical, 16)
    }
}
