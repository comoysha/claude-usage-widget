import AppIntents
import Foundation
import WidgetKit

/// Display mode exposed in WidgetKit "Edit Widget" sheet.
enum UsageWidgetDisplayMode: String, AppEnum {
    case followApp
    case custom

    static let typeDisplayRepresentation = TypeDisplayRepresentation(name: "展示模式")

    static let caseDisplayRepresentations: [UsageWidgetDisplayMode: DisplayRepresentation] = [
        .followApp: DisplayRepresentation(
            title: "跟随 App 勾选",
            subtitle: "同步宿主 App 内的勾选与排序"
        ),
        .custom: DisplayRepresentation(
            title: "自定义此小组件展示项",
            subtitle: "为此小组件单独固定展示对象"
        ),
    ]

    var selectionMode: WidgetSelectionMode {
        switch self {
        case .followApp:
            return .followApp
        case .custom:
            return .custom
        }
    }
}

/// Selectable usage slot entity for per-widget customization.
struct UsageSlotEntity: AppEntity, Hashable, Sendable {
    let id: String
    let code: String
    let vendorLabel: String
    let windowLabel: String

    static let typeDisplayRepresentation = TypeDisplayRepresentation(name: "用量对象")
    static let defaultQuery = UsageSlotEntityQuery()

    var displayRepresentation: DisplayRepresentation {
        DisplayRepresentation(
            title: "\(code) · \(vendorLabel)",
            subtitle: "\(windowLabel)"
        )
    }

    static var allEntities: [UsageSlotEntity] {
        UsageCatalog.allSlots.map { slot in
            UsageSlotEntity(
                id: slot.id,
                code: slot.code,
                vendorLabel: slot.vendorLabel,
                windowLabel: slot.windowLabel
            )
        }
    }
}

struct UsageSlotEntityQuery: EntityQuery {
    func entities(for identifiers: [UsageSlotEntity.ID]) async throws -> [UsageSlotEntity] {
        let byID = Dictionary(uniqueKeysWithValues: UsageSlotEntity.allEntities.map { ($0.id, $0) })
        return identifiers.compactMap { byID[$0] }
    }

    func suggestedEntities() async throws -> [UsageSlotEntity] {
        UsageSlotEntity.allEntities
    }

    func defaultResult() async -> UsageSlotEntity? {
        UsageSlotEntity.allEntities.first { $0.id == "codex_5h" } ?? UsageSlotEntity.allEntities.first
    }
}

/// WidgetKit configuration intent supporting global App selection or per-widget override.
struct UsageWidgetConfigurationIntent: WidgetConfigurationIntent {
    static let title: LocalizedStringResource = "AI 用量小组件"
    static let description = IntentDescription("跟随 App 勾选列表，或为此小组件单独固定展示对象（锁屏 1×1 将取首项）。")

    @Parameter(title: "展示模式", default: .followApp)
    var displayMode: UsageWidgetDisplayMode

    @Parameter(title: "自定义展示项")
    var customSlots: [UsageSlotEntity]?

    init() {}

    init(displayMode: UsageWidgetDisplayMode = .followApp, customSlots: [UsageSlotEntity]? = nil) {
        self.displayMode = displayMode
        self.customSlots = customSlots
    }

    var resolvedCustomSlotIDs: [String] {
        (customSlots ?? []).map(\.id)
    }
}

/// Interactive AppIntent triggered by the 4×4 widget refresh button without launching the host app.
struct RefreshUsageIntent: AppIntent {
    static let title: LocalizedStringResource = "刷新 AI 用量"
    static let description = IntentDescription("拉取最新 AI 模型用量并刷新桌面与锁屏小组件。")
    static let openAppWhenRun: Bool = false

    init() {}

    func perform() async throws -> some IntentResult {
        let store = UsageStore()
        let client = UsageAPIClient(store: store)
        _ = try? await client.fetchLatest()
        WidgetCenter.shared.reloadAllTimelines()
        return .result()
    }
}
