import Foundation

/// Selection source mode shared between Widget configuration intents and unit tests.
public enum WidgetSelectionMode: String, Codable, Hashable, Sendable, CaseIterable {
    case followApp
    case custom
}

/// Pure, WidgetKit-independent entry payload used by `UsageTimelineProvider` and unit tests.
public struct WidgetEntryData: Equatable, Sendable {
    public let date: Date
    public let items: [UsageItem]
    public let updatedAt: Date?
    public let isOfflineFallback: Bool
    public let isStale: Bool
    public let hasCachedData: Bool
    public let isPlaceholder: Bool

    public init(
        date: Date,
        items: [UsageItem],
        updatedAt: Date?,
        isOfflineFallback: Bool,
        isStale: Bool,
        hasCachedData: Bool,
        isPlaceholder: Bool = false
    ) {
        self.date = date
        self.items = items
        self.updatedAt = updatedAt
        self.isOfflineFallback = isOfflineFallback
        self.isStale = isStale
        self.hasCachedData = hasCachedData
        self.isPlaceholder = isPlaceholder
    }
}

/// Pure resolver for widget target slot IDs, offline/empty-cache fallbacks, and preview snapshots.
public enum WidgetEntryResolver {
    /// Resolves which slot IDs a widget should display given its configuration mode and optional custom IDs.
    /// - `.followApp`: always follows `store.selectedIDs`.
    /// - `.custom`: uses deduplicated valid `customSlotIDs`; falls back to `store.selectedIDs` when empty.
    public static func resolveTargetIDs(
        mode: WidgetSelectionMode,
        customSlotIDs: [String],
        store: UsageStore
    ) -> [String] {
        switch mode {
        case .followApp:
            return store.selectedIDs
        case .custom:
            var seen = Set<String>()
            var validCustom: [String] = []
            for id in customSlotIDs where UsageCatalog.validIDSet.contains(id) {
                if seen.insert(id).inserted {
                    validCustom.append(id)
                }
            }
            return validCustom.isEmpty ? store.selectedIDs : validCustom
        }
    }

    /// Builds a complete `WidgetEntryData` with offline and empty-cache degradation guarantees.
    public static func buildEntry(
        date: Date = Date(),
        mode: WidgetSelectionMode,
        customSlotIDs: [String] = [],
        store: UsageStore,
        snapshot: UsageSnapshot? = nil,
        isOfflineFallback: Bool = false,
        isPlaceholder: Bool = false
    ) -> WidgetEntryData {
        let targetIDs = resolveTargetIDs(
            mode: mode,
            customSlotIDs: customSlotIDs,
            store: store
        )
        let activeSnapshot = snapshot ?? store.cachedSnapshot
        let hasCachedData = activeSnapshot != nil
        let items = store.resolvedItems(for: targetIDs, snapshot: activeSnapshot)
        let updatedAt = activeSnapshot?.generatedAt ?? store.lastFetchedAt

        let isStale: Bool
        if isPlaceholder {
            isStale = false
        } else if let activeSnapshot {
            isStale = isOfflineFallback || activeSnapshot.isStale(for: targetIDs, at: date)
        } else {
            isStale = true
        }

        return WidgetEntryData(
            date: date,
            items: items,
            updatedAt: updatedAt,
            isOfflineFallback: isOfflineFallback,
            isStale: isStale,
            hasCachedData: hasCachedData,
            isPlaceholder: isPlaceholder
        )
    }

    /// Realistic preview snapshot for Widget Gallery and placeholders.
    public static func samplePreviewSnapshot(now: Date = Date()) -> UsageSnapshot {
        let samples: [String: (used: Double, time: Double, remaining: Int, macEnabled: Bool)] = [
            "claude_5h": (39, 45, 3 * 3_600 + 45 * 60, true),
            "claude_7d": (28, 42, 4 * 86_400 + 2 * 3_600, true),
            "codex_5h": (62, 50, 2 * 3_600 + 30 * 60, true),
            "codex_7d": (48, 52, 3 * 86_400 + 9 * 3_600, true),
            "kimi_5h": (0, 18, 4 * 3_600 + 6 * 60, false),
            "kimi_30d": (72, 58, 12 * 86_400 + 14 * 3_600, true),
            "grok_7d": (15, 30, 4 * 86_400 + 21 * 3_600, false),
            "ag_gemini_5h": (88, 45, 2 * 3_600 + 45 * 60, true),
            "ag_gemini_7d": (35, 40, 4 * 86_400 + 5 * 3_600, true),
            "ag_claude_5h": (22, 35, 3 * 3_600 + 15 * 60, false),
            "ag_claude_7d": (54, 46, 3 * 86_400 + 18 * 3_600, false),
        ]

        let items = UsageCatalog.allSlots.map { slot -> UsageItem in
            let sample = samples[slot.id] ?? (35, 45, 3 * 3_600, false)
            return UsageItem(
                id: slot.id,
                code: slot.code,
                vendorKey: slot.vendorKey,
                vendorLabel: slot.vendorLabel,
                windowLabel: slot.windowLabel,
                macEnabled: sample.macEnabled,
                usedPct: sample.used,
                timePct: sample.time,
                paceLevel: PaceLevel.compute(usedPct: sample.used, timePct: sample.time),
                resetsAt: now.addingTimeInterval(TimeInterval(sample.remaining)),
                remainingSeconds: sample.remaining,
                updatedAt: now,
                stale: false,
                status: .ok
            )
        }

        return UsageSnapshot(
            schemaVersion: UsageSnapshot.supportedSchemaVersion,
            generatedAt: now,
            timezone: "Asia/Shanghai",
            staleAfterSeconds: UsageSnapshot.defaultStaleAfterSeconds,
            stale: false,
            items: items
        )
    }
}
