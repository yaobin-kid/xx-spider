"""Pydantic schemas for Core Server APIs and plugin contracts."""

from __future__ import annotations

from typing import Any, List, Literal
from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


class ChangePasswordRequest(BaseModel):
    oldPassword: str = Field(..., min_length=1)
    newPassword: str = Field(..., min_length=6, max_length=256)


class UserInfo(BaseModel):
    id: int
    username: str
    role: str


class LoginResponse(BaseModel):
    token: str
    expiresAt: str
    user: UserInfo


class MagnetOut(BaseModel):
    id: int
    movieId: int
    infoHash: str
    magnetUri: str
    fileName: str
    sizeText: str
    sizeBytes: int
    pushedCount: int
    lastPushedAt: str | None = None
    isRecommended: bool = False


class MovieSummaryOut(BaseModel):
    id: int
    sourceId: str
    # 采集源展示名（客户端直接显示，避免只看到 source_id）
    sourceName: str = ""
    externalId: str
    title: str
    code: str = ""
    releaseDate: str = ""
    duration: str = ""
    studio: str = ""
    rating: str = ""
    ratingScore: float = 0.0
    actors: list[str] = Field(default_factory=list)
    detailUrl: str
    coverUrl: str
    hasLocalCover: bool
    hasLocalDetail: bool
    hasMagnet: bool = False
    bestMagnetId: int | None = None
    isViewed: bool = False
    viewedAt: str | None = None
    tags: list[str]
    downloadStatus: str
    magnetCount: int = 0
    isNew: bool = False
    createdAt: str
    updatedAt: str


class MovieDetailOut(MovieSummaryOut):
    detailLocalPath: str
    coverLocalPath: str
    imageCount: int = 0
    magnets: list[MagnetOut] = Field(default_factory=list)


class MovieListResponse(BaseModel):
    items: list[MovieSummaryOut]
    total: int
    page: int
    size: int


class SimilarMovieOut(MovieSummaryOut):
    """相似影片：附带匹配方式与相似度，便于前端标注“同番号 / 标题相似”。"""

    # code（同番号）/ title（标题相似）
    matchType: str = "title"
    similarity: float = 0.0


class SimilarMoviesResponse(BaseModel):
    items: list[SimilarMovieOut] = Field(default_factory=list)


class SimilarGroupOut(BaseModel):
    """一组相似影片（当前按归一化番号分组，跨采集源）。"""

    key: str
    matchType: str = "code"
    code: str = ""
    title: str = ""
    items: list[MovieSummaryOut] = Field(default_factory=list)


class SimilarGroupsResponse(BaseModel):
    groups: list[SimilarGroupOut] = Field(default_factory=list)
    total: int = 0


class MarkViewedRequest(BaseModel):
    viewed: bool = True


class DownloadPushRequest(BaseModel):
    movieId: int
    magnetId: int | None = None
    magnetUri: str | None = None
    downloaderId: str | None = None
    savePath: str | None = None


class DownloadTaskOut(BaseModel):
    id: str
    movieId: int
    movieTitle: str = ""
    magnetId: int
    infoHash: str
    magnetUri: str = ""
    downloaderId: str
    externalTaskId: str
    status: str
    message: str
    createdAt: str
    updatedAt: str


class DownloadHistoryResponse(BaseModel):
    items: list[DownloadTaskOut]
    total: int
    page: int
    size: int


class DownloadPurgeResponse(BaseModel):
    deleted: int


class CfBypassConfig(BaseModel):
    enabled: bool = False
    solverUrl: str = ""
    cookies: dict[str, str] = Field(default_factory=dict)
    userAgent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    retries: int = 2


class SiteCookiePayload(BaseModel):
    name: str = ""
    # 可填 example.com 或完整网址；自动匹配该域及其子域
    domain: str
    cookie: str
    enabled: bool = True


class NetworkSettingsPayload(BaseModel):
    proxyUrl: str = ""
    timeoutMs: int = 20000
    cfBypass: CfBypassConfig = Field(default_factory=CfBypassConfig)
    siteProxies: dict[str, str] = Field(default_factory=dict)
    defaultDownloaderId: str = "mock_downloader"
    defaultSavePath: str = "/downloads/media"
    autoScrapeEnabled: bool = True
    autoScrapeTime: str = "03:00"
    # 批量采集时同时执行的站点分组数上限（同域名始终串行，不占额外并发）
    scrapeConcurrency: int = 3
    lastAutoScrapeAt: str = ""
    lastAutoScrapeMessage: str = ""


class NetworkTestRequest(BaseModel):
    proxyUrl: str | None = None
    solverUrl: str | None = None
    testUrl: str = "https://www.gstatic.com/generate_204"


class PluginUpdatePayload(BaseModel):
    enabled: bool | None = None
    config: dict[str, Any] = Field(default_factory=dict)


class ScrapeRunRequest(BaseModel):
    sourceId: str
    action: Literal["list", "detail"] = "list"
    category: str = "latest"
    keyword: str = ""
    page: int = 1
    pages: int | None = None
    externalId: str = ""
    fetchDetails: bool = True
    skipExisting: bool = True


class ScrapeRunBatchRequest(BaseModel):
    """批量采集：按站点根地址分组，同站串行、异站并行。"""

    # 为空时采集全部已启用的自定义采集源
    sourceIds: list[str] = Field(default_factory=list)
    action: Literal["list", "detail"] = "list"
    keyword: str = ""
    pages: int | None = None
    fetchDetails: bool = True
    skipExisting: bool = True


class IngestMagnetItem(BaseModel):
    uri: str
    name: str = ""
    sizeText: str = ""
    sizeBytes: int = 0


class IngestMovieRequest(BaseModel):
    sourceId: str = "browser_ingest"
    externalId: str
    title: str
    code: str = ""
    releaseDate: str = ""
    duration: str = ""
    studio: str = ""
    rating: str = ""
    ratingScore: float = 0.0
    actors: list[str] = Field(default_factory=list)
    detailUrl: str = ""
    detailHtml: str = ""
    coverUrl: str = ""
    coverReferer: str = ""
    tags: list[str] = Field(default_factory=list)
    magnets: list[IngestMagnetItem] = Field(default_factory=list)
    pushDownload: bool = False


# ---------------------------------------------------------------------------
# 自定义采集源（可视化分步配置的通用采集器）
# ---------------------------------------------------------------------------


class FieldRule(BaseModel):
    """One CSS extraction rule: selector + attribute + optional regex cleanup."""

    selector: str = ""
    # text / href / src / title / data-src / 任意属性名
    attr: str = "text"
    multiple: bool = False
    regex: str = ""
    group: int = 1
    # None 表示自动：href/src 视为相对 URL 自动拼接，text 不拼接
    url: bool | None = None
    # 提取后再解码：base64（部分站点把地址编码后放进属性里）
    decode: Literal["", "base64"] = ""
    default: str = ""


class ListConfig(BaseModel):
    urlTemplate: str = ""
    firstPageUrl: str = ""
    searchUrlTemplate: str = ""
    itemSelector: str = ""
    fields: dict[str, FieldRule] = Field(default_factory=dict)
    hasMoreSelector: str = ""
    nextUrlSelector: str = ""
    maxPages: int = 1


class MagnetVar(BaseModel):
    """Template variable for magnet request URL/body; supports API parameter harvesting."""

    name: str
    # detail-html / detail-field / list-field / fixed / random / now
    source: Literal["detail-html", "detail-field", "list-field", "fixed", "random", "now"] = "fixed"
    regex: str = ""
    group: int = 1
    field: str = ""
    value: Any = ""
    min: int = 1
    max: int = 1000


class MagnetRequest(BaseModel):
    urlTemplate: str = ""
    method: Literal["GET", "POST"] = "GET"
    headers: dict[str, str] = Field(default_factory=dict)
    body: dict[str, Any] = Field(default_factory=dict)


class MagnetRule(BaseModel):
    """一条磁力提取规则：选择器 → 属性 → 正则 → 解码。

    同一站点可能同时存在明文磁力链接和 base64 编码（如 onclick）两种写法，
    配置多条规则后按顺序尝试，结果合并去重。
    """

    selector: str = ""
    attr: str = "href"
    regex: str = ""
    decode: Literal["", "base64"] = ""


class MagnetConfig(BaseModel):
    mode: Literal["html", "ajax-html", "json"] = "html"
    request: MagnetRequest = Field(default_factory=MagnetRequest)
    vars: list[MagnetVar] = Field(default_factory=list)
    itemSelector: str = ""
    magnetSelector: str = "a[href^='magnet:']"
    # 从元素的哪个属性取值（磁力常藏在 onclick / data-* 里）
    magnetAttr: str = "href"
    # 取值后再用正则截取（如 copyToClipboard\('([^']+)'\)）
    magnetRegex: str = ""
    # 正则截取后再解码：base64
    magnetDecode: Literal["", "base64"] = ""
    # 附加规则：与上面的基础规则一起按顺序尝试（兼容多种磁力写法）
    rules: list[MagnetRule] = Field(default_factory=list)
    nameSelector: str = ""
    sizeSelector: str = ""
    dateSelector: str = ""
    itemsPath: str = ""
    magnetPath: str = "magnet"
    namePath: str = "name"
    sizePath: str = "size"
    sizeBytesPath: str = "sizeBytes"


class ClickStep(BaseModel):
    """渲染后的一条点击规则：按顺序执行，全部执行完才取最终 DOM。"""

    # 要点击的元素选择器（按钮 / 标签）
    selector: str = ""
    # 点击后等待多少毫秒，给 JS 插入内容留时间
    waitMs: int = 800
    # 这条规则执行完后的休眠毫秒数，用于逐级加载的场景
    sleepMs: int = 0


class GalleryConfig(BaseModel):
    """详情剧照：很多站点要点击按钮后才由 JS 动态插入，静态 HTML 里没有 img。

    处理顺序（mode=auto 时）：
    1. 详情页静态 HTML 用 selector 取（原有行为，留空则不取）；
    2. 从详情页 <script> 里用 scriptRegex 正则兜底（图片数组常写在这里）；
    3. 以上都为空时，请求 request.urlTemplate 指向的剧照接口，按 HTML 或 JSON 解析。
    任一步取到结果就返回，避免多余请求。
    """

    enabled: bool = True
    # html 只解析详情页；ajax-html / json 只请求接口；auto 按上面的顺序兜底
    mode: Literal["html", "ajax-html", "json", "auto"] = "auto"
    # 剧照的 CSS 选择器/属性统一用 detail.fields["galleryUrls"]（FieldRule）配置，
    # 这里不再重复一份，避免两处规则不一致。
    # 剧照接口（复用磁力的请求模板与参数提取机制）
    request: MagnetRequest = Field(default_factory=MagnetRequest)
    vars: list[MagnetVar] = Field(default_factory=list)
    # 接口返回 JSON 时：图片数组路径 / 单张图片字段
    itemsPath: str = ""
    imagePath: str = ""
    # 从 <script> 里兜底提取图片地址的正则（分组 1），留空用内置默认
    scriptRegex: str = ""


class DetailConfig(BaseModel):
    enabled: bool = True
    urlTemplate: str = ""
    # 渲染后自动点击：打开详情页后按顺序执行，全部执行完才取最终 DOM，
    # 再用这个 DOM 跑各字段的 CSS 选择器。与剧照无关，剧照也吃同一份 DOM。
    clicks: list[ClickStep] = Field(default_factory=list)
    # JS 预处理：渲染完成后先在页面里执行这段 JS（可 await）改写 DOM，
    # 例如合并节点、改写属性、补出选择器能命中的结构，执行完再取最终 HTML。
    # 因为要真实执行 JS，此功能只能用 Playwright 渲染。
    script: str = ""
    fields: dict[str, FieldRule] = Field(default_factory=dict)
    magnets: MagnetConfig = Field(default_factory=MagnetConfig)
    gallery: GalleryConfig = Field(default_factory=GalleryConfig)


class CustomNetworkConfig(BaseModel):
    useProxy: bool = True
    useFlareSolverr: bool = True
    # 封面/剧照下载通道：
    # auto   跟随站点代理设置（站点用代理则代理优先）
    # direct 始终直连
    # proxy  始终走代理
    # 无论选哪种，失败都会自动换另一条通道兜底重试
    mediaProxyMode: Literal["auto", "direct", "proxy"] = "auto"
    # 始终用浏览器渲染页面，适用于内容由 JS 动态生成、直接请求只有空壳的站点
    forceRender: bool = False
    # 渲染引擎：auto（Playwright 优先，失败退回 FlareSolverr）/ flaresolverr / playwright
    renderEngine: str = "auto"
    cookie: str = ""
    userAgent: str = ""
    headers: dict[str, str] = Field(default_factory=dict)
    retries: int = 2
    timeoutSec: int = 25


class BehaviorConfig(BaseModel):
    """Human-like pacing to avoid triggering anti-bot rate limits."""

    minDelayMs: int = 800
    maxDelayMs: int = 2200
    pageDelayMs: int = 2500
    requestsPerMinute: int = 20
    maxPagesPerRun: int = 5


class TextReplaceRule(BaseModel):
    """文本清洗规则：把采集结果里的广告/前后缀替换掉。

    regex=True 时 pattern 按正则处理，否则按普通字符串替换。
    """

    pattern: str = ""
    replacement: str = ""
    regex: bool = True


class CustomSourceDefinition(BaseModel):
    baseUrl: str = ""
    list: ListConfig = Field(default_factory=ListConfig)
    detail: DetailConfig = Field(default_factory=DetailConfig)
    network: CustomNetworkConfig = Field(default_factory=CustomNetworkConfig)
    behavior: BehaviorConfig = Field(default_factory=BehaviorConfig)
    # 对所有文本字段生效的清洗规则（标题、片商、演员等），不处理 URL
    # 注意：类体内有名为 list 的字段，会遮蔽内置 list，
    # 所以这里用 List 注解 + lambda 工厂（直接写 list 会被解析成 FieldInfo）
    cleanup: List[TextReplaceRule] = Field(default_factory=lambda: [])
    # 番号归一化规则：按顺序改写番号后统一转大写，用于把 fc2-ppv-5015048
    # 和 fc2-5015048 这类同一部作品的不同写法收敛成同一个番号再入库/判重。
    codeNormalize: List[TextReplaceRule] = Field(default_factory=lambda: [])


class CustomSourcePayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    enabled: bool = True
    definition: CustomSourceDefinition = Field(default_factory=CustomSourceDefinition)


class CustomSourceUpdatePayload(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    enabled: bool | None = None
    definition: CustomSourceDefinition | None = None


class CustomScrapeLogOut(BaseModel):
    """单次自定义采集的执行日志（每个采集源只保留最近 50 条）。"""

    id: int
    sourceId: str
    sourceName: str = ""
    startedAt: str = ""
    finishedAt: str = ""
    status: str = "ok"
    listItemCount: int = 0
    savedCount: int = 0
    skippedCount: int = 0
    tombstoneSkipped: int = 0
    noMagnetSkipped: int = 0
    detailFailedCount: int = 0
    message: str = ""
    logs: list[str] = Field(default_factory=list)


class CustomScrapeLogsResponse(BaseModel):
    items: list[CustomScrapeLogOut] = Field(default_factory=list)


class ScrapeOverviewTotals(BaseModel):
    """范围内所有规则合计。"""

    runCount: int = 0
    listItemCount: int = 0
    savedCount: int = 0
    skippedCount: int = 0
    tombstoneSkipped: int = 0
    noMagnetSkipped: int = 0
    detailFailedCount: int = 0
    failedRuns: int = 0
    runningRuns: int = 0


class ScrapeOverviewSource(BaseModel):
    """单个采集规则在范围内的聚合统计与异常标记。"""

    sourceId: str
    sourceName: str = ""
    enabled: bool = True
    runCount: int = 0
    listItemCount: int = 0
    savedCount: int = 0
    skippedCount: int = 0
    tombstoneSkipped: int = 0
    noMagnetSkipped: int = 0
    detailFailedCount: int = 0
    failedRuns: int = 0
    runningRuns: int = 0
    lastStartedAt: str = ""
    lastFinishedAt: str = ""
    lastStatus: str = ""
    lastMessage: str = ""
    # True 表示“采集失败 / 有失败条目 / 范围内完全没跑”，列表里优先展示
    hasProblem: bool = False
    problemReason: str = ""


class ScrapeOverviewRun(BaseModel):
    """最近一次采集的单点数据，用于客户端画趋势折线。"""

    startedAt: str = ""
    sourceName: str = ""
    status: str = ""
    savedCount: int = 0
    skippedCount: int = 0
    failedCount: int = 0


class ScrapeLogOverviewResponse(BaseModel):
    since: str = ""
    until: str = ""
    totals: ScrapeOverviewTotals = Field(default_factory=ScrapeOverviewTotals)
    sources: list[ScrapeOverviewSource] = Field(default_factory=list)
    recentRuns: list[ScrapeOverviewRun] = Field(default_factory=list)


class ScrapeSourceProgressOut(BaseModel):
    """单个采集源的实时进度（批量并行采集时按源展示）。"""

    sourceId: str = ""
    sourceName: str = ""
    running: bool = False
    status: str = "idle"
    page: int = 0
    totalPages: int = 0
    processed: int = 0
    totalItems: int = 0
    savedCount: int = 0
    skippedCount: int = 0
    failedCount: int = 0
    currentTitle: str = ""
    message: str = ""


class ScrapeProgressOut(BaseModel):
    """采集实时进度快照：采集接口是阻塞调用，前端靠轮询它展示进度。"""

    running: bool = False
    sourceId: str = ""
    # running / ok / error / idle
    status: str = "idle"
    page: int = 0
    totalPages: int = 0
    processed: int = 0
    totalItems: int = 0
    savedCount: int = 0
    skippedCount: int = 0
    failedCount: int = 0
    currentTitle: str = ""
    message: str = ""
    startedAt: str = ""
    finishedAt: str = ""
    # 批量采集时：参与采集的源数量、已完成数量、站点分组数
    sourceCount: int = 0
    finishedCount: int = 0
    groupCount: int = 0
    # 按源拆分的进度，单源采集时只有一条
    sources: list[ScrapeSourceProgressOut] = Field(default_factory=list)


class ScrapeBatchResponse(BaseModel):
    """批量并行采集结果：每个源一条明细。"""

    sourceCount: int = 0
    groupCount: int = 0
    concurrency: int = 1
    succeeded: int = 0
    failed: int = 0
    savedCount: int = 0
    skippedCount: int = 0
    failedCount: int = 0
    message: str = ""
    items: list[dict[str, Any]] = Field(default_factory=list)


class ScrapeFailureOut(BaseModel):
    """采集失败条目：详情补抓或入库失败时记录，可单独重试。"""

    sourceId: str
    externalId: str
    title: str = ""
    detailUrl: str = ""
    error: str = ""
    attempts: int = 0
    firstFailedAt: str = ""
    lastAttemptAt: str = ""
    resolved: bool = False


class ScrapeFailuresResponse(BaseModel):
    items: list[ScrapeFailureOut] = Field(default_factory=list)
    unresolvedCount: int = 0


class TombstoneOut(BaseModel):
    """墓碑记录：手动删除过的影片，采集时会被跳过。"""

    sourceId: str
    sourceName: str = ""
    externalId: str
    title: str = ""
    # 番号：跨采集源识别同一部影片，比外部 ID 更准确
    code: str = ""
    deletedAt: str = ""


class TombstoneListResponse(BaseModel):
    items: list[TombstoneOut] = Field(default_factory=list)
    total: int = 0


class NormalizeCodesRequest(BaseModel):
    """存量番号按规则重写：sourceId 为空时用所有自定义源的规则合集。"""

    sourceId: str | None = None
    # True 只统计可改写的条数，不落库
    dryRun: bool = False


class ScrapeRetryResponse(BaseModel):
    sourceId: str = ""
    attempted: int = 0
    savedCount: int = 0
    failedCount: int = 0
    resolvedCount: int = 0
    message: str = ""
    logs: list[str] = Field(default_factory=list)


class CustomLintRequest(BaseModel):
    definition: CustomSourceDefinition


class CustomLintItem(BaseModel):
    # error 表示规则基本跑不起来，warning 表示能跑但大概率拿不到想要的结果
    level: Literal["error", "warning"] = "warning"
    field: str = ""
    message: str = ""


class CustomLintResponse(BaseModel):
    ok: bool = True
    items: list[CustomLintItem] = Field(default_factory=list)


class CustomFetchHtmlRequest(BaseModel):
    url: str = ""
    definition: CustomSourceDefinition | None = None


class CustomTestListRequest(BaseModel):
    definition: CustomSourceDefinition
    page: int = 1
    url: str = ""


class CustomTestDetailRequest(BaseModel):
    definition: CustomSourceDefinition
    detailUrl: str = ""
    listItem: dict[str, Any] = Field(default_factory=dict)


class CustomTestResult(BaseModel):
    ok: bool
    message: str = ""
    itemCount: int = 0
    hasMore: bool = False
    items: list[dict[str, Any]] = Field(default_factory=list)
    fields: dict[str, Any] = Field(default_factory=dict)
    magnets: list[dict[str, Any]] = Field(default_factory=list)
    missingFields: list[str] = Field(default_factory=list)
    html: str = ""
