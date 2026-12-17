import SwiftUI

@main
struct UsageWidgetApp: App {
    var body: some Scene {
        WindowGroup {
            ContentPlaceholderView()
        }
    }
}

private struct ContentPlaceholderView: View {
    private let previewSlots = Array(UsageCatalog.allSlots.prefix(4))

    var body: some View {
        NavigationStack {
            VStack(spacing: 20) {
                HStack(spacing: 16) {
                    ForEach(previewSlots) { slot in
                        VStack(spacing: 6) {
                            ConcentricRingView(
                                code: slot.code,
                                usedPct: 39,
                                timePct: 45,
                                paceLevel: .ok,
                                size: 56
                            )
                            Text("39%")
                                .font(.caption.monospacedDigit())
                                .foregroundStyle(.secondary)
                        }
                    }
                }
                Text("AI 用量小组件（Stage 1 底座）")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
            .padding()
            .navigationTitle("AI 用量")
        }
    }
}
