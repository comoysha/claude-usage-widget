import Foundation
import SwiftUI

/// Fixed metadata for one of the 11 canonical AI usage objects.
public struct UsageSlotDefinition: Identifiable, Hashable, Sendable {
    public let id: String
    public let code: String
    public let vendorKey: String
    public let vendorLabel: String
    public let windowLabel: String

    public init(
        id: String,
        code: String,
        vendorKey: String,
        vendorLabel: String,
        windowLabel: String
    ) {
        self.id = id
        self.code = code
        self.vendorKey = vendorKey
        self.vendorLabel = vendorLabel
        self.windowLabel = windowLabel
    }
}

/// Canonical 11-object catalog matching backend `mobile_usage.ITEM_SPECS`.
public enum UsageCatalog {
    public static let allSlots: [UsageSlotDefinition] = [
        UsageSlotDefinition(
            id: "claude_5h",
            code: "C5h",
            vendorKey: "claude",
            vendorLabel: "Claude",
            windowLabel: "5小时"
        ),
        UsageSlotDefinition(
            id: "claude_7d",
            code: "C7d",
            vendorKey: "claude",
            vendorLabel: "Claude",
            windowLabel: "7天"
        ),
        UsageSlotDefinition(
            id: "codex_5h",
            code: "X5h",
            vendorKey: "codex",
            vendorLabel: "Codex",
            windowLabel: "5小时"
        ),
        UsageSlotDefinition(
            id: "codex_7d",
            code: "X7d",
            vendorKey: "codex",
            vendorLabel: "Codex",
            windowLabel: "7天"
        ),
        UsageSlotDefinition(
            id: "kimi_5h",
            code: "K5h",
            vendorKey: "kimi",
            vendorLabel: "Kimi",
            windowLabel: "5小时"
        ),
        UsageSlotDefinition(
            id: "kimi_30d",
            code: "K30d",
            vendorKey: "kimi",
            vendorLabel: "Kimi",
            windowLabel: "订阅周期"
        ),
        UsageSlotDefinition(
            id: "grok_7d",
            code: "G7d",
            vendorKey: "grok",
            vendorLabel: "Grok",
            windowLabel: "7天"
        ),
        UsageSlotDefinition(
            id: "ag_gemini_5h",
            code: "A5h",
            vendorKey: "antigravity_gemini",
            vendorLabel: "Google Antigravity (Gemini)",
            windowLabel: "5小时"
        ),
        UsageSlotDefinition(
            id: "ag_gemini_7d",
            code: "A7d",
            vendorKey: "antigravity_gemini",
            vendorLabel: "Google Antigravity (Gemini)",
            windowLabel: "7天"
        ),
        UsageSlotDefinition(
            id: "ag_claude_5h",
            code: "AC5h",
            vendorKey: "antigravity_claude",
            vendorLabel: "Google Antigravity (Claude / GPT)",
            windowLabel: "5小时"
        ),
        UsageSlotDefinition(
            id: "ag_claude_7d",
            code: "AC7d",
            vendorKey: "antigravity_claude",
            vendorLabel: "Google Antigravity (Claude / GPT)",
            windowLabel: "7天"
        ),
    ]

    public static let allIDs: [String] = allSlots.map(\.id)
    public static let validIDSet: Set<String> = Set(allIDs)
    public static let byID: [String: UsageSlotDefinition] = Dictionary(
        uniqueKeysWithValues: allSlots.map { ($0.id, $0) }
    )

    /// Fallback selection used when no local preference exists and all `mac_enabled` are false.
    public static let defaultFallbackIDs: [String] = [
        "codex_5h",
        "codex_7d",
        "kimi_30d",
        "ag_gemini_7d",
    ]

    public static func definition(for id: String) -> UsageSlotDefinition? {
        byID[id]
    }
}

/// Semantic usage-vs-time pace level aligned with desktop `imggen.pace_color`.
public enum PaceLevel: String, Codable, Hashable, Sendable, CaseIterable {
    case ok
    case ahead
    case hot
    case unknown

    public init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        let raw = (try? container.decode(String.self)) ?? "unknown"
        self = PaceLevel(rawValue: raw) ?? .unknown
    }

    /// Computes pace level from `d = usedPct - timePct`:
    /// - `d <= 5`: `.ok` (`#34C759`)
    /// - `5 < d <= 15`: `.ahead` (`#FF9F0A`)
    /// - `d > 15`: `.hot` (`#FF3B30`)
    /// - nil input: `.unknown` (`#8E8E93`)
    public static func compute(usedPct: Double?, timePct: Double?) -> PaceLevel {
        guard let used = usedPct, let time = timePct else {
            return .unknown
        }
        let delta = used - time
        if delta > 15 {
            return .hot
        }
        if delta > 5 {
            return .ahead
        }
        return .ok
    }

    public var hexColor: String {
        switch self {
        case .ok:
            return "#34C759"
        case .ahead:
            return "#FF9F0A"
        case .hot:
            return "#FF3B30"
        case .unknown:
            return "#8E8E93"
        }
    }

    public var color: Color {
        switch self {
        case .ok:
            return Color(red: 52.0 / 255.0, green: 199.0 / 255.0, blue: 89.0 / 255.0)
        case .ahead:
            return Color(red: 255.0 / 255.0, green: 159.0 / 255.0, blue: 10.0 / 255.0)
        case .hot:
            return Color(red: 255.0 / 255.0, green: 59.0 / 255.0, blue: 48.0 / 255.0)
        case .unknown:
            return Color(red: 142.0 / 255.0, green: 142.0 / 255.0, blue: 147.0 / 255.0)
        }
    }
}

/// Status string reported per item by backend `schema_version: 1`.
public enum UsageItemStatus: String, Codable, Hashable, Sendable {
    case ok
    case noData = "no_data"
    case authFailed = "auth_failed"
    case freePlan = "free_plan"
    case unknown

    public init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        let raw = (try? container.decode(String.self)) ?? "unknown"
        self = UsageItemStatus(rawValue: raw) ?? .unknown
    }
}

/// Compact countdown formatter matching design spec (`6d07h`, `3h45m`, `12m`).
public enum CountdownFormatter {
    public static func format(remainingSeconds: Int?) -> String? {
        guard let seconds = remainingSeconds, seconds >= 0 else {
            return nil
        }
        if seconds >= 86_400 {
            let days = seconds / 86_400
            let hours = (seconds % 86_400) / 3_600
            return String(format: "%dd%02dh", days, hours)
        }
        if seconds >= 3_600 {
            let hours = seconds / 3_600
            let minutes = (seconds % 3_600) / 60
            return String(format: "%dh%02dm", hours, minutes)
        }
        if seconds > 0 && seconds < 60 {
            return "<1m"
        }
        let minutes = seconds / 60
        return "\(minutes)m"
    }
}

/// One usage slot item inside a `UsageSnapshot`.
public struct UsageItem: Identifiable, Codable, Hashable, Sendable {
    public let id: String
    public let code: String
    public let vendorKey: String
    public let vendorLabel: String
    public let windowLabel: String
    public let macEnabled: Bool
    public let usedPct: Double?
    public let timePct: Double?
    public let paceLevel: PaceLevel
    public let resetsAt: Date?
    public let remainingSeconds: Int?
    public let updatedAt: Date?
    public let stale: Bool
    public let status: UsageItemStatus

    public enum CodingKeys: String, CodingKey {
        case id
        case code
        case vendorKey = "vendor_key"
        case vendorLabel = "vendor_label"
        case windowLabel = "window_label"
        case macEnabled = "mac_enabled"
        case usedPct = "used_pct"
        case timePct = "time_pct"
        case paceLevel = "pace_level"
        case resetsAt = "resets_at"
        case remainingSeconds = "remaining_seconds"
        case updatedAt = "updated_at"
        case stale
        case status
    }

    public init(
        id: String,
        code: String,
        vendorKey: String,
        vendorLabel: String,
        windowLabel: String,
        macEnabled: Bool,
        usedPct: Double?,
        timePct: Double?,
        paceLevel: PaceLevel,
        resetsAt: Date?,
        remainingSeconds: Int?,
        updatedAt: Date?,
        stale: Bool,
        status: UsageItemStatus
    ) {
        self.id = id
        self.code = code
        self.vendorKey = vendorKey
        self.vendorLabel = vendorLabel
        self.windowLabel = windowLabel
        self.macEnabled = macEnabled
        self.usedPct = usedPct
        self.timePct = timePct
        self.paceLevel = paceLevel
        self.resetsAt = resetsAt
        self.remainingSeconds = remainingSeconds
        self.updatedAt = updatedAt
        self.stale = stale
        self.status = status
    }

    /// Recomputes pace when both percentages are present; otherwise falls back to server `paceLevel`.
    public var resolvedPaceLevel: PaceLevel {
        if usedPct != nil && timePct != nil {
            return PaceLevel.compute(usedPct: usedPct, timePct: timePct)
        }
        return paceLevel
    }

    public var formattedUsedPct: String {
        guard let usedPct else { return "--" }
        return "\(Int(usedPct.rounded()))%"
    }

    public var formattedTimePct: String {
        guard let timePct else { return "--" }
        return "\(Int(timePct.rounded()))%"
    }

    public var formattedCountdown: String? {
        CountdownFormatter.format(remainingSeconds: remainingSeconds)
    }

    public static func placeholder(for definition: UsageSlotDefinition) -> UsageItem {
        UsageItem(
            id: definition.id,
            code: definition.code,
            vendorKey: definition.vendorKey,
            vendorLabel: definition.vendorLabel,
            windowLabel: definition.windowLabel,
            macEnabled: false,
            usedPct: nil,
            timePct: nil,
            paceLevel: .unknown,
            resetsAt: nil,
            remainingSeconds: nil,
            updatedAt: nil,
            stale: true,
            status: .noData
        )
    }
}

/// Top-level JSON snapshot returned by `/usage?format=json` (`schema_version: 1`).
public struct UsageSnapshot: Codable, Hashable, Sendable {
    public static let supportedSchemaVersion = 1
    public static let defaultStaleAfterSeconds = 15 * 60

    public let schemaVersion: Int
    public let generatedAt: Date
    public let timezone: String
    public let staleAfterSeconds: Int
    public let stale: Bool?
    public let items: [UsageItem]

    public enum CodingKeys: String, CodingKey {
        case schemaVersion = "schema_version"
        case generatedAt = "generated_at"
        case timezone
        case staleAfterSeconds = "stale_after_seconds"
        case stale
        case items
    }

    public init(
        schemaVersion: Int = UsageSnapshot.supportedSchemaVersion,
        generatedAt: Date,
        timezone: String = "Asia/Shanghai",
        staleAfterSeconds: Int = UsageSnapshot.defaultStaleAfterSeconds,
        stale: Bool? = nil,
        items: [UsageItem]
    ) {
        self.schemaVersion = schemaVersion
        self.generatedAt = generatedAt
        self.timezone = timezone
        self.staleAfterSeconds = staleAfterSeconds
        self.stale = stale
        self.items = items
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.schemaVersion = try container.decode(Int.self, forKey: .schemaVersion)
        self.generatedAt = try container.decode(Date.self, forKey: .generatedAt)
        self.timezone = try container.decodeIfPresent(String.self, forKey: .timezone) ?? "Asia/Shanghai"
        self.staleAfterSeconds = try container.decodeIfPresent(Int.self, forKey: .staleAfterSeconds)
            ?? Self.defaultStaleAfterSeconds
        self.stale = try container.decodeIfPresent(Bool.self, forKey: .stale)
        self.items = try container.decode([UsageItem].self, forKey: .items)
    }

    public func item(for id: String) -> UsageItem? {
        items.first { $0.id == id }
    }

    /// Returns true if backend marked the snapshot stale, or `generatedAt` is older than `staleAfterSeconds`.
    public func isStale(at now: Date = Date()) -> Bool {
        if stale == true {
            return true
        }
        let threshold = TimeInterval(staleAfterSeconds > 0 ? staleAfterSeconds : Self.defaultStaleAfterSeconds)
        return now.timeIntervalSince(generatedAt) > threshold
    }

    /// Returns true if the snapshot itself is stale or any selected item is flagged stale by backend.
    public func isStale(for selectedIDs: [String], at now: Date = Date()) -> Bool {
        if isStale(at: now) {
            return true
        }
        let idSet = Set(selectedIDs)
        return items.contains { idSet.contains($0.id) && $0.stale }
    }

    /// Builds a JSONDecoder that parses Python `datetime.isoformat()` strings with or without fractional seconds.
    public static func makeJSONDecoder() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .custom { decoder in
            let container = try decoder.singleValueContainer()
            let raw = try container.decode(String.self)
            if let date = ISO8601DateParser.parse(raw) {
                return date
            }
            throw DecodingError.dataCorruptedError(
                in: container,
                debugDescription: "Invalid ISO-8601 date string: \(raw)"
            )
        }
        return decoder
    }

    public static func makeJSONEncoder() -> JSONEncoder {
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601
        return encoder
    }
}

/// Thread-safe ISO-8601 date parser supporting fractional seconds and timezone offsets (e.g. `+08:00`, `Z`).
enum ISO8601DateParser {
    static func parse(_ string: String) -> Date? {
        let withFractional = ISO8601DateFormatter()
        withFractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = withFractional.date(from: string) {
            return date
        }
        let standard = ISO8601DateFormatter()
        standard.formatOptions = [.withInternetDateTime]
        return standard.date(from: string)
    }
}
