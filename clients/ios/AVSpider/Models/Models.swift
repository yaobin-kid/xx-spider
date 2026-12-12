import Foundation

struct UserInfo: Codable {
    let id: Int
    let username: String
    let role: String
}

struct LoginResponse: Codable {
    let token: String
    let expiresAt: String
    let user: UserInfo
}

struct SourceItem: Codable, Identifiable {
    let id: String
    let name: String
}

struct SourcesResponse: Codable {
    let items: [SourceItem]
}

struct MagnetItem: Codable, Identifiable {
    let id: Int
    let movieId: Int
    let infoHash: String
    let magnetUri: String
    let fileName: String
    let sizeText: String
    let sizeBytes: Int
    let pushedCount: Int
    let lastPushedAt: String?
    let isRecommended: Bool
}

struct MovieSummary: Codable, Identifiable {
    let id: Int
    let sourceId: String
    let externalId: String
    let title: String
    let code: String
    let releaseDate: String
    let duration: String
    let studio: String
    let rating: String
    let ratingScore: Double
    let actors: [String]
    let detailUrl: String
    let coverUrl: String
    let hasLocalCover: Bool
    let hasMagnet: Bool
    let bestMagnetId: Int?
    let isViewed: Bool
    let viewedAt: String?
    let tags: [String]
    let downloadStatus: String
    let magnetCount: Int
    let isNew: Bool?
}

struct MovieListResponse: Codable {
    let items: [MovieSummary]
    let total: Int
    let page: Int
    let size: Int
}

/// 相关推荐：matchType = code（同番号）/ title（标题相似）/ actor（同演员）/ tag（同标签）
struct SimilarMovie: Codable, Identifiable {
    let id: Int
    let sourceId: String
    let title: String
    let code: String
    let hasLocalCover: Bool
    let hasMagnet: Bool
    let magnetCount: Int
    let matchType: String
    let similarity: Double
}

struct SimilarMoviesResponse: Codable {
    let items: [SimilarMovie]
}

/// 相似影片分组：同一番号在多个采集源上的副本聚合
struct SimilarGroup: Codable, Identifiable {
    let key: String
    let matchType: String
    let code: String
    let title: String
    let items: [MovieSummary]

    var id: String { key }
}

struct SimilarGroupsResponse: Codable {
    let groups: [SimilarGroup]
    let total: Int
}

struct MovieDetail: Codable {
    let id: Int
    let sourceId: String
    let externalId: String
    let title: String
    let code: String
    let releaseDate: String
    let duration: String
    let studio: String
    let rating: String
    let ratingScore: Double
    let actors: [String]
    let detailUrl: String
    let hasLocalCover: Bool
    let hasMagnet: Bool
    let bestMagnetId: Int?
    let isViewed: Bool
    let viewedAt: String?
    let tags: [String]
    let downloadStatus: String
    let magnetCount: Int
    let magnets: [MagnetItem]
    let imageCount: Int?
    let isNew: Bool?
    let createdAt: String?
}

struct DownloadTask: Codable, Identifiable {
    let id: String
    let movieId: Int
    let movieTitle: String
    let infoHash: String
    let downloaderId: String
    let status: String
    let message: String
    let updatedAt: String
}

struct DownloadHistoryResponse: Codable {
    let items: [DownloadTask]
    let total: Int
}

struct ScrapeRunResponse: Codable {
    let savedCount: Int
    let skippedCount: Int?
    let tombstoneSkipped: Int?
    let noMagnetSkipped: Int?
    let detailFailedCount: Int?
}

/// 自定义采集源的一次采集日志（后端每个源只保留最近 10 条）
struct CustomScrapeLog: Codable, Identifiable {
    let id: Int
    let sourceId: String
    let sourceName: String
    let startedAt: String
    let finishedAt: String
    let status: String
    let listItemCount: Int
    let savedCount: Int
    let skippedCount: Int
    let tombstoneSkipped: Int
    let noMagnetSkipped: Int
    let detailFailedCount: Int
    let message: String
    let logs: [String]
}

struct CustomScrapeLogsResponse: Codable {
    let items: [CustomScrapeLog]
}

struct DownloadPurgeResponse: Codable {
    let deleted: Int
}

func statusDisplayName(_ status: String) -> String {
    switch status {
    case "not_downloaded": return "未下载"
    case "pushing": return "推送中"
    case "queued": return "已入队"
    case "downloading": return "下载中"
    case "completed": return "已完成"
    case "duplicate": return "已存在"
    case "failed": return "失败"
    default: return status
    }
}
