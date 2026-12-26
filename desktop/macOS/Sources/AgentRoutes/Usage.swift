import SwiftUI
import SlexUi

enum UsagePeriod: Int, CaseIterable {
    case today = 1, week = 7, month = 30, all = 0

    func arguments(now: Date = Date(), calendar: Calendar = .current) -> [String: Doc] {
        var args: [String: Doc] = ["details": .bool(true)]
        let start = calendar.startOfDay(for: now)
        if self != .all, let since = calendar.date(byAdding: .day, value: 1 - rawValue, to: start) {
            args["since"] = .number(Int(since.timeIntervalSince1970 * 1000))
            args["until"] = .number(Int(now.timeIntervalSince1970 * 1000) + 1)
        }
        return args
    }
}

enum UsageGroup: String, CaseIterable {
    case command, model, integration, workflow, step, participant, lead, provider, funding, workspace

    @MainActor func title(_ p: Panel) -> String {
        switch self {
        case .command: p.t("Commands", "Команды")
        case .model: p.t("Models", "Модели")
        case .integration: p.t("Integrations", "Интеграции")
        case .workflow: p.t("Workflows", "Сценарии")
        case .step: p.t("Steps", "Шаги")
        case .participant: p.t("Participants", "Участники")
        case .lead: p.t("Leads", "Ведущие")
        case .provider: p.t("Providers", "Провайдеры")
        case .funding: p.t("Funding", "Источники оплаты")
        case .workspace: p.t("Projects", "Проекты")
        }
    }
}

// Input/output and cache figures can overlap. Context size is a capacity.
// Never add these different measurements into a single token total.
struct UsageCounters: Equatable {
    let values: [String: Double]

    init(_ usage: Doc) {
        var fields = [String: Double]()
        for (key, value) in usage.fields {
            if key == "cache" {
                for (kind, count) in value.fields {
                    fields["cache." + kind] = count.nonnegativeNumber
                }
            } else {
                fields[key] = value.nonnegativeNumber
            }
        }
        values = fields
    }

    private func sum(_ keys: [String]) -> Double? {
        let numbers = keys.compactMap { values[$0] }
        return numbers.isEmpty ? nil : numbers.reduce(0, +)
    }

    var input: Double? { sum(["input", "input_tokens", "prompt_tokens"]) }
    var output: Double? { sum(["output", "output_tokens", "completion_tokens"]) }
    var extraKeys: [String] {
        values.keys.filter { !["input", "input_tokens", "prompt_tokens", "output", "output_tokens", "completion_tokens"].contains($0) }.sorted()
    }
}

private extension Doc {
    var nonnegativeNumber: Double? {
        switch self {
        case .number(let n) where n >= 0: Double(n)
        case .decimal(let n) where n.isFinite && n >= 0: n
        default: nil
        }
    }
}

struct UsageRow: Identifiable {
    let id: String
    let workers: Int
    let observed: Int
    let counters: UsageCounters

    init(_ row: Doc) {
        id = row["name"].str
        workers = row["workers"].int
        observed = row["observed_workers"].int
        counters = UsageCounters(row["usage"])
    }
}

struct UsageReport {
    let total: UsageRow
    let runs: Int
    let price: Double?
    let partialWorkers: Int
    let truncated: Bool
    let groups: [String: [UsageRow]]

    init(_ data: Doc) throws {
        guard case .number = data["runs"], case .number = data["workers"],
              case .number = data["observed_workers"],
              UsageGroup.allCases.allSatisfy({ group in
                  if case .array = data["breakdown"][group.rawValue] { return true }
                  return false
              }) else { throw Problem("Missing usage breakdown") }
        partialWorkers = data["partial_workers"].int
        total = UsageRow(data)
        runs = data["runs"].int
        price = data["estimated_api_usd"].nonnegativeNumber
        truncated = data["truncated"].yes
        groups = data["breakdown"].fields.mapValues { items in
            items.list.map(UsageRow.init).sorted { a, b in
                let l = a.counters.input ?? a.counters.output ?? -1
                let r = b.counters.input ?? b.counters.output ?? -1
                if l != r { return l > r }
                if a.workers != b.workers { return a.workers > b.workers }
                return a.id < b.id
            }
        }
    }
}

struct UsageView: View {
    @Environment(Panel.self) private var p
    @Environment(\.locale) private var locale
    @Environment(\.slexMotion) private var motion
    @State private var period: UsagePeriod = .all
    @State private var group: UsageGroup = .command
    @State private var refresh = 0
    @State private var loading = false
    @State private var error = ""
    @State private var report: UsageReport?
    @State private var expanded: String?
    @State private var updated: Date?

    private struct Request: Equatable {
        let period: UsagePeriod
        let refresh: Int
    }

    var body: some View {
        let request = p.tab == 4 ? Request(period: period, refresh: refresh) : nil
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                GlassSegments(p.t("Period", "Период"), choices: [
                    (.today, p.t("Today", "Сегодня")), (.week, p.t("7 days", "7 дней")),
                    (.month, p.t("30 days", "30 дней")), (.all, p.t("All time", "Всё время"))
                ], selection: $period).frame(width: 350)
                Spacer(minLength: 4)
                if loading {
                    ProgressView().controlSize(.small)
                } else if let updated, error.isEmpty {
                    Text(p.t("Updated ", "Обновлено ") + updated.formatted(.dateTime.hour().minute().locale(locale)))
                        .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                }
                Button { refresh += 1 } label: {
                    Label(p.t("Refresh", "Обновить"), systemImage: "arrow.clockwise")
                }.buttonStyle(SlexActionStyle(.icon)).disabled(loading)
                .help(p.t("Refresh usage", "Обновить расходы"))
            }.padding(.horizontal, 18).frame(height: 60)
            SlexDivider()
            Group {
                if !error.isEmpty {
                    ContentUnavailableView {
                        Label(p.t("Couldn’t load usage", "Не удалось загрузить расходы"), systemImage: "exclamationmark.triangle")
                    } description: { Text(error) } actions: {
                        Button(p.t("Retry", "Повторить")) { refresh += 1 }.buttonStyle(SlexActionStyle())
                    }
                } else if let report {
                    if report.total.workers == 0 {
                        ContentUnavailableView {
                            Label(p.t("No worker calls in this period", "За этот период нет вызовов исполнителей"),
                                  systemImage: "chart.bar.xaxis")
                        } description: {
                            if report.truncated { truncationWarning }
                        }
                    } else {
                        ScrollView {
                            VStack(alignment: .leading, spacing: 18) {
                                summary(report)
                                breakdown(report)
                            }.padding(18)
                        }.id(period)
                    }
                } else {
                    Color.clear
                }
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .onChange(of: group) { expanded = nil }
        .onChange(of: period) { expanded = nil; report = nil; p.usageRuns = 0 }
        .task(id: request) {
            guard let request else { return }
            loading = true
            error = ""
            do {
                let snapshot = try await Self.load(p.engine, period: request.period)
                try Task.checkCancellation()
                report = snapshot
                updated = Date()
                p.usageRuns = snapshot.runs
            } catch is CancellationError {
                return
            } catch {
                guard !Task.isCancelled else { return }
                self.error = p.message(error.localizedDescription)
                p.usageRuns = 0
            }
            loading = false
        }
    }

    nonisolated static func load(_ engine: PanelPipe, period: UsagePeriod) async throws -> UsageReport {
        let data = try await engine.usage(period.arguments())
        try Task.checkCancellation()
        return try UsageReport(data)
    }

    private func number(_ value: Double?) -> String {
        value?.formatted(.number.locale(locale)) ?? "—"
    }

    private func summary(_ snapshot: UsageReport) -> some View {
        let total = snapshot.total
        let price = snapshot.price?.formatted(.currency(code: "USD").precision(.fractionLength(2...6)).locale(locale))
        return VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                metric(p.t("Input tokens", "Входящие токены"), "arrow.down.left", SlexInk.teal, number(total.counters.input))
                metric(p.t("Output tokens", "Исходящие токены"), "arrow.up.right", SlexInk.review, number(total.counters.output))
                metric(p.t("Estimated API cost", "Стоимость API"), "dollarsign.circle", SlexInk.graphite,
                       price ?? p.t("Unavailable", "Нет данных"))
                    .help(p.t("Only estimates supplied by the engine are shown.",
                              "Стоимость появится, если движок передаст оценку."))
            }
            HStack(spacing: 6) {
                Image(systemName: "checkmark.circle").foregroundStyle(SlexInk.secondary)
                Text(p.t("Reported usage", "Счётчики получены для"))
                Text("\(total.observed)" + p.t(" of ", " из ") + "\(total.workers)").monospacedDigit().fontWeight(.semibold)
                Text(p.t("worker calls", "вызовов"))
                Spacer()
                Text(p.t("Runs", "Запуски") + " · \(snapshot.runs)")
            }.font(SlexType.detail)
            if !total.counters.extraKeys.isEmpty {
                counters(total.counters, keys: total.counters.extraKeys)
            }
            if snapshot.partialWorkers > 0 {
                Label(p.t("Partial reports", "Из них с неполными данными") + " · \(snapshot.partialWorkers)",
                      systemImage: "circle.lefthalf.filled").font(SlexType.detail).foregroundStyle(SlexInk.caution)
            }
            if snapshot.truncated { truncationWarning }
        }
    }

    private var truncationWarning: some View {
        Label(p.t("History or group limit reached. Some data is omitted.",
                  "Достигнут лимит истории или групп. Показаны неполные данные."),
              systemImage: "exclamationmark.triangle").font(SlexType.detail).foregroundStyle(SlexInk.caution)
    }

    private func metric(_ title: String, _ symbol: String, _ color: Color, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Image(systemName: symbol).foregroundStyle(color)
                Text(title).foregroundStyle(SlexInk.secondary)
            }.font(SlexType.section)
            Text(value).font(.system(size: 24, weight: .semibold, design: .rounded)).monospacedDigit()
                .contentTransition(.numericText()).animation(motion.settle, value: value)
        }
        .lineLimit(1).minimumScaleFactor(0.65)
        .padding(15).frame(maxWidth: .infinity, alignment: .leading)
        .background { SlexGlass(in: SlexMetrics.formShape, tint: color.opacity(0.04)) }
    }

    private func name(_ row: UsageRow) -> String {
        guard !row.id.isEmpty else { return p.t("Unspecified", "Не указано") }
        return group == .command ? "$" + row.id : row.id
    }

    private func breakdown(_ snapshot: UsageReport) -> some View {
        let query = p.query.trimmingCharacters(in: .whitespacesAndNewlines)
        let rows = (snapshot.groups[group.rawValue] ?? []).filter {
            query.isEmpty || name($0).localizedCaseInsensitiveContains(query)
        }
        return LazyVStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(p.t("Breakdown", "Детализация")).font(SlexType.title)
                Spacer()
                Menu {
                    Picker(p.t("Group by", "Группировка"), selection: $group) {
                        ForEach(UsageGroup.allCases, id: \.self) { dimension in
                            Text(dimension.title(p)).tag(dimension)
                        }
                    }.pickerStyle(.inline)
                } label: {
                    HStack(spacing: 8) {
                        Image(systemName: "square.stack.3d.up")
                        Text(group.title(p))
                        Image(systemName: "chevron.up.chevron.down").font(.caption2)
                    }
                }.menuStyle(.button).menuIndicator(.hidden)
                    .buttonStyle(SlexActionStyle()).controlSize(.small)
                    .accessibilityLabel(p.t("Group by", "Группировка"))
                    .accessibilityValue(group.title(p))
            }.padding(.bottom, 14)
            HStack(spacing: 18) {
                Text(group.title(p)).frame(maxWidth: .infinity, alignment: .leading)
                Text(p.t("Calls", "Вызовы")).frame(width: 60, alignment: .trailing)
                Text(p.t("Input", "Вход")).frame(width: 106, alignment: .trailing)
                Text(p.t("Output", "Выход")).frame(width: 106, alignment: .trailing)
            }.font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                .padding(.leading, 32).padding(.trailing, 12).padding(.bottom, 8)
            SlexDivider()
            if rows.isEmpty {
                Text(p.t("No matching groups", "Нет подходящих групп")).foregroundStyle(SlexInk.secondary).padding()
            }
            ForEach(rows) { row in
                rowView(row, total: snapshot.total)
                SlexDivider()
            }
        }
    }

    private func rowView(_ row: UsageRow, total: UsageRow) -> some View {
        let open = expanded == row.id
        return VStack(alignment: .leading, spacing: 0) {
            Button {
                withAnimation(motion.disclosure) { expanded = open ? nil : row.id }
            } label: {
                HStack(spacing: 18) {
                    HStack(spacing: 8) {
                        DisclosureMark(expanded: open)
                        Text(name(row)).lineLimit(1).truncationMode(.middle).help(name(row))
                    }.frame(maxWidth: .infinity, alignment: .leading)
                    Text(row.workers.formatted(.number.locale(locale))).frame(width: 60, alignment: .trailing)
                    amount(row.counters.input, total.counters.input, SlexInk.teal)
                    amount(row.counters.output, total.counters.output, SlexInk.review)
                }.font(SlexType.rowTitle).monospacedDigit().padding(.horizontal, 12).frame(height: 54)
            }.buttonStyle(SlexActionStyle(.row))
            if open {
                VStack(alignment: .leading, spacing: 8) {
                    Text(name(row)).font(SlexType.identifier).textSelection(.enabled)
                    Text(p.t("Calls with usage", "Вызовы с данными") + " · \(row.observed) / \(row.workers)")
                        .font(SlexType.detail).foregroundStyle(SlexInk.secondary)
                    HStack(spacing: 18) {
                        share(p.t("Share of input", "Доля входящих"), row.counters.input, total.counters.input)
                        share(p.t("Share of output", "Доля исходящих"), row.counters.output, total.counters.output)
                    }.font(SlexType.detail).monospacedDigit()
                    counters(row.counters, keys: row.counters.extraKeys)
                }.padding(.leading, 32).padding(.trailing, 12).padding(.bottom, 12)
                    .transition(motion.reveal)
            }
        }.background(SlexMetrics.rowShape.fill(.primary.opacity(open ? 0.045 : 0)))
    }

    @ViewBuilder private func share(_ label: String, _ value: Double?, _ total: Double?) -> some View {
        if let value, let total, total > 0 {
            Text(label + " · " + (value / total).formatted(.percent.precision(.fractionLength(1)).locale(locale)))
        }
    }

    private func amount(_ value: Double?, _ total: Double?, _ color: Color) -> some View {
        VStack(alignment: .trailing, spacing: 5) {
            Text(number(value)).lineLimit(1).minimumScaleFactor(0.6)
            GeometryReader { proxy in
                let share = min(1, (value ?? 0) / max(1, total ?? 0))
                Capsule().fill(color.opacity(0.12))
                    .overlay(alignment: .leading) {
                        Capsule().fill(color).frame(width: proxy.size.width * share).animation(motion.settle, value: share)
                    }
            }.frame(height: 4)
        }.frame(width: 106)
    }

    private func counters(_ counts: UsageCounters, keys: [String]) -> some View {
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 210), spacing: 16)], spacing: 8) {
            ForEach(keys, id: \.self) { key in
                HStack {
                    let label = counterTitle(key)
                    let duplicate = keys.contains { $0 != key && counterTitle($0) == label }
                    Text(duplicate ? label + " · " + key : label).foregroundStyle(SlexInk.secondary)
                    Spacer()
                    Text(number(counts.values[key])).monospacedDigit()
                }.font(SlexType.detail).help(key)
            }
        }
    }

    private func counterTitle(_ key: String) -> String {
        switch key {
        case "input_tokens", "input", "prompt_tokens": p.t("Input tokens", "Входящие токены")
        case "output_tokens", "output", "completion_tokens": p.t("Output tokens", "Исходящие токены")
        case "cache.read", "cached_input_tokens", "cache_read_input_tokens": p.t("Cache reads", "Чтение кэша")
        case "cache.write", "cache_creation_input_tokens": p.t("Cache writes", "Запись в кэш")
        case "reasoning", "reasoning_output_tokens", "reasoning_tokens": p.t("Reasoning", "Рассуждения")
        case "used": p.t("Context used · sum", "Занято в контексте · сумма")
        case "size": p.t("Context limit · sum", "Лимит контекста · сумма")
        case "total", "total_tokens": p.t("Reported total", "Итого по отчётам")
        default: key.replacingOccurrences(of: "_", with: " ").capitalized
        }
    }
}
