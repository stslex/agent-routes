import SwiftUI

struct RetryView: View {
    let worker: Worker
    @ObservedObject var store: Store
    @State private var showsPreview = false

    private var details: Details? { store.selection == worker.id ? store.details : nil }
    private var canShowPreview: Bool { worker.state == "failed" && !worker.live }
    private var retryReason: String {
        worker.live ? "Retry is unavailable while this worker is active." : "Only failed workers can be retried."
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let attempt = details?.attemptSummary, !attempt.isEmpty {
                Text(ui("Attempt details")).font(.headline).accessibilityAddTraits(.isHeader)
                summary(attempt)
            }
            if canShowPreview {
                Button(ui(showsPreview ? "Hide retry preview" : "Retry preview")) { showsPreview.toggle() }
                    .accessibilityHint(showsPreview ? Text(ui("Hides the eligibility and scope preview.")) :
                        Text(ui("Shows the eligibility and scope preview without starting a retry.")))
                if showsPreview {
                    Text(ui("Retry preview")).font(.headline).accessibilityAddTraits(.isHeader)
                    summary(details?.retrySummary.flatMap { $0.isEmpty ? nil : $0 } ??
                        "Retry eligibility could not be verified here.")
                }
            } else {
                DisclosureGroup(ui("Why is retry unavailable?")) {
                    summary(details?.retrySummary.flatMap { $0.isEmpty ? nil : $0 } ?? retryReason)
                }.foregroundStyle(.secondary)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .onChange(of: worker.id) { showsPreview = false }
    }

    private func summary(_ text: String) -> some View {
        Text(verbatim: uiMessage(text))
            .foregroundStyle(.secondary)
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
    }
}
