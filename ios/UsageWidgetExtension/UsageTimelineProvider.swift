import Foundation
import WidgetKit

struct UsageWidgetEntry: TimelineEntry {
    let date: Date
    let data: WidgetEntryData

    var items: [UsageItem] { data.items }
    var updatedAt: Date? { data.updatedAt }
    var isOfflineFallback: Bool { data.isOfflineFallback }
    var isStale: Bool { data.isStale }
    var hasCachedData: Bool { data.hasCachedData }
    var isPlaceholder: Bool { data.isPlaceholder }
}

struct UsageTimelineProvider: AppIntentTimelineProvider {
    typealias Entry = UsageWidgetEntry
    typealias Intent = UsageWidgetConfigurationIntent

    private let store: UsageStore

    init(store: UsageStore = UsageStore()) {
        self.store = store
    }

    func placeholder(in context: Context) -> UsageWidgetEntry {
        let now = Date()
        let sample = WidgetEntryResolver.samplePreviewSnapshot(now: now)
        let data = WidgetEntryResolver.buildEntry(
            date: now,
            mode: .followApp,
            customSlotIDs: [],
            store: store,
            snapshot: sample,
            isOfflineFallback: false,
            isPlaceholder: true
        )
        return UsageWidgetEntry(date: now, data: data)
    }

    func snapshot(for configuration: UsageWidgetConfigurationIntent, in context: Context) async -> UsageWidgetEntry {
        let now = Date()
        let cached = store.cachedSnapshot
        let snapshotToUse: UsageSnapshot?
        if let cached {
            snapshotToUse = cached
        } else if context.isPreview {
            snapshotToUse = WidgetEntryResolver.samplePreviewSnapshot(now: now)
        } else {
            snapshotToUse = nil
        }

        let data = WidgetEntryResolver.buildEntry(
            date: now,
            mode: configuration.displayMode.selectionMode,
            customSlotIDs: configuration.resolvedCustomSlotIDs,
            store: store,
            snapshot: snapshotToUse,
            isOfflineFallback: false,
            isPlaceholder: context.isPreview && cached == nil
        )
        return UsageWidgetEntry(date: now, data: data)
    }

    func timeline(for configuration: UsageWidgetConfigurationIntent, in context: Context) async -> Timeline<UsageWidgetEntry> {
        let now = Date()
        let client = UsageAPIClient(store: store)
        let mode = configuration.displayMode.selectionMode
        let customIDs = configuration.resolvedCustomSlotIDs

        let data: WidgetEntryData
        do {
            let fresh = try await client.fetchLatest(now: now)
            data = WidgetEntryResolver.buildEntry(
                date: now,
                mode: mode,
                customSlotIDs: customIDs,
                store: store,
                snapshot: fresh,
                isOfflineFallback: false
            )
        } catch {
            // Never show a blank/error screen: fall back to cached snapshot (or placeholder items if cache is empty).
            data = WidgetEntryResolver.buildEntry(
                date: now,
                mode: mode,
                customSlotIDs: customIDs,
                store: store,
                snapshot: store.cachedSnapshot,
                isOfflineFallback: true
            )
        }

        let entry = UsageWidgetEntry(date: now, data: data)
        let nextRefresh = Calendar.current.date(byAdding: .minute, value: 15, to: now)
            ?? now.addingTimeInterval(15 * 60)
        return Timeline(entries: [entry], policy: .after(nextRefresh))
    }
}
