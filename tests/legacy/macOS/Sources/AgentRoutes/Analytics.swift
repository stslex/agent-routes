import SwiftUI

struct AnalyticsReport: Decodable {
    struct Section: Decodable {
        struct Row: Decodable {
            let label, detail: String
        }

        let title: String
        let rows: [Row]
    }

    let overview: String
    let sections: [Section]
}

struct Analytics: View {
    let engine: Engine
    @Environment(\.dismiss) private var dismiss
    @State private var refreshID = 0
    @State private var report: AnalyticsReport?
    @State private var issue: String?

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    Text(ui("Analytics")).font(.title2.bold())
                    Text(ui("All recorded history · Worker usage, duration and review quality"))
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Button(ui("Refresh"), systemImage: "arrow.clockwise") {
                    report = nil
                    issue = nil
                    refreshID += 1
                }
                .disabled(report == nil && issue == nil)
            }.padding(20)
            Divider()
            content.frame(maxWidth: .infinity, maxHeight: .infinity)
            Divider()
            HStack {
                Spacer()
                Button(ui("Close")) { dismiss() }.keyboardShortcut(.cancelAction)
            }.padding(20)
        }
        .frame(width: 640, height: 520)
        .task(id: refreshID) { await load() }
    }

    @ViewBuilder private var content: some View {
        if let issue {
            ContentUnavailableView {
                Label(ui("Analytics unavailable"), systemImage: "exclamationmark.triangle")
            } description: {
                plain(issue)
            }
            .padding(20)
        } else if let report {
            if report.overview.isEmpty && report.sections.isEmpty {
                ContentUnavailableView(ui("No analytics recorded"), systemImage: "chart.bar.xaxis")
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 18) {
                        if !report.overview.isEmpty {
                            VStack(alignment: .leading, spacing: 6) {
                                Text(ui("Overview")).font(.headline).accessibilityAddTraits(.isHeader)
                                plain(report.overview)
                            }
                        }
                        ForEach(report.sections.indices, id: \.self) { index in
                            section(report.sections[index])
                        }
                    }.padding(20)
                }
            }
        } else {
            ProgressView(ui("Loading analytics…")).controlSize(.small)
        }
    }

    private func section(_ section: AnalyticsReport.Section) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            plain(section.title).font(.headline).accessibilityAddTraits(.isHeader)
            if section.rows.isEmpty {
                Text(ui("No data recorded.")).foregroundStyle(.secondary)
            }
            ForEach(section.rows.indices, id: \.self) { index in
                let row = section.rows[index]
                if index > 0 { Divider() }
                VStack(alignment: .leading, spacing: 4) {
                    plain(row.label).font(.body.weight(.semibold))
                    plain(row.detail).font(.callout).foregroundStyle(.secondary)
                }
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 12))
    }

    private func plain(_ value: String) -> some View {
        Text(verbatim: value).fixedSize(horizontal: false, vertical: true)
            .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
    }

    @MainActor private func load() async {
        guard !Task.isCancelled else { return }
        do {
            let value: AnalyticsReport = try await engine.call("analytics")
            try Task.checkCancellation()
            report = value
        } catch {
            guard !Task.isCancelled else { return }
            issue = error is DecodingError ? "The local engine returned an incomplete or unsupported analytics response."
                                           : error.localizedDescription
        }
    }
}
