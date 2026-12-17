import Foundation

/// Structured errors thrown by `UsageAPIClient`.
public enum UsageAPIError: Error, Equatable, Sendable {
    case invalidResponse
    case httpStatus(Int)
    case unsupportedSchemaVersion(Int)
    case decodingFailed(String)
    case networkError(String)
}

extension UsageAPIError: LocalizedError {
    public var errorDescription: String? {
        switch self {
        case .invalidResponse:
            return "服务端返回了无效响应"
        case .httpStatus(let code):
            return "服务端返回 HTTP \(code)"
        case .unsupportedSchemaVersion(let version):
            return "不支持的接口版本（schema_version: \(version)）"
        case .decodingFailed(let message):
            return "数据解析失败：\(message)"
        case .networkError(let message):
            return "网络请求失败：\(message)"
        }
    }
}

/// Async HTTP client for fetching `/usage?format=json` and updating `UsageStore`.
public struct UsageAPIClient: Sendable {
    public static let defaultTimeout: TimeInterval = 8

    public let store: UsageStore
    public let session: URLSession
    public let timeout: TimeInterval

    public init(
        store: UsageStore = UsageStore(),
        session: URLSession = .shared,
        timeout: TimeInterval = UsageAPIClient.defaultTimeout
    ) {
        self.store = store
        self.session = session
        self.timeout = timeout
    }

    /// Fetches the latest usage snapshot using `reloadIgnoringLocalCacheData` and an 8-second timeout.
    /// On success, writes the snapshot to `store` and initializes first-launch selection if needed.
    /// On failure, throws a structured `UsageAPIError` while preserving any previously cached snapshot.
    @discardableResult
    public func fetchLatest(
        url overrideURL: URL? = nil,
        now: Date = Date()
    ) async throws -> UsageSnapshot {
        let targetURL = overrideURL ?? store.endpointURL
        var request = URLRequest(
            url: targetURL,
            cachePolicy: .reloadIgnoringLocalCacheData,
            timeoutInterval: timeout
        )
        request.httpMethod = "GET"
        request.setValue("application/json", forHTTPHeaderField: "Accept")

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch {
            throw UsageAPIError.networkError(error.localizedDescription)
        }

        guard let httpResponse = response as? HTTPURLResponse else {
            throw UsageAPIError.invalidResponse
        }
        guard (200..<300).contains(httpResponse.statusCode) else {
            throw UsageAPIError.httpStatus(httpResponse.statusCode)
        }

        let snapshot: UsageSnapshot
        do {
            snapshot = try UsageSnapshot.makeJSONDecoder().decode(UsageSnapshot.self, from: data)
        } catch {
            throw UsageAPIError.decodingFailed(error.localizedDescription)
        }

        guard snapshot.schemaVersion == UsageSnapshot.supportedSchemaVersion else {
            throw UsageAPIError.unsupportedSchemaVersion(snapshot.schemaVersion)
        }

        store.saveCachedSnapshot(snapshot, fetchedAt: now)
        store.initializeSelectionIfNeeded(from: snapshot)
        return snapshot
    }
}
