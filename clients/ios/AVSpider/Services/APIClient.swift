import Foundation
import SwiftUI
import UIKit
import CryptoKit

enum APIError: LocalizedError {
    case invalidUrl
    case unauthorized
    case serverError(String)

    var errorDescription: String? {
        switch self {
        case .invalidUrl: return "服务端地址格式无效"
        case .unauthorized: return "登录已过期，请重新登录"
        case .serverError(let msg): return msg
        }
    }
}

/// Lightweight on-disk response cache so the mobile client does not refetch
/// list/detail data on every launch. Pull-to-refresh passes `forceRefresh`.
final class ResponseCache {
    static let shared = ResponseCache()
    private let directory: URL

    private init() {
        let base = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first!
        directory = base.appendingPathComponent("AVSpiderResponses", isDirectory: true)
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    }

    private func fileURL(for key: String) -> URL {
        let digest = SHA256.hash(data: Data(key.utf8))
            .map { String(format: "%02x", $0) }
            .joined()
        return directory.appendingPathComponent("\(digest).json")
    }

    func load(key: String, maxAge: TimeInterval) -> Data? {
        let url = fileURL(for: key)
        guard let attrs = try? FileManager.default.attributesOfItem(atPath: url.path),
              let modified = attrs[.modificationDate] as? Date,
              Date().timeIntervalSince(modified) <= maxAge else {
            return nil
        }
        return try? Data(contentsOf: url)
    }

    /// Return stale data for offline fallback when the network request fails.
    func loadAny(key: String) -> Data? {
        try? Data(contentsOf: fileURL(for: key))
    }

    func save(key: String, data: Data) {
        try? data.write(to: fileURL(for: key), options: .atomic)
    }

    func remove(key: String) {
        try? FileManager.default.removeItem(at: fileURL(for: key))
    }

    func clearAll() {
        try? FileManager.default.removeItem(at: directory)
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
    }
}

final class CoverImageCache {
    static let shared = CoverImageCache()
    private let cache = NSCache<NSNumber, UIImage>()
    private let galleryCache = NSCache<NSString, UIImage>()

    private init() {
        cache.countLimit = 200
        galleryCache.countLimit = 400
    }

    func image(for movieId: Int) -> UIImage? {
        cache.object(forKey: NSNumber(value: movieId))
    }

    func store(_ image: UIImage, for movieId: Int) {
        cache.setObject(image, forKey: NSNumber(value: movieId))
    }

    func galleryImage(movieId: Int, index: Int) -> UIImage? {
        galleryCache.object(forKey: "\(movieId)-\(index)" as NSString)
    }

    func storeGallery(_ image: UIImage, movieId: Int, index: Int) {
        galleryCache.setObject(image, forKey: "\(movieId)-\(index)" as NSString)
    }

    func remove(movieId: Int) {
        cache.removeObject(forKey: NSNumber(value: movieId))
    }

    /// 设置页“清除缓存”用：清掉封面与剧照的内存缓存
    func clearAll() {
        cache.removeAllObjects()
        galleryCache.removeAllObjects()
    }
}

@MainActor
final class APIClient: ObservableObject {
    @Published var isAuthenticated: Bool

    private let store = KeychainStore.shared
    private let session = URLSession.shared

    init() {
        self.isAuthenticated = !store.serverUrl.isEmpty && !store.token.isEmpty
    }

    /// 设置页展示用：当前登录账号
    nonisolated var currentUsername: String { store.username }

    /// 设置页展示用：当前服务器地址
    nonisolated var currentServerUrl: String { store.serverUrl }

    func login(serverUrl: String, username: String, password: String) async throws {
        let base = serverUrl.trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard base.hasPrefix("http://") || base.hasPrefix("https://"),
              let url = URL(string: "\(base)/api/auth/login") else {
            throw APIError.invalidUrl
        }

        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: [
            "username": username.trimmingCharacters(in: .whitespacesAndNewlines),
            "password": password
        ])

        let (data, resp) = try await session.data(for: req)
        let httpResp = resp as? HTTPURLResponse
        guard let status = httpResp?.statusCode, (200..<300).contains(status) else {
            let msg = parseErrorMessage(data) ?? "账号或密码错误"
            throw APIError.serverError(msg)
        }

        let loginResp = try JSONDecoder().decode(LoginResponse.self, from: data)
        ResponseCache.shared.clearAll()
        store.serverUrl = base
        store.token = loginResp.token
        store.username = loginResp.user.username
        isAuthenticated = true
    }

    func logout() async {
        if let req = try? makeRequest(path: "/api/auth/logout", method: "POST") {
            _ = try? await session.data(for: req)
        }
        ResponseCache.shared.clearAll()
        store.clearSession()
        isAuthenticated = false
    }

    func fetchSources(forceRefresh: Bool = false) async throws -> [SourceItem] {
        let res: SourcesResponse = try await requestJSON(
            path: "/api/sources",
            cacheKey: "/api/sources",
            ttl: 600,
            forceRefresh: forceRefresh
        )
        return res.items
    }

    func fetchMovies(
        sourceId: String?,
        keyword: String?,
        viewed: String = "all",
        queued: String = "all",
        page: Int = 1,
        size: Int = 40,
        forceRefresh: Bool = false
    ) async throws -> MovieListResponse {
        var components = URLComponents()
        var queryItems = [
            URLQueryItem(name: "page", value: String(page)),
            URLQueryItem(name: "size", value: String(size))
        ]
        if let sourceId, !sourceId.isEmpty {
            queryItems.append(URLQueryItem(name: "sourceId", value: sourceId))
        }
        if let keyword, !keyword.isEmpty {
            queryItems.append(URLQueryItem(name: "keyword", value: keyword))
        }
        if viewed != "all" {
            queryItems.append(URLQueryItem(name: "viewed", value: viewed))
        }
        if queued != "all" {
            queryItems.append(URLQueryItem(name: "queued", value: queued))
        }
        components.queryItems = queryItems
        let queryStr = components.percentEncodedQuery ?? ""
        let path = "/api/movies?\(queryStr)"
        return try await requestJSON(
            path: path,
            cacheKey: path,
            ttl: 300,
            forceRefresh: forceRefresh
        )
    }

    func fetchMovieDetail(
        id: Int,
        markViewed: Bool = true,
        forceRefresh: Bool = false
    ) async throws -> MovieDetail {
        let path = "/api/movies/\(id)?markViewed=false"
        let detail: MovieDetail = try await requestJSON(
            path: path,
            cacheKey: "movie-detail-\(id)",
            ttl: 180,
            forceRefresh: forceRefresh
        )
        if markViewed {
            // 详情接口已改为可缓存读取，浏览状态通过独立接口异步标记
            Task { try? await self.markMovieViewed(id: id) }
        }
        return detail
    }

    /// 相关推荐：按番号、标题、演员、标签多维度匹配。
    func fetchSimilarMovies(
        movieId: Int,
        limit: Int = 12,
        forceRefresh: Bool = false
    ) async throws -> [SimilarMovie] {
        let path = "/api/movies/\(movieId)/similar?limit=\(limit)"
        let resp: SimilarMoviesResponse = try await requestJSON(
            path: path,
            cacheKey: "similar-movies-\(movieId)",
            ttl: 300,
            forceRefresh: forceRefresh
        )
        return resp.items
    }

    /// 相似影片板块：同番号（通常来自不同采集源）分组
    func fetchSimilarGroups(
        limit: Int = 40,
        forceRefresh: Bool = false
    ) async throws -> [SimilarGroup] {
        let path = "/api/movies/similar-groups?limit=\(limit)"
        let resp: SimilarGroupsResponse = try await requestJSON(
            path: path,
            cacheKey: "similar-groups",
            ttl: 120,
            forceRefresh: forceRefresh
        )
        return resp.groups
    }

    func deleteMovie(id: Int) async throws {
        var req = try makeRequest(path: "/api/movies/\(id)", method: "DELETE")
        let (data, resp) = try await session.data(for: req)
        try validateHTTP(resp, data: data)
        CoverImageCache.shared.remove(movieId: id)
        ResponseCache.shared.remove(key: "movie-detail-\(id)")
        ResponseCache.shared.remove(key: "similar-groups")
        ResponseCache.shared.remove(key: "similar-movies-\(id)")
    }

    private func markMovieViewed(id: Int) async throws {
        let body = try JSONSerialization.data(withJSONObject: ["viewed": true])
        let _: MovieSummary = try await requestJSON(
            path: "/api/movies/\(id)/viewed",
            method: "POST",
            body: body
        )
    }

    func fetchCoverImage(movieId: Int) async throws -> UIImage? {
        if let cached = CoverImageCache.shared.image(for: movieId) {
            return cached
        }
        let req = try makeRequest(path: "/api/movies/\(movieId)/cover")
        let (data, resp) = try await session.data(for: req)
        try validateHTTP(resp, data: data)
        guard let image = UIImage(data: data) else { return nil }
        CoverImageCache.shared.store(image, for: movieId)
        return image
    }

    func fetchMovieImage(movieId: Int, index: Int) async throws -> UIImage? {
        if let cached = CoverImageCache.shared.galleryImage(movieId: movieId, index: index) {
            return cached
        }
        let req = try makeRequest(path: "/api/movies/\(movieId)/images/\(index)")
        let (data, resp) = try await session.data(for: req)
        try validateHTTP(resp, data: data)
        guard let image = UIImage(data: data) else { return nil }
        CoverImageCache.shared.storeGallery(image, movieId: movieId, index: index)
        return image
    }

    func pushDownload(movieId: Int, magnetId: Int? = nil) async throws -> DownloadTask {
        var body: [String: Any] = ["movieId": movieId]
        if let magnetId { body["magnetId"] = magnetId }
        let bodyData = try JSONSerialization.data(withJSONObject: body)
        return try await requestJSON(path: "/api/downloads/push", method: "POST", body: bodyData)
    }

    func runScrape(sourceId: String) async throws -> ScrapeRunResponse {
        let bodyData = try JSONSerialization.data(withJSONObject: [
            "sourceId": sourceId,
            "action": "list",
            "page": 1,
            "pages": 1,
            "skipExisting": true,
            "fetchDetails": true
        ])
        return try await requestJSON(path: "/api/scrape/run", method: "POST", body: bodyData)
    }

    /// 批量采集：按站点分组并行（同站点串行，不同站点并行）。
    /// `sourceIds` 为空时后端会采集全部已启用的采集源。
    func runScrapeBatch(sourceIds: [String], pages: Int? = nil) async throws -> ScrapeBatchResponse {
        var body: [String: Any] = [
            "sourceIds": sourceIds,
            "action": "list",
            "skipExisting": true,
            "fetchDetails": true
        ]
        if let pages { body["pages"] = pages }
        let bodyData = try JSONSerialization.data(withJSONObject: body)
        return try await requestJSON(path: "/api/scrape/run-batch", method: "POST", body: bodyData)
    }

    /// 采集日志：某个自定义采集源最近几次采集的统计（解析 / 入库 / 跳过 / 墓碑跳过）
    func fetchScrapeLogs(sourceId: String, limit: Int = 50) async throws -> [CustomScrapeLog] {
        let resp: CustomScrapeLogsResponse = try await requestJSON(
            path: "/api/custom-sources/\(sourceId)/logs?limit=\(limit)"
        )
        return resp.items
    }

    /// 跨规则采集概览：传本地时区的起止时间，拿到范围内每个规则的解析/入库/跳过/失败。
    func fetchScrapeLogOverview(since: Date?, until: Date?) async throws -> ScrapeLogOverviewResponse {
        var query = URLComponents()
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        var items: [URLQueryItem] = []
        if let since {
            items.append(URLQueryItem(name: "since", value: formatter.string(from: since)))
        }
        if let until {
            items.append(URLQueryItem(name: "until", value: formatter.string(from: until)))
        }
        query.queryItems = items.isEmpty ? nil : items
        let suffix = query.percentEncodedQuery.map { "?\($0)" } ?? ""
        return try await requestJSON(path: "/api/scrape/logs/overview\(suffix)")
    }

    /// 采集实时进度：采集执行期间轮询，展示“第几页 / 第几条”。
    func fetchScrapeProgress() async throws -> ScrapeProgress {
        try await requestJSON(path: "/api/scrape/progress")
    }

    /// 失败条目队列：详情补抓或入库失败的条目。
    func fetchScrapeFailures(sourceId: String) async throws -> ScrapeFailuresResponse {
        try await requestJSON(path: "/api/custom-sources/\(sourceId)/failures")
    }

    /// 只重试失败队列里的条目，不用整源重跑。
    func retryScrapeFailures(sourceId: String) async throws -> ScrapeRetryResult {
        try await requestJSON(
            path: "/api/custom-sources/\(sourceId)/failures/retry",
            method: "POST"
        )
    }

    /// 放弃单条失败条目：移出队列并加入墓碑，后续采集/重试都不再处理。
    func abandonScrapeFailure(sourceId: String, externalId: String) async throws {
        let encoded = externalId.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? externalId
        let req = try makeRequest(
            path: "/api/custom-sources/\(sourceId)/failures/\(encoded)",
            method: "DELETE"
        )
        let (data, resp) = try await session.data(for: req)
        try validateHTTP(resp, data: data)
    }

    /// 全部放弃失败条目（同时写墓碑，避免下次采集又回到队列）。
    func abandonAllScrapeFailures(sourceId: String) async throws -> Int {
        let req = try makeRequest(
            path: "/api/custom-sources/\(sourceId)/failures",
            method: "DELETE"
        )
        let (data, resp) = try await session.data(for: req)
        try validateHTTP(resp, data: data)
        struct AbandonResult: Decodable { let abandoned: Int }
        return try JSONDecoder().decode(AbandonResult.self, from: data).abandoned
    }

    /// 采集源列表（设置页的采集源管理用）
    func fetchCustomSources(forceRefresh: Bool = false) async throws -> [CustomSourceItem] {
        let resp: CustomSourcesResponse = try await requestJSON(
            path: "/api/custom-sources",
            cacheKey: "/api/custom-sources",
            ttl: 60,
            forceRefresh: forceRefresh
        )
        return resp.items
    }

    /// 启用 / 禁用某个自定义采集源
    func updateCustomSourceEnabled(sourceId: String, enabled: Bool) async throws {
        let body = try JSONSerialization.data(withJSONObject: ["enabled": enabled])
        var req = try makeRequest(path: "/api/custom-sources/\(sourceId)", method: "PUT", body: body)
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let (data, resp) = try await session.data(for: req)
        try validateHTTP(resp, data: data)
        ResponseCache.shared.remove(key: "/api/custom-sources")
        ResponseCache.shared.remove(key: "/api/sources")
    }

    /// 设置页专用：修改服务器地址（已登录状态下直接切换，不重新登录）
    nonisolated func updateServerUrl(_ url: String) throws {
        let base = url.trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard base.hasPrefix("http://") || base.hasPrefix("https://"),
              URL(string: base) != nil else {
            throw APIError.invalidUrl
        }
        store.serverUrl = base
        ResponseCache.shared.clearAll()
    }

    /// 清空本地缓存：响应缓存 + 封面/剧照内存缓存
    nonisolated func clearCaches() {
        ResponseCache.shared.clearAll()
        CoverImageCache.shared.clearAll()
    }

    func fetchDownloadHistory() async throws -> [DownloadTask] {
        let res: DownloadHistoryResponse = try await requestJSON(path: "/api/downloads/history?page=1&size=50")
        return res.items
    }

    func clearFailedDownloads() async throws -> Int {
        let res: DownloadPurgeResponse = try await requestJSON(
            path: "/api/downloads/history/failed",
            method: "DELETE"
        )
        return res.deleted
    }

    private func makeRequest(path: String, method: String = "GET", body: Data? = nil) throws -> URLRequest {
        guard let url = URL(string: "\(store.serverUrl)\(path)") else {
            throw APIError.invalidUrl
        }
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.timeoutInterval = 45
        if !store.token.isEmpty {
            req.setValue("Bearer \(store.token)", forHTTPHeaderField: "Authorization")
        }
        if let body {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = body
        }
        return req
    }

    private func validateHTTP(_ resp: URLResponse, data: Data) throws {
        guard let httpResp = resp as? HTTPURLResponse else {
            throw APIError.serverError("网络响应异常")
        }
        if httpResp.statusCode == 401 {
            store.clearSession()
            isAuthenticated = false
            throw APIError.unauthorized
        }
        guard (200..<300).contains(httpResp.statusCode) else {
            throw APIError.serverError(parseErrorMessage(data) ?? "请求失败 (\(httpResp.statusCode))")
        }
    }

    private func requestJSON<T: Decodable>(
        path: String,
        method: String = "GET",
        body: Data? = nil,
        cacheKey: String? = nil,
        ttl: TimeInterval = 300,
        forceRefresh: Bool = false
    ) async throws -> T {
        if let cacheKey, !forceRefresh,
           let cached = ResponseCache.shared.load(key: cacheKey, maxAge: ttl),
           let decoded = try? JSONDecoder().decode(T.self, from: cached) {
            return decoded
        }
        let req = try makeRequest(path: path, method: method, body: body)
        do {
            let (data, resp) = try await session.data(for: req)
            try validateHTTP(resp, data: data)
            if let cacheKey {
                ResponseCache.shared.save(key: cacheKey, data: data)
            }
            return try JSONDecoder().decode(T.self, from: data)
        } catch {
            // 认证失效必须让用户重新登录，不能用旧缓存掩盖
            if case APIError.unauthorized = error {
                throw error
            }
            // 网络失败时回退到本地缓存（即使已过期），保证弱网/离线仍能展示
            if let cacheKey,
               let stale = ResponseCache.shared.loadAny(key: cacheKey),
               let decoded = try? JSONDecoder().decode(T.self, from: stale) {
                return decoded
            }
            throw error
        }
    }

    private func parseErrorMessage(_ data: Data) -> String? {
        (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["detail"] as? String
    }
}
