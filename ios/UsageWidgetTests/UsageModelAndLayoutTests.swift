import Foundation
import XCTest
@testable import UsageWidgetApp

final class UsageModelAndLayoutTests: XCTestCase {
    private var testSuiteName: String!
    private var testDefaults: UserDefaults!

    override func setUp() {
        super.setUp()
        testSuiteName = "com.xiayue.usagewidget.tests.\(UUID().uuidString)"
        testDefaults = UserDefaults(suiteName: testSuiteName)!
        testDefaults.removePersistentDomain(forName: testSuiteName)
    }

    override func tearDown() {
        if let suite = testSuiteName {
            testDefaults?.removePersistentDomain(forName: suite)
        }
        testDefaults = nil
        testSuiteName = nil
        MockURLProtocol.reset()
        super.tearDown()
    }

    // MARK: - 1. Catalog & JSON Decoding

    func testCanonicalElevenCatalogSlots() {
        let pairs = UsageCatalog.allSlots.map { "\($0.id)/\($0.code)" }
        XCTAssertEqual(pairs, [
            "claude_5h/C5h",
            "claude_7d/C7d",
            "codex_5h/X5h",
            "codex_7d/X7d",
            "kimi_5h/K5h",
            "kimi_30d/K30d",
            "grok_7d/G7d",
            "ag_gemini_5h/A5h",
            "ag_gemini_7d/A7d",
            "ag_claude_5h/AC5h",
            "ag_claude_7d/AC7d",
        ])
        XCTAssertEqual(UsageCatalog.allSlots.count, 11)
        XCTAssertEqual(
            UsageCatalog.defaultFallbackIDs,
            ["codex_5h", "codex_7d", "kimi_30d", "ag_gemini_7d"]
        )
    }

    func testDecodeBackendSchemaV1Payload() throws {
        let json = """
        {
          "schema_version": 1,
          "generated_at": "2026-12-18T05:10:11.123456+08:00",
          "timezone": "Asia/Shanghai",
          "stale_after_seconds": 900,
          "items": [
            {
              "id": "claude_5h",
              "code": "C5h",
              "vendor_key": "claude",
              "vendor_label": "Claude",
              "window_label": "5小时",
              "mac_enabled": true,
              "used_pct": 39.0,
              "time_pct": 45.5,
              "pace_level": "ok",
              "resets_at": "2026-12-18T08:55:11+08:00",
              "remaining_seconds": 13500,
              "updated_at": "2026-12-18T05:09:00+08:00",
              "stale": false,
              "status": "ok"
            },
            {
              "id": "grok_7d",
              "code": "G7d",
              "vendor_key": "grok",
              "vendor_label": "Grok",
              "window_label": "7天",
              "mac_enabled": false,
              "used_pct": null,
              "time_pct": null,
              "pace_level": "unknown",
              "resets_at": null,
              "remaining_seconds": null,
              "updated_at": null,
              "stale": true,
              "status": "no_data"
            }
          ]
        }
        """

        let snapshot = try UsageSnapshot.makeJSONDecoder().decode(
            UsageSnapshot.self,
            from: Data(json.utf8)
        )

        XCTAssertEqual(snapshot.schemaVersion, 1)
        XCTAssertEqual(snapshot.timezone, "Asia/Shanghai")
        XCTAssertEqual(snapshot.staleAfterSeconds, 900)
        XCTAssertEqual(snapshot.items.count, 2)

        let claude = try XCTUnwrap(snapshot.item(for: "claude_5h"))
        XCTAssertEqual(claude.code, "C5h")
        XCTAssertEqual(claude.usedPct, 39.0)
        XCTAssertEqual(claude.timePct, 45.5)
        XCTAssertEqual(claude.paceLevel, .ok)
        XCTAssertEqual(claude.resolvedPaceLevel, .ok)
        XCTAssertEqual(claude.formattedUsedPct, "39%")
        XCTAssertEqual(claude.formattedCountdown, "3h45m")
        XCTAssertNotNil(claude.resetsAt)
        XCTAssertNotNil(claude.updatedAt)
        XCTAssertFalse(claude.stale)
        XCTAssertEqual(claude.status, .ok)

        let grok = try XCTUnwrap(snapshot.item(for: "grok_7d"))
        XCTAssertNil(grok.usedPct)
        XCTAssertNil(grok.timePct)
        XCTAssertEqual(grok.paceLevel, .unknown)
        XCTAssertEqual(grok.formattedUsedPct, "--")
        XCTAssertNil(grok.formattedCountdown)
        XCTAssertTrue(grok.stale)
        XCTAssertEqual(grok.status, .noData)
    }

    // MARK: - 2. PaceLevel & Countdown Formatting

    func testPaceLevelBoundariesAndColors() {
        // d <= 5 -> ok (#34C759)
        XCTAssertEqual(PaceLevel.compute(usedPct: 0, timePct: 20), .ok)
        XCTAssertEqual(PaceLevel.compute(usedPct: 45, timePct: 40), .ok)
        XCTAssertEqual(PaceLevel.ok.hexColor, "#34C759")

        // 5 < d <= 15 -> ahead (#FF9F0A)
        XCTAssertEqual(PaceLevel.compute(usedPct: 45.01, timePct: 40), .ahead)
        XCTAssertEqual(PaceLevel.compute(usedPct: 55, timePct: 40), .ahead)
        XCTAssertEqual(PaceLevel.ahead.hexColor, "#FF9F0A")

        // d > 15 -> hot (#FF3B30)
        XCTAssertEqual(PaceLevel.compute(usedPct: 55.01, timePct: 40), .hot)
        XCTAssertEqual(PaceLevel.compute(usedPct: 90, timePct: 20), .hot)
        XCTAssertEqual(PaceLevel.hot.hexColor, "#FF3B30")

        // unknown (#8E8E93)
        XCTAssertEqual(PaceLevel.compute(usedPct: nil, timePct: 50), .unknown)
        XCTAssertEqual(PaceLevel.compute(usedPct: 50, timePct: nil), .unknown)
        XCTAssertEqual(PaceLevel.unknown.hexColor, "#8E8E93")
    }

    func testCountdownFormatter() {
        XCTAssertEqual(CountdownFormatter.format(remainingSeconds: 6 * 86_400 + 7 * 3_600 + 120), "6d07h")
        XCTAssertEqual(CountdownFormatter.format(remainingSeconds: 3 * 3_600 + 45 * 60), "3h45m")
        XCTAssertEqual(CountdownFormatter.format(remainingSeconds: 1 * 3_600 + 5 * 60), "1h05m")
        XCTAssertEqual(CountdownFormatter.format(remainingSeconds: 42 * 60), "42m")
        XCTAssertEqual(CountdownFormatter.format(remainingSeconds: 30), "<1m")
        XCTAssertEqual(CountdownFormatter.format(remainingSeconds: 0), "0m")
        XCTAssertNil(CountdownFormatter.format(remainingSeconds: -5))
        XCTAssertNil(CountdownFormatter.format(remainingSeconds: nil))
    }

    // MARK: - 3. UsageStore Selection Guard & Initialization

    func testFirstLaunchInitializesFromMacEnabled() {
        let store = UsageStore(userDefaults: testDefaults)
        XCTAssertFalse(store.hasExplicitSelection)

        let snapshot = makeSampleSnapshot(enabledIDs: ["claude_5h", "kimi_30d", "ag_claude_7d"])
        let initialized = store.initializeSelectionIfNeeded(from: snapshot)

        XCTAssertTrue(store.hasExplicitSelection)
        XCTAssertEqual(initialized, ["claude_5h", "kimi_30d", "ag_claude_7d"])
        XCTAssertEqual(store.selectedIDs, ["claude_5h", "kimi_30d", "ag_claude_7d"])

        // Subsequent snapshots must NOT overwrite user selection.
        let secondSnapshot = makeSampleSnapshot(enabledIDs: ["grok_7d"])
        let kept = store.initializeSelectionIfNeeded(from: secondSnapshot)
        XCTAssertEqual(kept, ["claude_5h", "kimi_30d", "ag_claude_7d"])
    }

    func testFirstLaunchFallsBackWhenAllMacEnabledFalse() {
        let store = UsageStore(userDefaults: testDefaults)
        let snapshot = makeSampleSnapshot(enabledIDs: [])
        let initialized = store.initializeSelectionIfNeeded(from: snapshot)

        XCTAssertEqual(initialized, ["codex_5h", "codex_7d", "kimi_30d", "ag_gemini_7d"])
        XCTAssertEqual(store.selectedIDs, ["codex_5h", "codex_7d", "kimi_30d", "ag_gemini_7d"])
    }

    func testSelectionGuardRequiresAtLeastOneValidObject() {
        let store = UsageStore(userDefaults: testDefaults)

        XCTAssertTrue(store.setSelected(["codex_5h", "codex_7d", "invalid_id", "codex_5h"]))
        XCTAssertEqual(store.selectedIDs, ["codex_5h", "codex_7d"])

        // Removing one of two succeeds.
        XCTAssertTrue(store.toggle(id: "codex_7d"))
        XCTAssertEqual(store.selectedIDs, ["codex_5h"])

        // Removing the last remaining item MUST fail and keep ["codex_5h"].
        XCTAssertFalse(store.toggle(id: "codex_5h"))
        XCTAssertEqual(store.selectedIDs, ["codex_5h"])

        // Setting empty or only-invalid IDs MUST fail and keep ["codex_5h"].
        XCTAssertFalse(store.setSelected([]))
        XCTAssertFalse(store.setSelected(["does_not_exist"]))
        XCTAssertEqual(store.selectedIDs, ["codex_5h"])

        // Adding another valid item succeeds.
        XCTAssertTrue(store.toggle(id: "kimi_30d"))
        XCTAssertEqual(store.selectedIDs, ["codex_5h", "kimi_30d"])

        // Toggling an invalid ID fails.
        XCTAssertFalse(store.toggle(id: "unknown_slot"))
        XCTAssertEqual(store.selectedIDs, ["codex_5h", "kimi_30d"])
    }

    func testEndpointURLAndCacheStaleness() {
        let store = UsageStore(userDefaults: testDefaults)
        XCTAssertEqual(
            store.endpointURL.absoluteString,
            "https://mac-mini-m4.tail17276e.ts.net/usage?format=json"
        )

        let customURL = URL(string: "https://example.ts.net/usage?format=json")!
        store.endpointURL = customURL
        XCTAssertEqual(store.endpointURL, customURL)

        // No cache -> stale.
        let baseDate = Date(timeIntervalSince1970: 1_800_000_000)
        XCTAssertTrue(store.isCacheStale(at: baseDate))

        // Fresh snapshot within 15 minutes -> not stale.
        let freshSnapshot = makeSampleSnapshot(generatedAt: baseDate, enabledIDs: ["codex_5h"])
        store.saveCachedSnapshot(freshSnapshot, fetchedAt: baseDate)
        XCTAssertNotNil(store.cachedSnapshot)
        XCTAssertFalse(store.isCacheStale(at: baseDate.addingTimeInterval(15 * 60)))

        // Older than 15 minutes -> stale.
        XCTAssertTrue(store.isCacheStale(at: baseDate.addingTimeInterval(15 * 60 + 1)))

        // Backend top-level stale == true -> immediately stale.
        let backendStale = makeSampleSnapshot(
            generatedAt: baseDate,
            stale: true,
            enabledIDs: ["codex_5h"]
        )
        store.saveCachedSnapshot(backendStale, fetchedAt: baseDate)
        XCTAssertTrue(store.isCacheStale(at: baseDate.addingTimeInterval(10)))
    }

    // MARK: - 4. LayoutPolicy (4 Sizes, Modes & Clipping)

    func testLayoutPolicyAccessoryCircular() {
        let items = Array(UsageCatalog.allIDs.prefix(4))
        let plan = LayoutPolicy.plan(for: .accessoryCircular, items: items)
        XCTAssertEqual(plan.capacity, 1)
        XCTAssertEqual(plan.mode, .circularSingle)
        XCTAssertEqual(plan.visibleItems, ["claude_5h"])
        XCTAssertEqual(plan.overflowCount, 3)
        XCTAssertTrue(plan.hasOverflow)
    }

    func testLayoutPolicySystemSmall() {
        let single = LayoutPolicy.plan(for: .systemSmall, items: ["codex_5h"])
        XCTAssertEqual(single.capacity, 4)
        XCTAssertEqual(single.mode, .singleHero)
        XCTAssertEqual(single.visibleItems.count, 1)
        XCTAssertEqual(single.overflowCount, 0)

        let quad = LayoutPolicy.plan(for: .systemSmall, items: Array(UsageCatalog.allIDs.prefix(4)))
        XCTAssertEqual(quad.mode, .grid2x2)
        XCTAssertEqual(quad.visibleItems.count, 4)
        XCTAssertEqual(quad.overflowCount, 0)

        let overflow = LayoutPolicy.plan(for: .systemSmall, items: Array(UsageCatalog.allIDs.prefix(7)))
        XCTAssertEqual(overflow.mode, .grid2x2)
        XCTAssertEqual(overflow.visibleItems.count, 4)
        XCTAssertEqual(overflow.overflowCount, 3)
    }

    func testLayoutPolicySystemMedium() {
        let row = LayoutPolicy.plan(for: .systemMedium, items: Array(UsageCatalog.allIDs.prefix(4)))
        XCTAssertEqual(row.capacity, 8)
        XCTAssertEqual(row.mode, .singleRow)
        XCTAssertEqual(row.columns, 4)
        XCTAssertEqual(row.rows, 1)
        XCTAssertEqual(row.overflowCount, 0)

        let grid = LayoutPolicy.plan(for: .systemMedium, items: Array(UsageCatalog.allIDs.prefix(6)))
        XCTAssertEqual(grid.mode, .grid2x4)
        XCTAssertEqual(grid.columns, 4)
        XCTAssertEqual(grid.rows, 2)
        XCTAssertEqual(grid.visibleItems.count, 6)
        XCTAssertEqual(grid.overflowCount, 0)

        let overflow = LayoutPolicy.plan(for: .systemMedium, items: UsageCatalog.allIDs)
        XCTAssertEqual(overflow.mode, .grid2x4)
        XCTAssertEqual(overflow.visibleItems.count, 8)
        XCTAssertEqual(overflow.overflowCount, 3)
    }

    func testLayoutPolicySystemLarge() {
        let spacious = LayoutPolicy.plan(for: .systemLarge, items: Array(UsageCatalog.allIDs.prefix(6)))
        XCTAssertEqual(spacious.capacity, 12)
        XCTAssertEqual(spacious.mode, .spaciousGrid)
        XCTAssertEqual(spacious.visibleItems.count, 6)
        XCTAssertEqual(spacious.overflowCount, 0)

        let eleven = LayoutPolicy.plan(for: .systemLarge, items: UsageCatalog.allIDs)
        XCTAssertEqual(eleven.mode, .grid3x4)
        XCTAssertEqual(eleven.columns, 4)
        XCTAssertEqual(eleven.rows, 3)
        XCTAssertEqual(eleven.visibleItems.count, 11)
        XCTAssertEqual(eleven.overflowCount, 0)

        let thirteen = LayoutPolicy.plan(for: .systemLarge, items: UsageCatalog.allIDs + ["extra_1", "extra_2"])
        XCTAssertEqual(thirteen.mode, .grid3x4)
        XCTAssertEqual(thirteen.visibleItems.count, 12)
        XCTAssertEqual(thirteen.overflowCount, 1)
    }

    // MARK: - 5. UsageAPIClient Caching & Error Preservation

    func testAPIClientSuccessCachesSnapshotAndFailurePreservesOldCache() async throws {
        let store = UsageStore(userDefaults: testDefaults)
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [MockURLProtocol.self]
        let session = URLSession(configuration: config)
        let client = UsageAPIClient(store: store, session: session, timeout: 8)

        let snapshot = makeSampleSnapshot(enabledIDs: ["codex_5h", "ag_gemini_7d"])
        let payloadData = try UsageSnapshot.makeJSONEncoder().encode(snapshot)

        MockURLProtocol.setHandler { request in
            XCTAssertEqual(request.cachePolicy, .reloadIgnoringLocalCacheData)
            XCTAssertEqual(request.timeoutInterval, 8)
            let response = HTTPURLResponse(
                url: request.url!,
                statusCode: 200,
                httpVersion: nil,
                headerFields: ["Content-Type": "application/json"]
            )!
            return (response, payloadData)
        }

        let fetched = try await client.fetchLatest()
        XCTAssertEqual(fetched.items.count, snapshot.items.count)
        XCTAssertEqual(store.cachedSnapshot?.items.count, snapshot.items.count)
        XCTAssertEqual(store.selectedIDs, ["codex_5h", "ag_gemini_7d"])

        // Now simulate server error: must throw structured error and keep cached snapshot intact.
        MockURLProtocol.setHandler { request in
            let response = HTTPURLResponse(
                url: request.url!,
                statusCode: 503,
                httpVersion: nil,
                headerFields: nil
            )!
            return (response, Data())
        }

        do {
            _ = try await client.fetchLatest()
            XCTFail("Expected HTTP 503 error")
        } catch let error as UsageAPIError {
            XCTAssertEqual(error, .httpStatus(503))
        }

        XCTAssertNotNil(store.cachedSnapshot)
        XCTAssertEqual(store.cachedSnapshot?.items.count, snapshot.items.count)
    }

    // MARK: - 6. Widget Configuration Target Resolution & Offline/Empty Cache Fallback

    func testWidgetConfigurationTargetResolutionFollowAppVsCustom() {
        let store = UsageStore(userDefaults: testDefaults)
        XCTAssertTrue(store.setSelected(["claude_5h", "codex_5h", "kimi_30d"]))

        // Follow App mode ignores custom IDs and mirrors store selection.
        let followIDs = WidgetEntryResolver.resolveTargetIDs(
            mode: .followApp,
            customSlotIDs: ["grok_7d"],
            store: store
        )
        XCTAssertEqual(followIDs, ["claude_5h", "codex_5h", "kimi_30d"])

        // Custom mode overrides with deduplicated valid custom IDs in specified order.
        let customIDs = WidgetEntryResolver.resolveTargetIDs(
            mode: .custom,
            customSlotIDs: ["codex_5h", "invalid_id", "ag_claude_7d", "codex_5h"],
            store: store
        )
        XCTAssertEqual(customIDs, ["codex_5h", "ag_claude_7d"])

        // Custom mode with empty or all-invalid IDs gracefully falls back to store selection.
        XCTAssertEqual(
            WidgetEntryResolver.resolveTargetIDs(mode: .custom, customSlotIDs: [], store: store),
            ["claude_5h", "codex_5h", "kimi_30d"]
        )
        XCTAssertEqual(
            WidgetEntryResolver.resolveTargetIDs(mode: .custom, customSlotIDs: ["bad_slot"], store: store),
            ["claude_5h", "codex_5h", "kimi_30d"]
        )
    }

    func testWidgetEmptyCacheDegradesGracefullyAcrossAllFourSizes() {
        let store = UsageStore(userDefaults: testDefaults)
        XCTAssertTrue(store.setSelected(["codex_5h", "codex_7d", "kimi_30d", "ag_gemini_7d", "claude_5h"]))
        let now = Date(timeIntervalSince1970: 1_800_000_000)

        let entry = WidgetEntryResolver.buildEntry(
            date: now,
            mode: .followApp,
            store: store,
            snapshot: nil,
            isOfflineFallback: true
        )

        XCTAssertFalse(entry.hasCachedData)
        XCTAssertTrue(entry.isOfflineFallback)
        XCTAssertTrue(entry.isStale)
        XCTAssertNil(entry.updatedAt)
        XCTAssertEqual(entry.items.count, 5)
        XCTAssertTrue(entry.items.allSatisfy { $0.status == .noData && $0.usedPct == nil })

        // Every widget family produces non-empty placeholder plans without crashing.
        for family in WidgetFamilyKind.allCases {
            let plan = LayoutPolicy.plan(for: family, items: entry.items)
            XCTAssertFalse(plan.visibleItems.isEmpty, "Expected fallback items for \(family)")
        }

        // Lock screen 1x1 pinning a custom slot works even with empty cache.
        let lockEntry = WidgetEntryResolver.buildEntry(
            date: now,
            mode: .custom,
            customSlotIDs: ["codex_7d"],
            store: store,
            snapshot: nil,
            isOfflineFallback: true
        )
        let lockPlan = LayoutPolicy.plan(for: .accessoryCircular, items: lockEntry.items)
        XCTAssertEqual(lockPlan.visibleItems.map(\.code), ["X7d"])
    }

    func testWidgetOfflineFallbackPreservesCachedSnapshotAndMarksStale() {
        let store = UsageStore(userDefaults: testDefaults)
        let baseDate = Date(timeIntervalSince1970: 1_800_000_000)
        let snapshot = makeSampleSnapshot(generatedAt: baseDate, enabledIDs: ["codex_5h", "kimi_30d"])
        store.saveCachedSnapshot(snapshot, fetchedAt: baseDate)
        store.initializeSelectionIfNeeded(from: snapshot)

        // Online fresh fetch -> not offline, not stale.
        let freshEntry = WidgetEntryResolver.buildEntry(
            date: baseDate.addingTimeInterval(60),
            mode: .followApp,
            store: store,
            snapshot: snapshot,
            isOfflineFallback: false
        )
        XCTAssertTrue(freshEntry.hasCachedData)
        XCTAssertFalse(freshEntry.isOfflineFallback)
        XCTAssertFalse(freshEntry.isStale)
        XCTAssertEqual(freshEntry.updatedAt, baseDate)
        XCTAssertEqual(freshEntry.items.map(\.code), ["X5h", "K30d"])
        XCTAssertEqual(freshEntry.items.first?.usedPct, 39)

        // Network failure -> falls back to cached snapshot and marks offline + stale.
        let offlineEntry = WidgetEntryResolver.buildEntry(
            date: baseDate.addingTimeInterval(120),
            mode: .followApp,
            store: store,
            snapshot: nil,
            isOfflineFallback: true
        )
        XCTAssertTrue(offlineEntry.hasCachedData)
        XCTAssertTrue(offlineEntry.isOfflineFallback)
        XCTAssertTrue(offlineEntry.isStale)
        XCTAssertEqual(offlineEntry.updatedAt, baseDate)
        XCTAssertEqual(offlineEntry.items.map(\.code), ["X5h", "K30d"])
        XCTAssertEqual(offlineEntry.items.first?.usedPct, 39)
    }

    // MARK: - Helpers

    private func makeSampleSnapshot(
        generatedAt: Date = Date(timeIntervalSince1970: 1_800_000_000),
        stale: Bool? = nil,
        enabledIDs: [String]
    ) -> UsageSnapshot {
        let enabledSet = Set(enabledIDs)
        let items = UsageCatalog.allSlots.map { slot in
            UsageItem(
                id: slot.id,
                code: slot.code,
                vendorKey: slot.vendorKey,
                vendorLabel: slot.vendorLabel,
                windowLabel: slot.windowLabel,
                macEnabled: enabledSet.contains(slot.id),
                usedPct: 39,
                timePct: 45,
                paceLevel: .ok,
                resetsAt: generatedAt.addingTimeInterval(3 * 3_600 + 45 * 60),
                remainingSeconds: 3 * 3_600 + 45 * 60,
                updatedAt: generatedAt,
                stale: false,
                status: .ok
            )
        }
        return UsageSnapshot(
            schemaVersion: 1,
            generatedAt: generatedAt,
            timezone: "Asia/Shanghai",
            staleAfterSeconds: 900,
            stale: stale,
            items: items
        )
    }
}

private final class MockURLProtocol: URLProtocol, @unchecked Sendable {
    typealias RequestHandler = @Sendable (URLRequest) throws -> (HTTPURLResponse, Data)

    private final class HandlerStorage: @unchecked Sendable {
        private let lock = NSLock()
        private var handler: RequestHandler?

        func set(_ block: RequestHandler?) {
            lock.withLock {
                handler = block
            }
        }

        func get() -> RequestHandler? {
            lock.withLock {
                handler
            }
        }
    }

    private static let storage = HandlerStorage()

    static func setHandler(_ block: @escaping RequestHandler) {
        storage.set(block)
    }

    static func reset() {
        storage.set(nil)
    }

    override class func canInit(with request: URLRequest) -> Bool {
        true
    }

    override class func canonicalRequest(for request: URLRequest) -> URLRequest {
        request
    }

    override func startLoading() {
        guard let currentHandler = Self.storage.get() else {
            client?.urlProtocol(self, didFailWithError: URLError(.badServerResponse))
            return
        }
        do {
            let (response, data) = try currentHandler(request)
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: data)
            client?.urlProtocolDidFinishLoading(self)
        } catch {
            client?.urlProtocol(self, didFailWithError: error)
        }
    }

    override func stopLoading() {}
}
