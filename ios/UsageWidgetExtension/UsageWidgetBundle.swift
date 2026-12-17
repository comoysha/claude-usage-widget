import SwiftUI
import WidgetKit

struct UsageWidget: Widget {
    let kind: String = "UsageWidget"

    var body: some WidgetConfiguration {
        AppIntentConfiguration(
            kind: kind,
            intent: UsageWidgetConfigurationIntent.self,
            provider: UsageTimelineProvider()
        ) { entry in
            UsageWidgetEntryView(entry: entry)
        }
        .configurationDisplayName("AI 用量")
        .description("同心双环实时查看多模型用量与时间节奏，支持锁屏 1×1 与桌面 2×2 / 2×4 / 4×4。")
        .supportedFamilies([.accessoryCircular, .systemSmall, .systemMedium, .systemLarge])
        .contentMarginsDisabled()
    }
}

@main
struct UsageWidgetBundle: WidgetBundle {
    var body: some Widget {
        UsageWidget()
    }
}
