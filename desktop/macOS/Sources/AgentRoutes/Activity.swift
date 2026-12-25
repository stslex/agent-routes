import SwiftUI
import RyokuDesign

extension Panel {
    func label(_ state:String)->String {
        let translations = ["running":"В работе","queued":"В очереди","completed":"Готово","accepted":"Принято","failed":"Ошибка","cancelled":"Отменено","interrupted":"Прервано","cancelling":"Отмена","rejected":"Отклонено","implement":"Реализация","investigate":"Исследование","review":"Проверка"]
        return t(state,translations[state] ?? state)
    }
}
struct Activity: View {
    @EnvironmentObject var p: Panel
    @State private var selected: String?
    @State private var lead = ""
    @State private var status = ""
    @State private var events: [Doc] = []

    var groups: [[Doc]] {
        var seen = Set<String>()
        let rows = Dictionary(grouping: p.rows) { $0["invocation_id"].str }
        return p.rows.compactMap { row -> [Doc]? in
            let id = row["invocation_id"].str
            guard seen.insert(id).inserted, let group = rows[id],
                  lead.isEmpty || row["host"].str == lead,
                  status.isEmpty || group.contains(where: { $0["state"].str == status }),
                  p.query.isEmpty || group.contains(where: { $0.formatted.localizedCaseInsensitiveContains(p.query) })
            else { return nil }
            return group
        }
    }
    func filter(_ field: String, _ title: String, _ value: Binding<String>) -> some View {
        Picker(title, selection: value) {
            Text(title).tag("")
            ForEach(Set(p.rows.map { $0[field].str }).sorted().filter { !$0.isEmpty }, id: \.self) { Text(field=="state" ? p.label($0) : $0).tag($0) }
        }.labelsHidden()
    }
    func title(_ r: Doc) -> String { "$" + r["command_id"].str + "   " + r["title"].str }
    var body: some View {
        let data = groups
        HSplitView {
            VStack {
                HStack {
                    filter("host", p.t("All leads","Ведущий"), $lead)
                    filter("state", p.t("All states","Статус"), $status)
                }.padding(.horizontal)
                List(selection: $selected) {
                    ForEach(data, id: \.firstID) { group in
                        let r = group[0]
                        VStack(alignment: .leading, spacing: 5) {
                            Text(title(r)).bold().lineLimit(1)
                            Text(r["workspace"].str).lineLimit(1).truncationMode(.middle).foregroundStyle(RyokuInk.secondary)
                            HStack {
                                Text(r["host"].str).foregroundStyle(RyokuInk.accent)
                                Spacer()
                                Text(p.label(r["state"].str))
                            }
                        }.padding(.vertical, 6).tag(group.firstID)
                    }
                }
                Button(p.t("Usage","Расходы")) { p.send("analytics") }
            }.padding(.vertical).frame(minWidth: 250, idealWidth: 340)
            if let group = data.first(where: { $0.firstID == selected }) ?? data.first {
                details(group)
            } else {
                ContentUnavailableView(p.t("Start a command in chat","Запустите команду в чате"), systemImage: "waveform")
            }
        }
    }
    func details(_ group: [Doc]) -> some View {
        let row = group[0]
        return ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Text(title(row)).font(.title2.bold())
                Text(row["workspace"].str).foregroundStyle(RyokuInk.secondary)
                Label([p.t("Lead","Ведущий"),row["host"].str,row["lead_model"].str].joined(separator: "   ·   "), systemImage: "person.crop.circle")
                    .foregroundStyle(RyokuInk.accent).bold().padding().frame(maxWidth: .infinity, alignment: .leading)
                    .background(RyokuInk.accent.opacity(0.1), in: RoundedRectangle(cornerRadius: 12))
                ForEach(group, id: \.runID) { run in
                    HStack {
                        Text([run["workflow"].str,run["step"].str,p.label(run["phase"].str),"#\(run["attempt"].int)"].filter { !$0.isEmpty }.joined(separator:"   ·   ")).bold()
                        Spacer()
                        Button(p.t("Log","Журнал")) { p.send("events", ["run_id": run["run_id"]]) }
                    }
                    let jobs = run["workers"].list
                    ProgressView(value:Double(jobs.filter { $0["state"].str == "completed" }.count), total:Double(max(1,jobs.count)))
                    ForEach(run["workers"].list.indices, id: \.self) { i in worker(run, i) }
                }
                if !events.isEmpty { Text(p.t("Latest events","Последние события")).bold() }
                ForEach(events.indices, id: \.self) { i in
                    Text(events[i]["data"]["message"].str + "  " + events[i]["data"]["state"].str).foregroundStyle(RyokuInk.secondary)
                }
            }.padding(22)
        }.frame(minWidth: 380, maxWidth: .infinity)
        .task(id: row) {
            guard !row["legacy"].yes else { events = []; return }
            await p.call("journal", ["run_id":row["run_id"]]) { reply in
                if !Task.isCancelled { events = Array(reply["events"].list.suffix(6).reversed()) }
            }
        }
    }
    func worker(_ run: Doc, _ i: Int) -> some View {
        let w = run["workers"][i], dest = w["recipient"]
        let args: [String: Doc] = ["run_id":run["run_id"], "worker":.number(i+1)]
        return HStack {
            VStack(alignment: .leading) {
                Text([w["name"].str,dest["model"].str,dest["effort"].str].joined(separator:" · ")).bold()
                Text([dest["provider"].str,dest["profile"].str,dest["funding"].str,String(w["participant_id"].str.prefix(8))]
                    .filter { !$0.isEmpty }.joined(separator:" · ")).foregroundStyle(RyokuInk.secondary)
            }
            Spacer()
            Text(p.label(w["state"].str))
            if ["running","queued"].contains(w["state"].str) { Button(p.t("Stop","Стоп")) { p.send("stop",args) } }
            if !w["lead"].yes && w["state"].str == "completed" { Button(p.t("Result","Результат")) { p.send("inspect",args) } }
        }.padding().background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 12))
    }
}
extension Array where Element == Doc { var firstID: String { first?["invocation_id"].str ?? "" } }
extension Doc { var runID: String { self["run_id"].str } }

struct Preferences: View {
    @EnvironmentObject var p: Panel
    @EnvironmentObject var updates: Updates
    var body: some View {
        Form {
            Section(p.t("Appearance","Оформление")) {
                Picker(p.t("Theme","Тема"), selection: $p.theme) {
                    Text(p.t("System","Системная")).tag("system")
                    Text(p.t("Light","Светлая")).tag("light")
                    Text(p.t("Dark","Тёмная")).tag("dark")
                }
                Picker(p.t("Language","Язык"), selection: $p.language) {
                    Text(p.t("System","Системный")).tag("system")
                    Text("Русский").tag("ru")
                    Text("English").tag("en")
                }
                Toggle(p.t("Menu bar","Строка меню"), isOn: Binding(get: { p.catalog["tray"].yes },
                    set: { p.send("preferences", ["tray":.bool($0), "revision":p.revision]) }))
                Stepper(p.t("Timeout in minutes","Таймаут в минутах") + " · \(p.catalog["timeout_minutes"].int)",
                        value: Binding(get: { max(1,p.catalog["timeout_minutes"].int) },
                                       set: { p.send("preferences", ["timeout_minutes":.number($0), "revision":p.revision]) }), in: 1...180)
            }
            Section(p.t("MCP clients","Клиенты MCP")) {
                ForEach(p.hosts.indices, id: \.self) { i in
                    let row = p.hosts[i]
                    LabeledContent(row["host"].str) {
                        if row["reason"].str == "shared_servers" {
                            Text(p.t("Import ~/.agents/mcp.json in ZCode first", "Сначала импортируйте ~/.agents/mcp.json в ZCode"))
                        } else {
                            Text(row["path"].str).lineLimit(1).truncationMode(.middle)
                        }
                        Button(row["state"].str == "available" ? p.t("Connect","Подключить") : row["state"].str == "outdated" ? p.t("Update","Обновить") : row["state"].str) {
                            p.send("install",["host":row["host"]])
                        }.disabled(!["available","outdated"].contains(row["state"].str))
                    }
                }
                Text("agent-routes mcp").font(.body.monospaced()).textSelection(.enabled)
                Button(p.t("Refresh commands","Обновить команды")) { p.send("sync") }
                ForEach(p.catalog["notices"].list.indices, id: \.self) { i in Text(p.catalog["notices"][i].str) }
            }
            Section(p.t("Updates","Обновления")) {
                Toggle(p.t("Check automatically","Проверять автоматически"),isOn:$updates.automatic)
                HStack {
                    Button(p.t("Check now","Проверить")) { updates.check() }.disabled(updates.busy)
                    Text(updates.status)
                    if let release = updates.available {
                        Button(p.t("Install","Установить")) { updates.install(release) }.disabled(updates.busy || p.active > 0)
                    }
                }
            }
        }.formStyle(.grouped)
    }
}
