import Foundation

/// App Group backed storage shared between `UsageWidgetApp` and `UsageWidgetExtension`.
/// Supports injecting an isolated `UserDefaults(suiteName:)` for unit tests.
public final class UsageStore: @unchecked Sendable {
    public static let appGroupID = "group.com.xiayue.usagewidget"
    public static let defaultEndpointURL = URL(
        string: "https://mac-mini-m4.tail17276e.ts.net/usage?format=json"
    )!
    public static let defaultStaleInterval: TimeInterval = 15 * 60

    private enum Keys {
        static let selectedIDs = "usage_widget.selected_ids.v1"
        static let endpointURL = "usage_widget.endpoint_url.v1"
        static let cachedSnapshotData = "usage_widget.cached_snapshot.v1"
        static let lastFetchedAt = "usage_widget.last_fetched_at.v1"
    }

    private let defaults: UserDefaults
    private let lock = NSLock()

    public init(userDefaults: UserDefaults? = nil) {
        self.defaults = userDefaults ?? UserDefaults(suiteName: Self.appGroupID) ?? .standard
    }

    public convenience init(suiteName: String) {
        let defaults = UserDefaults(suiteName: suiteName) ?? .standard
        self.init(userDefaults: defaults)
    }

    // MARK: - Selection

    /// Whether the user (or initial snapshot sync) has persisted an explicit selection.
    public var hasExplicitSelection: Bool {
        lock.withLock {
            defaults.stringArray(forKey: Keys.selectedIDs) != nil
        }
    }

    /// Ordered, deduplicated list of selected usage slot IDs. Always contains at least 1 valid ID.
    public var selectedIDs: [String] {
        lock.withLock {
            loadNormalizedSelectionLocked() ?? UsageCatalog.defaultFallbackIDs
        }
    }

    /// Replaces the selected IDs while preserving order and deduplicating.
    /// Returns `false` and keeps the previous selection untouched if no valid IDs remain.
    @discardableResult
    public func setSelected(_ ids: [String]) -> Bool {
        let normalized = Self.normalizeIDs(ids)
        guard !normalized.isEmpty else {
            return false
        }
        lock.withLock {
            defaults.set(normalized, forKey: Keys.selectedIDs)
        }
        return true
    }

    /// Toggles a single valid slot ID on or off.
    /// Enforces the invariant that at least 1 valid object remains selected; returns `false` if blocked.
    @discardableResult
    public func toggle(id: String) -> Bool {
        guard UsageCatalog.validIDSet.contains(id) else {
            return false
        }
        return lock.withLock {
            var current = loadNormalizedSelectionLocked() ?? UsageCatalog.defaultFallbackIDs
            if let index = current.firstIndex(of: id) {
                guard current.count > 1 else {
                    return false
                }
                current.remove(at: index)
            } else {
                current.append(id)
            }
            defaults.set(current, forKey: Keys.selectedIDs)
            return true
        }
    }

    /// Initializes local selection on first launch from snapshot `mac_enabled` flags.
    /// If all items have `mac_enabled == false`, falls back to `UsageCatalog.defaultFallbackIDs`.
    /// Does not overwrite an existing local selection.
    @discardableResult
    public func initializeSelectionIfNeeded(from snapshot: UsageSnapshot) -> [String] {
        lock.withLock {
            if let existing = loadNormalizedSelectionLocked(), !existing.isEmpty {
                return existing
            }
            let derived = Self.deriveSelectionFromMac(snapshot)
            defaults.set(derived, forKey: Keys.selectedIDs)
            return derived
        }
    }

    /// Explicitly overwrites local selection with the snapshot's `mac_enabled` items (or fallback 4 items).
    @discardableResult
    public func syncSelectionFromMac(_ snapshot: UsageSnapshot) -> [String] {
        let derived = Self.deriveSelectionFromMac(snapshot)
        lock.withLock {
            defaults.set(derived, forKey: Keys.selectedIDs)
        }
        return derived
    }

    // MARK: - Endpoint URL

    public var endpointURL: URL {
        get {
            lock.withLock {
                guard let raw = defaults.string(forKey: Keys.endpointURL),
                      let url = URL(string: raw),
                      let scheme = url.scheme?.lowercased(),
                      scheme == "http" || scheme == "https" else {
                    return Self.defaultEndpointURL
                }
                return url
            }
        }
        set {
            guard let scheme = newValue.scheme?.lowercased(),
                  scheme == "http" || scheme == "https" else {
                return
            }
            lock.withLock {
                defaults.set(newValue.absoluteString, forKey: Keys.endpointURL)
            }
        }
    }

    public func resetEndpointURL() {
        lock.withLock {
            defaults.removeObject(forKey: Keys.endpointURL)
        }
    }

    // MARK: - Cached Snapshot & Staleness

    public var cachedSnapshot: UsageSnapshot? {
        get {
            lock.withLock {
                guard let data = defaults.data(forKey: Keys.cachedSnapshotData) else {
                    return nil
                }
                return try? UsageSnapshot.makeJSONDecoder().decode(UsageSnapshot.self, from: data)
            }
        }
        set {
            saveCachedSnapshot(newValue, fetchedAt: newValue == nil ? nil : Date())
        }
    }

    public var lastFetchedAt: Date? {
        lock.withLock {
            let timestamp = defaults.double(forKey: Keys.lastFetchedAt)
            return timestamp > 0 ? Date(timeIntervalSince1970: timestamp) : nil
        }
    }

    public func saveCachedSnapshot(_ snapshot: UsageSnapshot?, fetchedAt: Date? = Date()) {
        lock.withLock {
            guard let snapshot else {
                defaults.removeObject(forKey: Keys.cachedSnapshotData)
                defaults.removeObject(forKey: Keys.lastFetchedAt)
                return
            }
            if let data = try? UsageSnapshot.makeJSONEncoder().encode(snapshot) {
                defaults.set(data, forKey: Keys.cachedSnapshotData)
                if let fetchedAt {
                    defaults.set(fetchedAt.timeIntervalSince1970, forKey: Keys.lastFetchedAt)
                }
            }
        }
    }

    /// Returns true if no cached snapshot exists, backend flagged it stale, or age exceeds 15 minutes.
    public func isCacheStale(at now: Date = Date(), checkSelectedItems: Bool = false) -> Bool {
        guard let snapshot = cachedSnapshot else {
            return true
        }
        if checkSelectedItems {
            if snapshot.isStale(for: selectedIDs, at: now) {
                return true
            }
        } else if snapshot.isStale(at: now) {
            return true
        }
        if let fetchedAt = lastFetchedAt,
           now.timeIntervalSince(fetchedAt) > Self.defaultStaleInterval {
            return true
        }
        return false
    }

    /// Maps the current `selectedIDs` (or an override list) into ordered `UsageItem` values.
    public func resolvedItems(
        for overrideIDs: [String]? = nil,
        snapshot: UsageSnapshot? = nil
    ) -> [UsageItem] {
        let activeSnapshot = snapshot ?? cachedSnapshot
        let targetIDs: [String]
        if let overrideIDs {
            let normalized = Self.normalizeIDs(overrideIDs)
            targetIDs = normalized.isEmpty ? selectedIDs : normalized
        } else {
            targetIDs = selectedIDs
        }

        return targetIDs.compactMap { id in
            if let existing = activeSnapshot?.item(for: id) {
                return existing
            }
            guard let def = UsageCatalog.definition(for: id) else {
                return nil
            }
            return UsageItem.placeholder(for: def)
        }
    }

    // MARK: - Helpers

    private func loadNormalizedSelectionLocked() -> [String]? {
        guard let saved = defaults.stringArray(forKey: Keys.selectedIDs) else {
            return nil
        }
        let normalized = Self.normalizeIDs(saved)
        return normalized.isEmpty ? nil : normalized
    }

    private static func normalizeIDs(_ ids: [String]) -> [String] {
        var seen = Set<String>()
        var result: [String] = []
        for id in ids where UsageCatalog.validIDSet.contains(id) {
            if seen.insert(id).inserted {
                result.append(id)
            }
        }
        return result
    }

    private static func deriveSelectionFromMac(_ snapshot: UsageSnapshot) -> [String] {
        let enabledIDs = normalizeIDs(
            snapshot.items.filter(\.macEnabled).map(\.id)
        )
        return enabledIDs.isEmpty ? UsageCatalog.defaultFallbackIDs : enabledIDs
    }
}
