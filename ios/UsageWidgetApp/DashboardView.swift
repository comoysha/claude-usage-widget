import SwiftUI

struct DashboardView: View {
    @Bindable var viewModel: UsageAppViewModel

    var body: some View {
        NavigationStack {
            List {
                if let banner = statusBanner {
                    Section {
                        HStack(alignment: .top, spacing: 10) {
                            Image(systemName: banner.icon)
                                .foregroundStyle(banner.tint)
                                .font(.body.weight(.semibold))
                                .padding(.top, 1)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(banner.title)
                                    .font(.subheadline.weight(.semibold))
                                    .foregroundStyle(.primary)
                                Text(banner.subtitle)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                        .padding(.vertical, 2)
                    }
                }

                Section {
                    ForEach(viewModel.selectedItems) { item in
                        UsageDetailCardRow(item: item)
                            .listRowInsets(EdgeInsets(top: 10, leading: 16, bottom: 10, trailing: 16))
                    }
                } header: {
                    HStack {
                        Text("已订阅对象（\(viewModel.selectedItems.count)）")
                        Spacer()
                        if let updated = viewModel.snapshot?.generatedAt ?? viewModel.lastFetchedAt {
                            Text("更新于 \(DashboardDateFormatter.hhmm(updated))")
                                .font(.caption.monospacedDigit())
                                .textCase(nil)
                        }
                    }
                }
            }
            .listStyle(.insetGrouped)
            .navigationTitle("AI 模型用量")
            .refreshable {
                await viewModel.refresh()
            }
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        Task { await viewModel.refresh() }
                    } label: {
                        if viewModel.isLoading {
                            ProgressView()
                        } else {
                            Image(systemName: "arrow.clockwise")
                        }
                    }
                    .disabled(viewModel.isLoading)
                    .accessibilityLabel("手动刷新")
                }
            }
            .task {
                await viewModel.refreshIfNeeded()
            }
        }
    }

    private var statusBanner: (icon: String, tint: Color, title: String, subtitle: String)? {
        if viewModel.isOfflineFallback {
            let cacheText: String
            if let updated = viewModel.snapshot?.generatedAt ?? viewModel.lastFetchedAt {
                cacheText = "正在展示 \(DashboardDateFormatter.full(updated)) 的本地缓存"
            } else {
                cacheText = "当前无本地缓存，请检查 Tailscale 连接与接口地址"
            }
            let detail = viewModel.lastErrorMessage.map { "\(cacheText)（\($0)）" } ?? cacheText
            return ("wifi.exclamationmark", .orange, "离线/拉取失败，已回退缓存", detail)
        }

        if viewModel.snapshot == nil {
            return ("arrow.down.circle", .secondary, "尚未拉取数据", "下拉刷新或点击右上角按钮获取最新用量。")
        }

        if viewModel.isCacheStale {
            let updatedText = (viewModel.snapshot?.generatedAt ?? viewModel.lastFetchedAt)
                .map(DashboardDateFormatter.full) ?? "较早时间"
            return ("clock.badge.exclamationmark", .orange, "数据可能较旧", "上次同步于 \(updatedText)，下拉可刷新最新状态。")
        }

        return nil
    }
}

private struct UsageDetailCardRow: View {
    let item: UsageItem

    var body: some View {
        HStack(spacing: 14) {
            ConcentricRingView(item: item, size: 60)

            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 6) {
                    Text("\(item.vendorLabel) · \(item.windowLabel)")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.primary)
                        .lineLimit(1)

                    Spacer(minLength: 4)

                    PaceStatusBadge(item: item)
                }

                HStack(spacing: 12) {
                    Label {
                        Text("已用 \(item.formattedUsedPct)")
                            .monospacedDigit()
                    } icon: {
                        Circle()
                            .fill(item.resolvedPaceLevel.color)
                            .frame(width: 7, height: 7)
                    }
                    .font(.caption.weight(.medium))
                    .foregroundStyle(.primary)

                    Label {
                        Text("时间 \(item.formattedTimePct)")
                            .monospacedDigit()
                    } icon: {
                        Circle()
                            .fill(PaceLevel.unknown.color)
                            .frame(width: 7, height: 7)
                    }
                    .font(.caption)
                    .foregroundStyle(.secondary)
                }

                HStack(spacing: 8) {
                    if let resetsAt = item.resetsAt {
                        Text("重置 \(DashboardDateFormatter.resetTime(resetsAt))")
                            .monospacedDigit()
                    }
                    if let countdown = item.formattedCountdown {
                        Text("剩余 \(countdown)")
                            .monospacedDigit()
                            .foregroundStyle(.secondary)
                    } else if item.status != .ok {
                        Text(statusHint(for: item.status))
                            .foregroundStyle(.secondary)
                    }
                }
                .font(.caption2)
                .foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 2)
    }

    private func statusHint(for status: UsageItemStatus) -> String {
        switch status {
        case .ok:
            return ""
        case .noData:
            return "暂无数据"
        case .authFailed:
            return "Mac 侧登录态需更新"
        case .freePlan:
            return "当前为免费套餐"
        case .unknown:
            return "状态未知"
        }
    }
}

private struct PaceStatusBadge: View {
    let item: UsageItem

    private var label: String {
        switch item.resolvedPaceLevel {
        case .ok:
            return "节奏正常"
        case .ahead:
            return "略快"
        case .hot:
            return "过热"
        case .unknown:
            return "无数据"
        }
    }

    var body: some View {
        Text(label)
            .font(.caption2.weight(.semibold))
            .foregroundStyle(item.resolvedPaceLevel.color)
            .padding(.horizontal, 7)
            .padding(.vertical, 2.5)
            .background(item.resolvedPaceLevel.color.opacity(0.14), in: Capsule())
    }
}

private enum DashboardDateFormatter {
    static func hhmm(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "zh_CN")
        formatter.dateFormat = "HH:mm"
        return formatter.string(from: date)
    }

    static func full(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "zh_CN")
        formatter.dateFormat = "MM-dd HH:mm"
        return formatter.string(from: date)
    }

    static func resetTime(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "zh_CN")
        if Calendar.current.isDateInToday(date) {
            formatter.dateFormat = "HH:mm"
        } else {
            formatter.dateFormat = "MM-dd HH:mm"
        }
        return formatter.string(from: date)
    }
}
