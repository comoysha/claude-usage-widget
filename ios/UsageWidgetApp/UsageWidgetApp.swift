import Observation
import SwiftUI
import WidgetKit

@MainActor
@Observable
final class UsageAppViewModel {
    let store: UsageStore
    var snapshot: UsageSnapshot?
    var selectedIDs: [String]
    var lastFetchedAt: Date?
    var isLoading = false
    var isOfflineFallback = false
    var lastErrorMessage: String?
    var toastMessage: String?

    private var toastDismissTask: Task<Void, Never>?

    init(store: UsageStore = UsageStore()) {
        self.store = store
        self.snapshot = store.cachedSnapshot
        self.selectedIDs = store.selectedIDs
        self.lastFetchedAt = store.lastFetchedAt
    }

    var selectedItems: [UsageItem] {
        store.resolvedItems(for: selectedIDs, snapshot: snapshot)
    }

    var isCacheStale: Bool {
        store.isCacheStale(checkSelectedItems: true)
    }

    func item(for slotID: String) -> UsageItem? {
        snapshot?.item(for: slotID)
    }

    func refreshIfNeeded() async {
        if snapshot == nil || isCacheStale {
            await refresh()
        }
    }

    func refresh() async {
        guard !isLoading else { return }
        isLoading = true
        defer { isLoading = false }

        let client = UsageAPIClient(store: store)
        do {
            let fresh = try await client.fetchLatest()
            snapshot = fresh
            selectedIDs = store.selectedIDs
            lastFetchedAt = store.lastFetchedAt ?? Date()
            isOfflineFallback = false
            lastErrorMessage = nil
            WidgetCenter.shared.reloadAllTimelines()
        } catch {
            isOfflineFallback = true
            lastErrorMessage = error.localizedDescription
            snapshot = store.cachedSnapshot
            lastFetchedAt = store.lastFetchedAt
        }
    }

    @discardableResult
    func toggleSelection(for id: String) -> Bool {
        let updated = store.toggle(id: id)
        if updated {
            selectedIDs = store.selectedIDs
            WidgetCenter.shared.reloadAllTimelines()
        } else {
            showToast("至少保留 1 个对象")
        }
        return updated
    }

    func moveSelected(from source: IndexSet, to destination: Int) {
        var updated = selectedIDs
        updated.move(fromOffsets: source, toOffset: destination)
        if store.setSelected(updated) {
            selectedIDs = store.selectedIDs
            WidgetCenter.shared.reloadAllTimelines()
        }
    }

    func syncFromMac() {
        guard let snapshot else {
            showToast("请先刷新获取 Mac 启用状态")
            return
        }
        let synced = store.syncSelectionFromMac(snapshot)
        selectedIDs = synced
        WidgetCenter.shared.reloadAllTimelines()
        showToast("已同步 Mac 启用项（\(synced.count) 项）")
    }

    func selectAll() {
        if store.setSelected(UsageCatalog.allIDs) {
            selectedIDs = store.selectedIDs
            WidgetCenter.shared.reloadAllTimelines()
            showToast("已全选全部 \(selectedIDs.count) 个对象")
        }
    }

    func clearCache() {
        store.saveCachedSnapshot(nil, fetchedAt: nil)
        snapshot = nil
        lastFetchedAt = nil
        isOfflineFallback = false
        lastErrorMessage = nil
        WidgetCenter.shared.reloadAllTimelines()
        showToast("已清空本地缓存")
    }

    func updateEndpointURL(_ raw: String) -> Bool {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let url = URL(string: trimmed),
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              url.host != nil else {
            return false
        }
        store.endpointURL = url
        WidgetCenter.shared.reloadAllTimelines()
        return true
    }

    func resetEndpointURL() {
        store.resetEndpointURL()
        WidgetCenter.shared.reloadAllTimelines()
        showToast("已恢复默认接口地址")
    }

    func showToast(_ message: String) {
        toastDismissTask?.cancel()
        withAnimation(.easeInOut(duration: 0.2)) {
            toastMessage = message
        }
        toastDismissTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(2.2))
            guard !Task.isCancelled else { return }
            await MainActor.run {
                withAnimation(.easeInOut(duration: 0.2)) {
                    self?.toastMessage = nil
                }
            }
        }
    }
}

@main
struct UsageWidgetApp: App {
    @State private var viewModel = UsageAppViewModel()

    var body: some Scene {
        WindowGroup {
            ZStack(alignment: .bottom) {
                TabView {
                    DashboardView(viewModel: viewModel)
                        .tabItem {
                            Label("总览", systemImage: "gauge.with.dots.needle.bottom.50percent")
                        }

                    SelectionView(viewModel: viewModel)
                        .tabItem {
                            Label("展示项", systemImage: "checklist")
                        }

                    SettingsView(viewModel: viewModel)
                        .tabItem {
                            Label("设置", systemImage: "gearshape")
                        }
                }

                if let toast = viewModel.toastMessage {
                    Text(toast)
                        .font(.footnote.weight(.medium))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 14)
                        .padding(.vertical, 9)
                        .background(Color.black.opacity(0.82), in: Capsule())
                        .padding(.bottom, 64)
                        .transition(.move(edge: .bottom).combined(with: .opacity))
                        .allowsHitTesting(false)
                }
            }
        }
    }
}
