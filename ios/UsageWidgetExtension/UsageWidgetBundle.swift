import SwiftUI
import WidgetKit

struct UsagePlaceholderEntry: TimelineEntry {
    let date: Date
    let item: UsageItem
}

struct UsagePlaceholderProvider: TimelineProvider {
    func placeholder(in context: Context) -> UsagePlaceholderEntry {
        UsagePlaceholderEntry(date: Date(), item: sampleItem)
    }

    func getSnapshot(in context: Context, completion: @escaping (UsagePlaceholderEntry) -> Void) {
        completion(UsagePlaceholderEntry(date: Date(), item: sampleItem))
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<UsagePlaceholderEntry>) -> Void) {
        let entry = UsagePlaceholderEntry(date: Date(), item: sampleItem)
        let nextRefresh = Calendar.current.date(byAdding: .minute, value: 15, to: Date()) ?? Date()
        completion(Timeline(entries: [entry], policy: .after(nextRefresh)))
    }

    private var sampleItem: UsageItem {
        let def = UsageCatalog.allSlots[0]
        return UsageItem.placeholder(for: def)
    }
}

struct UsagePlaceholderWidgetView: View {
    let entry: UsagePlaceholderEntry

    var body: some View {
        VStack(spacing: 6) {
            ConcentricRingView(item: entry.item, size: 56)
            Text(entry.item.formattedUsedPct)
                .font(.caption.monospacedDigit())
                .foregroundStyle(.secondary)
        }
        .containerBackground(.fill.tertiary, for: .widget)
    }
}

struct UsagePlaceholderWidget: Widget {
    let kind: String = "UsagePlaceholderWidget"

    var body: some WidgetConfiguration {
        StaticConfiguration(kind: kind, provider: UsagePlaceholderProvider()) { entry in
            UsagePlaceholderWidgetView(entry: entry)
        }
        .configurationDisplayName("AI 用量")
        .description("实时查看 AI 模型用量与时间进度。")
        .supportedFamilies([.accessoryCircular, .systemSmall, .systemMedium, .systemLarge])
    }
}

@main
struct UsageWidgetBundle: WidgetBundle {
    var body: some Widget {
        UsagePlaceholderWidget()
    }
}
