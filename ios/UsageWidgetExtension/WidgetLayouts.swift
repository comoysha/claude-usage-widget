import AppIntents
import SwiftUI
import WidgetKit

struct UsageWidgetEntryView: View {
    let entry: UsageWidgetEntry
    @Environment(\.widgetFamily) private var family
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        Group {
            switch family {
            case .accessoryCircular:
                AccessoryCircularWidgetView(entry: entry)
            case .systemSmall:
                SystemSmallWidgetView(entry: entry)
            case .systemMedium:
                SystemMediumWidgetView(entry: entry)
            case .systemLarge:
                SystemLargeWidgetView(entry: entry)
            default:
                SystemSmallWidgetView(entry: entry)
            }
        }
        .containerBackground(for: .widget) {
            if family == .accessoryCircular {
                Color.clear
            } else {
                colorScheme == .dark
                    ? Color(red: 28.0 / 255.0, green: 28.0 / 255.0, blue: 30.0 / 255.0)
                    : Color.white
            }
        }
    }
}

// MARK: - Lock Screen 1×1 (accessoryCircular, max 1)

private struct AccessoryCircularWidgetView: View {
    let entry: UsageWidgetEntry

    var body: some View {
        let plan = LayoutPolicy.plan(for: .accessoryCircular, items: entry.items)
        if let item = plan.visibleItems.first {
            ConcentricRingView(
                item: item,
                size: 50,
                outerLineWidth: 5.0,
                innerLineWidth: 3.0,
                ringGap: 2.4
            )
        } else {
            ConcentricRingView(
                code: "--",
                usedPct: nil,
                timePct: nil,
                paceLevel: .unknown,
                size: 50,
                outerLineWidth: 5.0,
                innerLineWidth: 3.0,
                ringGap: 2.4
            )
        }
    }
}

// MARK: - Home Screen 2×2 (systemSmall, max 4)

private struct SystemSmallWidgetView: View {
    let entry: UsageWidgetEntry

    var body: some View {
        let plan = LayoutPolicy.plan(for: .systemSmall, items: entry.items)

        ZStack(alignment: .topTrailing) {
            Group {
                switch plan.mode {
                case .singleHero:
                    if let item = plan.visibleItems.first {
                        singleHeroView(item: item)
                    } else {
                        emptyFallbackView
                    }
                default:
                    quadGridView(items: plan.visibleItems)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)

            topRightBadge(overflowCount: plan.overflowCount)
        }
        .padding(12)
    }

    private func singleHeroView(item: UsageItem) -> some View {
        VStack(spacing: 6) {
            ConcentricRingView(
                item: item,
                size: 78,
                outerLineWidth: 7.5,
                innerLineWidth: 4.5,
                ringGap: 3.6
            )

            Text("用 \(item.formattedUsedPct)")
                .font(.system(size: 14, weight: .bold, design: .rounded))
                .monospacedDigit()
                .foregroundStyle(item.resolvedPaceLevel.color)
                .lineLimit(1)

            Text(timeAndCountdownLabel(for: item))
                .font(.system(size: 10.5, weight: .medium, design: .rounded))
                .monospacedDigit()
                .foregroundStyle(.secondary)
                .lineLimit(1)
                .minimumScaleFactor(0.75)
        }
    }

    private func quadGridView(items: [UsageItem]) -> some View {
        let rows = items.chunked(into: 2)
        return VStack(spacing: 8) {
            ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                HStack(spacing: 12) {
                    ForEach(row) { item in
                        VStack(spacing: 2.5) {
                            ConcentricRingView(
                                item: item,
                                size: 46,
                                outerLineWidth: 4.4,
                                innerLineWidth: 2.8,
                                ringGap: 2.2
                            )
                            Text(item.formattedUsedPct)
                                .font(.system(size: 11, weight: .bold, design: .rounded))
                                .monospacedDigit()
                                .foregroundStyle(.primary)
                                .lineLimit(1)
                        }
                        .frame(maxWidth: .infinity)
                    }
                    if row.count == 1 {
                        Spacer(minLength: 0)
                            .frame(maxWidth: .infinity)
                    }
                }
            }
        }
    }

    @ViewBuilder
    private func topRightBadge(overflowCount: Int) -> some View {
        if overflowCount > 0 {
            OverflowCapsule(count: overflowCount)
        } else if entry.isOfflineFallback || entry.isStale {
            StaleIndicatorDot(isOffline: entry.isOfflineFallback)
        }
    }
}

// MARK: - Home Screen 2×4 (systemMedium, max 8)

private struct SystemMediumWidgetView: View {
    let entry: UsageWidgetEntry

    var body: some View {
        let plan = LayoutPolicy.plan(for: .systemMedium, items: entry.items)

        ZStack(alignment: .topTrailing) {
            Group {
                if plan.visibleItems.isEmpty {
                    emptyFallbackView
                } else if plan.mode == .singleRow {
                    singleRowView(items: plan.visibleItems)
                } else {
                    eightGridView(items: plan.visibleItems)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)

            if plan.hasOverflow {
                OverflowCapsule(count: plan.overflowCount)
            } else if entry.isOfflineFallback || entry.isStale {
                StaleStatusPill(entry: entry, compact: true)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
    }

    private func singleRowView(items: [UsageItem]) -> some View {
        HStack(spacing: 12) {
            ForEach(items) { item in
                VStack(spacing: 4) {
                    ConcentricRingView(
                        item: item,
                        size: 60,
                        outerLineWidth: 5.8,
                        innerLineWidth: 3.6,
                        ringGap: 2.8
                    )
                    Text(item.formattedUsedPct)
                        .font(.system(size: 13, weight: .bold, design: .rounded))
                        .monospacedDigit()
                        .foregroundStyle(.primary)
                        .lineLimit(1)
                    Text("时\(item.formattedTimePct)")
                        .font(.system(size: 10, weight: .medium, design: .rounded))
                        .monospacedDigit()
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                }
                .frame(maxWidth: .infinity)
            }
        }
    }

    private func eightGridView(items: [UsageItem]) -> some View {
        let rows = items.chunked(into: 4)
        return VStack(spacing: 8) {
            ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                HStack(spacing: 10) {
                    ForEach(row) { item in
                        VStack(spacing: 2) {
                            ConcentricRingView(
                                item: item,
                                size: 46,
                                outerLineWidth: 4.3,
                                innerLineWidth: 2.7,
                                ringGap: 2.1
                            )
                            Text(item.formattedUsedPct)
                                .font(.system(size: 11, weight: .bold, design: .rounded))
                                .monospacedDigit()
                                .foregroundStyle(.primary)
                                .lineLimit(1)
                        }
                        .frame(maxWidth: .infinity)
                    }
                    if row.count < 4 {
                        ForEach(0..<(4 - row.count), id: \.self) { _ in
                            Spacer(minLength: 0)
                                .frame(maxWidth: .infinity)
                        }
                    }
                }
            }
        }
    }
}

// MARK: - Home Screen 4×4 (systemLarge, max 12)

private struct SystemLargeWidgetView: View {
    let entry: UsageWidgetEntry

    var body: some View {
        let plan = LayoutPolicy.plan(for: .systemLarge, items: entry.items)

        VStack(spacing: 10) {
            headerBar(overflowCount: plan.overflowCount)

            if plan.visibleItems.isEmpty {
                emptyFallbackView
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if plan.mode == .spaciousGrid {
                spaciousGridView(items: plan.visibleItems, columns: plan.columns)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                denseGridView(items: plan.visibleItems)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 12)
    }

    private func headerBar(overflowCount: Int) -> some View {
        HStack(spacing: 8) {
            Text("AI 模型用量")
                .font(.system(size: 14, weight: .semibold, design: .rounded))
                .foregroundStyle(.primary)
                .lineLimit(1)

            if entry.isOfflineFallback || entry.isStale || !entry.hasCachedData {
                StaleStatusPill(entry: entry, compact: false)
            } else if let updatedAt = entry.updatedAt {
                Text("更新于 \(WidgetTimeFormatter.hhmm(updatedAt))")
                    .font(.system(size: 11, weight: .medium, design: .rounded))
                    .monospacedDigit()
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }

            Spacer(minLength: 4)

            if overflowCount > 0 {
                OverflowCapsule(count: overflowCount)
            }

            Button(intent: RefreshUsageIntent()) {
                Image(systemName: "arrow.clockwise")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(.secondary)
                    .frame(width: 24, height: 24)
                    .background(Color.primary.opacity(0.08), in: Circle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("刷新用量")
        }
    }

    private func spaciousGridView(items: [UsageItem], columns: Int) -> some View {
        let colCount = max(1, min(3, columns))
        let rows = items.chunked(into: colCount)
        return VStack(spacing: 16) {
            ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                HStack(spacing: 12) {
                    ForEach(row) { item in
                        VStack(spacing: 4) {
                            ConcentricRingView(
                                item: item,
                                size: 68,
                                outerLineWidth: 6.4,
                                innerLineWidth: 4.0,
                                ringGap: 3.2
                            )
                            Text(item.formattedUsedPct)
                                .font(.system(size: 14, weight: .bold, design: .rounded))
                                .monospacedDigit()
                                .foregroundStyle(.primary)
                                .lineLimit(1)
                            Text(compactTimeAndCountdownLabel(for: item))
                                .font(.system(size: 10.5, weight: .medium, design: .rounded))
                                .monospacedDigit()
                                .foregroundStyle(.secondary)
                                .lineLimit(1)
                                .minimumScaleFactor(0.75)
                        }
                        .frame(maxWidth: .infinity)
                    }
                    if row.count < colCount {
                        ForEach(0..<(colCount - row.count), id: \.self) { _ in
                            Spacer(minLength: 0)
                                .frame(maxWidth: .infinity)
                        }
                    }
                }
            }
        }
    }

    private func denseGridView(items: [UsageItem]) -> some View {
        let rows = items.chunked(into: 4)
        return VStack(spacing: 10) {
            ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                HStack(spacing: 8) {
                    ForEach(row) { item in
                        VStack(spacing: 2.5) {
                            ConcentricRingView(
                                item: item,
                                size: 52,
                                outerLineWidth: 4.8,
                                innerLineWidth: 3.0,
                                ringGap: 2.3
                            )
                            Text(item.formattedUsedPct)
                                .font(.system(size: 12, weight: .bold, design: .rounded))
                                .monospacedDigit()
                                .foregroundStyle(.primary)
                                .lineLimit(1)
                            Text(compactTimeAndCountdownLabel(for: item))
                                .font(.system(size: 9.5, weight: .medium, design: .rounded))
                                .monospacedDigit()
                                .foregroundStyle(.secondary)
                                .lineLimit(1)
                                .minimumScaleFactor(0.72)
                        }
                        .frame(maxWidth: .infinity)
                    }
                    if row.count < 4 {
                        ForEach(0..<(4 - row.count), id: \.self) { _ in
                            Spacer(minLength: 0)
                                .frame(maxWidth: .infinity)
                        }
                    }
                }
            }
        }
    }
}

// MARK: - Shared Widget Helpers & Subviews

private var emptyFallbackView: some View {
    VStack(spacing: 6) {
        Image(systemName: "icloud.slash")
            .font(.system(size: 20))
            .foregroundStyle(.secondary)
        Text("等待同步数据")
            .font(.caption)
            .foregroundStyle(.secondary)
    }
}

private func timeAndCountdownLabel(for item: UsageItem) -> String {
    if let countdown = item.formattedCountdown {
        return "时 \(item.formattedTimePct) · \(countdown)"
    }
    return "时 \(item.formattedTimePct)"
}

private func compactTimeAndCountdownLabel(for item: UsageItem) -> String {
    if let countdown = item.formattedCountdown {
        return "时\(item.formattedTimePct) · \(countdown)"
    }
    return "时\(item.formattedTimePct)"
}

private struct OverflowCapsule: View {
    let count: Int

    var body: some View {
        Text("+\(count)")
            .font(.system(size: 9.5, weight: .semibold, design: .rounded))
            .monospacedDigit()
            .foregroundStyle(.secondary)
            .padding(.horizontal, 5)
            .padding(.vertical, 2)
            .background(Color.primary.opacity(0.08), in: Capsule())
    }
}

private struct StaleIndicatorDot: View {
    let isOffline: Bool

    var body: some View {
        Circle()
            .fill(isOffline ? Color.orange.opacity(0.85) : Color.secondary.opacity(0.6))
            .frame(width: 6, height: 6)
            .accessibilityLabel(isOffline ? "离线缓存" : "数据可能较旧")
    }
}

private struct StaleStatusPill: View {
    let entry: UsageWidgetEntry
    let compact: Bool

    private var label: String {
        if !entry.hasCachedData {
            return compact ? "无缓存" : "暂无缓存"
        }
        if let updatedAt = entry.updatedAt {
            let time = WidgetTimeFormatter.hhmm(updatedAt)
            if entry.isOfflineFallback {
                return compact ? "缓存 \(time)" : "离线缓存 \(time)"
            }
            return "旧数据 \(time)"
        }
        return entry.isOfflineFallback ? "离线缓存" : "旧数据"
    }

    var body: some View {
        Text(label)
            .font(.system(size: 9.5, weight: .medium, design: .rounded))
            .monospacedDigit()
            .foregroundStyle(.secondary)
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(Color.primary.opacity(0.08), in: Capsule())
            .lineLimit(1)
    }
}

private enum WidgetTimeFormatter {
    static func hhmm(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "zh_CN")
        formatter.dateFormat = "HH:mm"
        return formatter.string(from: date)
    }
}

private extension Array {
    func chunked(into size: Int) -> [[Element]] {
        guard size > 0 else { return [self] }
        var chunks: [[Element]] = []
        chunks.reserveCapacity((count + size - 1) / size)
        var index = 0
        while index < count {
            let end = Swift.min(index + size, count)
            chunks.append(Array(self[index..<end]))
            index = end
        }
        return chunks
    }
}
