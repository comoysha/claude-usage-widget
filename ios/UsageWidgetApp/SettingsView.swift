import SwiftUI

struct SettingsView: View {
    @Bindable var viewModel: UsageAppViewModel

    @State private var urlDraft: String = ""
    @State private var isTestingConnection = false
    @State private var connectionResult: ConnectionTestResult?
    @State private var showClearCacheConfirm = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField(
                        "https://mac-mini-m4.tail17276e.ts.net/usage?format=json",
                        text: $urlDraft
                    )
                    .keyboardType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .font(.footnote.monospaced())

                    HStack(spacing: 12) {
                        Button("保存地址") {
                            if viewModel.updateEndpointURL(urlDraft) {
                                viewModel.showToast("已保存接口地址")
                            } else {
                                viewModel.showToast("请输入有效的 http(s) 地址")
                            }
                        }
                        .buttonStyle(.borderedProminent)

                        Button("恢复默认") {
                            viewModel.resetEndpointURL()
                            urlDraft = viewModel.store.endpointURL.absoluteString
                            connectionResult = nil
                        }
                        .buttonStyle(.bordered)
                    }

                    Button {
                        Task { await testConnection() }
                    } label: {
                        HStack {
                            Label("测试连接", systemImage: "antenna.radiowaves.left.and.right")
                            Spacer()
                            if isTestingConnection {
                                ProgressView()
                            }
                        }
                    }
                    .disabled(isTestingConnection)

                    if let result = connectionResult {
                        HStack(alignment: .top, spacing: 8) {
                            Image(systemName: result.succeeded ? "checkmark.circle.fill" : "xmark.octagon.fill")
                                .foregroundStyle(result.succeeded ? .green : .red)
                            Text(result.message)
                                .font(.caption)
                                .foregroundStyle(result.succeeded ? Color.primary : Color.red)
                        }
                    }
                } header: {
                    Text("数据接口")
                } footer: {
                    Text("默认通过 Tailscale 访问 M4 提供的结构化 JSON 接口（schema_version: 1）。")
                }

                Section {
                    HStack {
                        Text("上次同步")
                        Spacer()
                        Text(lastSyncDescription)
                            .foregroundStyle(.secondary)
                            .monospacedDigit()
                    }

                    HStack {
                        Text("已缓存对象数")
                        Spacer()
                        Text("\(viewModel.snapshot?.items.count ?? 0) 项")
                            .foregroundStyle(.secondary)
                            .monospacedDigit()
                    }

                    Button(role: .destructive) {
                        showClearCacheConfirm = true
                    } label: {
                        Label("清空本地缓存", systemImage: "trash")
                    }
                } header: {
                    Text("本地缓存")
                }

                Section {
                    VStack(alignment: .leading, spacing: 8) {
                        guideStep(number: "1", text: "长按 iPhone 桌面空白处，点击左上角「编辑 → 添加小组件」。")
                        guideStep(number: "2", text: "搜索「AI 用量」，按需选择 2×2（最多 4 项）、2×4（最多 8 项）或 4×4（全量 11 项 + 顶部刷新按钮）。")
                        guideStep(number: "3", text: "锁屏界面同样可添加 1×1 圆形双环小组件，长按「编辑小组件」可将展示模式改为「自定义」，单独钉住常用指标（如 X5h）。")
                        guideStep(number: "4", text: "外环颜色代表用量相对时间进度的节奏：绿（正常）、橙（略快）、红（过热）；内环始终为灰色时间进度。")
                    }
                    .padding(.vertical, 4)
                } header: {
                    Text("小组件添加与使用说明")
                }
            }
            .navigationTitle("设置")
            .onAppear {
                if urlDraft.isEmpty {
                    urlDraft = viewModel.store.endpointURL.absoluteString
                }
            }
            .confirmationDialog(
                "确认清空本地缓存？",
                isPresented: $showClearCacheConfirm,
                titleVisibility: .visible
            ) {
                Button("清空缓存", role: .destructive) {
                    viewModel.clearCache()
                }
                Button("取消", role: .cancel) {}
            } message: {
                Text("不会清除你已勾选的展示对象与排序设置。")
            }
        }
    }

    private var lastSyncDescription: String {
        guard let date = viewModel.snapshot?.generatedAt ?? viewModel.lastFetchedAt else {
            return "暂无"
        }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "zh_CN")
        formatter.dateFormat = "MM-dd HH:mm:ss"
        return formatter.string(from: date)
    }

    private func guideStep(number: String, text: String) -> some View {
        HStack(alignment: .top, spacing: 8) {
            Text(number)
                .font(.caption2.weight(.bold))
                .foregroundStyle(.white)
                .frame(width: 18, height: 18)
                .background(Color.accentColor, in: Circle())
            Text(text)
                .font(.caption)
                .foregroundStyle(.secondary)
        }
    }

    private func testConnection() async {
        let trimmed = urlDraft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let url = URL(string: trimmed),
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              url.host != nil else {
            connectionResult = ConnectionTestResult(succeeded: false, message: "请输入有效的 http(s) URL")
            return
        }

        isTestingConnection = true
        defer { isTestingConnection = false }

        let started = ContinuousClock.now
        let client = UsageAPIClient(store: viewModel.store)
        do {
            let snapshot = try await client.fetchLatest(url: url)
            let elapsed = started.duration(to: .now)
            let ms = Int((Double(elapsed.components.seconds) * 1000.0)
                + (Double(elapsed.components.attoseconds) / 1e15))
            let okCount = snapshot.items.filter { $0.status == .ok && $0.usedPct != nil }.count
            viewModel.snapshot = snapshot
            viewModel.selectedIDs = viewModel.store.selectedIDs
            viewModel.lastFetchedAt = viewModel.store.lastFetchedAt ?? Date()
            viewModel.isOfflineFallback = false
            viewModel.lastErrorMessage = nil
            connectionResult = ConnectionTestResult(
                succeeded: true,
                message: "连接成功 · \(ms) ms · 返回 \(snapshot.items.count) 项（可用 \(okCount) 项）"
            )
        } catch {
            connectionResult = ConnectionTestResult(
                succeeded: false,
                message: "连接失败：\(error.localizedDescription)"
            )
        }
    }
}

private struct ConnectionTestResult {
    let succeeded: Bool
    let message: String
}
