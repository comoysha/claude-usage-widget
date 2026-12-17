import SwiftUI

struct SelectionView: View {
    @Bindable var viewModel: UsageAppViewModel
    @State private var editMode: EditMode = .inactive

    private var selectedSlots: [UsageSlotDefinition] {
        viewModel.selectedIDs.compactMap { UsageCatalog.definition(for: $0) }
    }

    private var unselectedSlots: [UsageSlotDefinition] {
        let selectedSet = Set(viewModel.selectedIDs)
        return UsageCatalog.allSlots.filter { !selectedSet.contains($0.id) }
    }

    var body: some View {
        NavigationStack {
            List {
                Section {
                    HStack(spacing: 10) {
                        Button {
                            viewModel.syncFromMac()
                        } label: {
                            Label("同步 Mac 启用项", systemImage: "laptopcomputer.and.iphone")
                                .font(.subheadline.weight(.medium))
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.bordered)

                        Button {
                            viewModel.selectAll()
                        } label: {
                            Label("全选", systemImage: "checkmark.circle")
                                .font(.subheadline.weight(.medium))
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(.bordered)
                    }
                    .listRowInsets(EdgeInsets(top: 8, leading: 12, bottom: 8, trailing: 12))
                } footer: {
                    Text("勾选与排序会立即同步到桌面和锁屏小组件；强制至少保留 1 个对象。")
                }

                Section {
                    ForEach(selectedSlots) { slot in
                        SlotSelectionRow(
                            slot: slot,
                            item: viewModel.item(for: slot.id),
                            isSelected: true,
                            onToggle: {
                                viewModel.toggleSelection(for: slot.id)
                            }
                        )
                    }
                    .onMove { source, destination in
                        viewModel.moveSelected(from: source, to: destination)
                    }
                } header: {
                    Text("已启用（\(selectedSlots.count) / \(UsageCatalog.allSlots.count)）· 拖拽可排序")
                }

                if !unselectedSlots.isEmpty {
                    Section {
                        ForEach(unselectedSlots) { slot in
                            SlotSelectionRow(
                                slot: slot,
                                item: viewModel.item(for: slot.id),
                                isSelected: false,
                                onToggle: {
                                    viewModel.toggleSelection(for: slot.id)
                                }
                            )
                        }
                    } header: {
                        Text("未启用（\(unselectedSlots.count)）")
                    }
                }
            }
            .listStyle(.insetGrouped)
            .navigationTitle("展示对象")
            .environment(\.editMode, $editMode)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button(editMode.isEditing ? "完成" : "排序") {
                        withAnimation {
                            editMode = editMode.isEditing ? .inactive : .active
                        }
                    }
                }
            }
        }
    }
}

private struct SlotSelectionRow: View {
    let slot: UsageSlotDefinition
    let item: UsageItem?
    let isSelected: Bool
    let onToggle: () -> Void

    private var dotColor: Color {
        item?.resolvedPaceLevel.color ?? PaceLevel.unknown.color
    }

    var body: some View {
        HStack(spacing: 12) {
            Circle()
                .fill(dotColor)
                .frame(width: 9, height: 9)

            Text(slot.code)
                .font(.system(size: 13, weight: .bold, design: .rounded))
                .monospacedDigit()
                .frame(width: 44, alignment: .leading)

            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text(slot.vendorLabel)
                        .font(.subheadline.weight(.medium))
                        .lineLimit(1)

                    if item?.macEnabled == true {
                        Text("Mac")
                            .font(.caption2.weight(.semibold))
                            .foregroundStyle(.blue)
                            .padding(.horizontal, 5)
                            .padding(.vertical, 1)
                            .background(Color.blue.opacity(0.12), in: Capsule())
                    }
                }

                HStack(spacing: 6) {
                    Text(slot.windowLabel)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    if let item, item.usedPct != nil {
                        Text("· 用 \(item.formattedUsedPct) / 时 \(item.formattedTimePct)")
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(.secondary)
                    }
                }
            }

            Spacer(minLength: 4)

            Toggle(
                "",
                isOn: Binding(
                    get: { isSelected },
                    set: { _ in onToggle() }
                )
            )
            .labelsHidden()
        }
        .padding(.vertical, 2)
    }
}
