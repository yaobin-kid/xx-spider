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

/// 批量并行采集：单个采集源的执行结果
struct ScrapeBatchItem: Codable, Identifiable {
    let sourceId: String
    let sourceName: String
    let group: String
    let ok: Bool
    let savedCount: Int?
    let skippedCount: Int?
    let failedCount: Int?
    let message: String?
    let error: String?

    var id: String { sourceId }
}

/// 批量并行采集结果：同站点分组串行、不同站点并行
struct ScrapeBatchResponse: Codable {
    let sourceCount: Int
    let groupCount: Int
    let concurrency: Int
    let succeeded: Int
    let failed: Int
    let savedCount: Int
    let skippedCount: Int
    let failedCount: Int
    let message: String
    let items: [ScrapeBatchItem]
}

/// 自定义采集源的一次采集日志（后端每个源只保留最近 50 条）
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

/// 跨规则采集概览的合计（某一时间范围内所有规则）
struct ScrapeOverviewTotals: Codable {
    let runCount: Int
    let listItemCount: Int
    let savedCount: Int
    let skippedCount: Int
    let tombstoneSkipped: Int
    let noMagnetSkipped: Int
    let detailFailedCount: Int
    let failedRuns: Int
    let runningRuns: Int
}

/// 单个采集规则在范围内的聚合，hasProblem 为真时列表优先展示
struct ScrapeOverviewSource: Codable, Identifiable {
    let sourceId: String
    let sourceName: String
    let enabled: Bool
    let runCount: Int
    let listItemCount: Int
    let savedCount: Int
    let skippedCount: Int
    let tombstoneSkipped: Int
    let noMagnetSkipped: Int
    let detailFailedCount: Int
    let failedRuns: Int
    let runningRuns: Int
    let lastStartedAt: String
    let lastFinishedAt: String
    let lastStatus: String
    let lastMessage: String
    let hasProblem: Bool
    let problemReason: String

    var id: String { sourceId }
}

/// 最近一次采集的单点数据，用于趋势折线图
struct ScrapeOverviewRun: Codable, Identifiable {
    let startedAt: String
    let sourceName: String
    let status: String
    let savedCount: Int
    let skippedCount: Int
    let failedCount: Int

    var id: String { startedAt + sourceName }
}

struct ScrapeLogOverviewResponse: Codable {
    let since: String
    let until: String
    let totals: ScrapeOverviewTotals
    let sources: [ScrapeOverviewSource]
    let recentRuns: [ScrapeOverviewRun]
}

/// 采集实时进度：采集接口是阻塞调用，客户端靠轮询这个快照展示进度。
struct ScrapeSourceProgress: Codable, Identifiable {
    let sourceId: String
    let sourceName: String
    let running: Bool
    let status: String
    let page: Int
    let totalPages: Int
    let processed: Int
    let totalItems: Int
    let savedCount: Int
    let skippedCount: Int
    let failedCount: Int
    let currentTitle: String
    let message: String

    var id: String { sourceId }
}

struct ScrapeProgress: Codable {
    let running: Bool
    let sourceId: String
    let status: String
    let page: Int
    let totalPages: Int
    let processed: Int
    let totalItems: Int
    let savedCount: Int
    let skippedCount: Int
    let failedCount: Int
    let currentTitle: String
    let message: String
    let startedAt: String
    let finishedAt: String
    // 批量采集时：源数量、已完成数量、站点分组数，以及按源拆分的进度
    let sourceCount: Int?
    let finishedCount: Int?
    let groupCount: Int?
    let sources: [ScrapeSourceProgress]?
}

/// 采集失败条目：详情补抓或入库失败时记录，可单独重试。
struct ScrapeFailure: Codable, Identifiable {
    let sourceId: String
    let externalId: String
    let title: String
    let detailUrl: String
    let error: String
    let attempts: Int
    let firstFailedAt: String
    let lastAttemptAt: String
    let resolved: Bool

    var id: String { "\(sourceId)-\(externalId)" }
}

struct ScrapeFailuresResponse: Codable {
    let items: [ScrapeFailure]
    let unresolvedCount: Int
}

struct ScrapeRetryResult: Codable {
    let sourceId: String
    let attempted: Int
    let savedCount: Int
    let failedCount: Int
    let resolvedCount: Int
    let message: String
    let logs: [String]
}

/// 采集源（设置页的采集源管理只需这几个字段，definition 交给网页端维护）
struct CustomSourceItem: Codable, Identifiable {
    let id: String
    let name: String
    let enabled: Bool
    /// 最近一次采集的统计（旧服务端没有该字段时为 nil）
    let lastScrape: LastScrapeSummary?
}

/// 采集源最近一次采集统计，直接展示在采集源列表上，不用点开日志。
struct LastScrapeSummary: Codable {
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
}

struct CustomSourcesResponse: Codable {
    let items: [CustomSourceItem]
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
