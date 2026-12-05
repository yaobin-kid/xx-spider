import Foundation
import SwiftUI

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

@MainActor
final class APIClient: ObservableObject {
    @Published var isAuthenticated: Bool

    private let store = KeychainStore.shared
    private let session = URLSession.shared

    init() {
        self.isAuthenticated = !store.serverUrl.isEmpty && !store.token.isEmpty
    }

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
        store.serverUrl = base
        store.token = loginResp.token
        store.username = loginResp.user.username
        isAuthenticated = true
    }

    func logout() async {
        if let req = try? makeRequest(path: "/api/auth/logout", method: "POST") {
            _ = try? await session.data(for: req)
        }
        store.clearSession()
        isAuthenticated = false
    }

    func fetchSources() async throws -> [SourceItem] {
        let res: SourcesResponse = try await requestJSON(path: "/api/sources")
        return res.items
    }

    func fetchMovies(sourceId: String?, keyword: String?) async throws -> [MovieSummary] {
        var components = URLComponents()
        var queryItems = [
            URLQueryItem(name: "page", value: "1"),
            URLQueryItem(name: "size", value: "50")
        ]
        if let sourceId, !sourceId.isEmpty {
            queryItems.append(URLQueryItem(name: "sourceId", value: sourceId))
        }
        if let keyword, !keyword.isEmpty {
            queryItems.append(URLQueryItem(name: "keyword", value: keyword))
        }
        components.queryItems = queryItems
        let queryStr = components.percentEncodedQuery ?? ""
        let res: MovieListResponse = try await requestJSON(path: "/api/movies?\(queryStr)")
        return res.items
    }

    func fetchMovieDetail(id: Int) async throws -> MovieDetail {
        try await requestJSON(path: "/api/movies/\(id)")
    }

    func fetchCoverData(movieId: Int) async throws -> Data {
        let req = try makeRequest(path: "/api/movies/\(movieId)/cover")
        let (data, resp) = try await session.data(for: req)
        try validateHTTP(resp, data: data)
        return data
    }

    func fetchDetailHTML(movieId: Int) async throws -> String {
        let req = try makeRequest(path: "/api/movies/\(movieId)/detail-page")
        let (data, resp) = try await session.data(for: req)
        try validateHTTP(resp, data: data)
        return String(data: data, encoding: .utf8) ?? ""
    }

    func pushDownload(movieId: Int, magnetId: Int? = nil) async throws -> DownloadTask {
        var body: [String: Any] = ["movieId": movieId]
        if let magnetId { body["magnetId"] = magnetId }
        let bodyData = try JSONSerialization.data(withJSONObject: body)
        return try await requestJSON(path: "/api/downloads/push", method: "POST", body: bodyData)
    }

    func fetchDownloadHistory() async throws -> [DownloadTask] {
        let res: DownloadHistoryResponse = try await requestJSON(path: "/api/downloads/history?page=1&size=50")
        return res.items
    }

    private func makeRequest(path: String, method: String = "GET", body: Data? = nil) throws -> URLRequest {
        guard let url = URL(string: "\(store.serverUrl)\(path)") else {
            throw APIError.invalidUrl
        }
        var req = URLRequest(url: url)
        req.httpMethod = method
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
        body: Data? = nil
    ) async throws -> T {
        let req = try makeRequest(path: path, method: method, body: body)
        let (data, resp) = try await session.data(for: req)
        try validateHTTP(resp, data: data)
        return try JSONDecoder().decode(T.self, from: data)
    }

    private func parseErrorMessage(_ data: Data) -> String? {
        (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["detail"] as? String
    }
}
