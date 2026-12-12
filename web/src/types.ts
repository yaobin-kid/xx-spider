export interface UserInfo {
  id: number;
  username: string;
  role: string;
}

export interface LoginResponse {
  token: string;
  expiresAt: string;
  user: UserInfo;
}

export interface MagnetItem {
  id: number;
  movieId: number;
  infoHash: string;
  magnetUri: string;
  fileName: string;
  sizeText: string;
  sizeBytes: number;
  pushedCount: number;
  lastPushedAt: string | null;
  isRecommended?: boolean;
}

export interface MovieSummary {
  id: number;
  sourceId: string;
  externalId: string;
  title: string;
  code: string;
  releaseDate: string;
  duration: string;
  studio: string;
  rating: string;
  ratingScore: number;
  actors: string[];
  detailUrl: string;
  coverUrl: string;
  hasLocalCover: boolean;
  hasLocalDetail: boolean;
  hasMagnet: boolean;
  bestMagnetId: number | null;
  isViewed: boolean;
  viewedAt: string | null;
  tags: string[];
  downloadStatus: string;
  magnetCount: number;
  isNew?: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface MovieDetail extends MovieSummary {
  detailLocalPath: string;
  coverLocalPath: string;
  magnets: MagnetItem[];
}

export interface MovieListResponse {
  items: MovieSummary[];
  total: number;
  page: number;
  size: number;
}

export interface DownloadTask {
  id: string;
  movieId: number;
  movieTitle: string;
  magnetId: number;
  infoHash: string;
  magnetUri: string;
  downloaderId: string;
  externalTaskId: string;
  status: string;
  message: string;
  createdAt: string;
  updatedAt: string;
}

export interface DownloadHistoryResponse {
  items: DownloadTask[];
  total: number;
  page: number;
  size: number;
}

export interface PluginSchemaField {
  key: string;
  label: string;
  type: "text" | "password" | "number" | "boolean";
  placeholder?: string;
  helpText?: string;
}

export interface PluginItem {
  kind: "scraper" | "downloader";
  id: string;
  manifest: {
    id: string;
    name: string;
    version: string;
    domains?: string[];
    requiresProxy?: boolean;
    requiresCfBypass?: boolean;
    configSchema?: PluginSchemaField[];
  };
  enabled: boolean;
  config: Record<string, unknown>;
}

export interface NetworkSettings {
  proxyUrl: string;
  proxyUrlConfigured?: boolean;
  timeoutMs: number;
  cfBypass: {
    enabled: boolean;
    solverUrl: string;
    solverUrlConfigured?: boolean;
    cookies: Record<string, string>;
    cookiesConfigured?: boolean;
    userAgent: string;
    retries: number;
  };
  siteProxies: Record<string, string>;
  defaultDownloaderId: string;
  defaultSavePath: string;
  autoScrapeEnabled: boolean;
  autoScrapeTime: string;
  autoScrapeSourceId: string;
  autoScrapePages: number;
  lastAutoScrapeAt: string;
  lastAutoScrapeMessage: string;
}

export interface NetworkTestResult {
  ok: boolean;
  latencyMs: number;
  message: string;
  statusCode?: number;
  version?: string;
}

export interface FieldRule {
  selector: string;
  attr: string;
  multiple?: boolean;
  regex?: string;
  group?: number;
  url?: boolean | null;
  default?: string;
  decode?: "" | "base64";
}

export interface MagnetVar {
  name: string;
  source: "detail-html" | "detail-field" | "list-field" | "fixed" | "random" | "now";
  regex?: string;
  group?: number;
  field?: string;
  value?: string | number;
  min?: number;
  max?: number;
}

export interface MagnetRule {
  selector: string;
  attr: string;
  regex: string;
  decode: "" | "base64";
}

export interface MagnetConfig {
  mode: "html" | "ajax-html" | "json";
  request: {
    urlTemplate: string;
    method: "GET" | "POST";
    headers: Record<string, string>;
    body: Record<string, unknown>;
  };
  vars: MagnetVar[];
  itemSelector: string;
  magnetSelector: string;
  magnetAttr?: string;
  magnetRegex?: string;
  magnetDecode?: "" | "base64";
  rules?: MagnetRule[];
  nameSelector: string;
  sizeSelector: string;
  dateSelector: string;
  itemsPath: string;
  magnetPath: string;
  namePath: string;
  sizePath: string;
  sizeBytesPath: string;
}

export interface TextReplaceRule {
  pattern: string;
  replacement: string;
  regex: boolean;
}

/** 渲染后的一条点击规则：按顺序执行，全部执行完才取最终 DOM。 */
export interface ClickStep {
  selector: string;
  // 点击后等待毫秒（给 JS 插入内容）
  waitMs: number;
  // 该规则执行完后的休眠毫秒
  sleepMs: number;
}

/** 详情剧照：站点常要点击按钮才由 JS 插入，或单独走接口返回。 */
export interface GalleryConfig {
  enabled: boolean;
  // auto 依次尝试：剧照规则（详情页 HTML）→ script 正则 → 剧照接口
  mode: "html" | "ajax-html" | "json" | "auto";
  // CSS 选择器/属性统一用 detail.fields["galleryUrls"]（FieldRule），这里不重复
  request: {
    urlTemplate: string;
    method: "GET" | "POST";
    headers: Record<string, string>;
    body: Record<string, unknown>;
  };
  vars: MagnetVar[];
  itemsPath: string;
  imagePath: string;
  scriptRegex: string;
  // 渲染后自动点击：可配多条，按顺序执行（FlareSolverr 不支持）
  clicks: ClickStep[];
  clickSelector: string;
  clickWaitMs: number;
}

export interface CustomDefinition {
  baseUrl: string;
  cleanup?: TextReplaceRule[];
  list: {
    urlTemplate: string;
    firstPageUrl: string;
    searchUrlTemplate: string;
    itemSelector: string;
    fields: Record<string, FieldRule>;
    hasMoreSelector: string;
    nextUrlSelector: string;
    maxPages: number;
  };
  detail: {
    enabled: boolean;
    urlTemplate: string;
    fields: Record<string, FieldRule>;
    magnets: MagnetConfig;
    // 老规则的 JSON 里可能没有这一段，读取时按默认值兜底
    gallery?: GalleryConfig;
  };
  network: {
    useProxy: boolean;
    useFlareSolverr: boolean;
    mediaProxyMode?: "auto" | "direct" | "proxy";
    forceRender?: boolean;
    renderEngine?: "auto" | "flaresolverr" | "playwright";
    cookie: string;
    userAgent: string;
    headers: Record<string, string>;
    retries: number;
    timeoutSec: number;
  };
  behavior: {
    minDelayMs: number;
    maxDelayMs: number;
    pageDelayMs: number;
    requestsPerMinute: number;
    maxPagesPerRun: number;
  };
}

export interface CustomSource {
  id: string;
  name: string;
  enabled: boolean;
  definition: CustomDefinition;
  createdAt: string;
  updatedAt: string;
}

export interface CustomScrapeLog {
  id: number;
  sourceId: string;
  sourceName: string;
  startedAt: string;
  finishedAt: string;
  status: string;
  listItemCount: number;
  savedCount: number;
  skippedCount: number;
  tombstoneSkipped: number;
  noMagnetSkipped: number;
  detailFailedCount: number;
  message: string;
  logs: string[];
}

export interface CustomTestResult {
  ok: boolean;
  message: string;
  itemCount?: number;
  hasMore?: boolean;
  items?: Array<Record<string, unknown>>;
  fields?: Record<string, unknown>;
  magnets?: Array<Record<string, unknown>>;
  missingFields?: string[];
  html?: string;
}

/** 采集实时进度：采集接口是阻塞调用，前端轮询这个快照展示进度。 */
export interface ScrapeProgress {
  running: boolean;
  sourceId: string;
  status: string;
  page: number;
  totalPages: number;
  processed: number;
  totalItems: number;
  savedCount: number;
  skippedCount: number;
  failedCount: number;
  currentTitle: string;
  message: string;
  startedAt: string;
  finishedAt: string;
}

/** 采集失败条目：详情补抓或入库失败时记录，可单独重试。 */
export interface ScrapeFailure {
  sourceId: string;
  externalId: string;
  title: string;
  detailUrl: string;
  error: string;
  attempts: number;
  firstFailedAt: string;
  lastAttemptAt: string;
  resolved: boolean;
}

export interface ScrapeFailuresResponse {
  items: ScrapeFailure[];
  unresolvedCount: number;
}

export interface ScrapeRetryResult {
  sourceId: string;
  attempted: number;
  savedCount: number;
  failedCount: number;
  resolvedCount: number;
  message: string;
  logs: string[];
}

export interface CustomLintItem {
  level: "error" | "warning";
  field: string;
  message: string;
}

export interface CustomLintResult {
  ok: boolean;
  items: CustomLintItem[];
}

/** 测试详情剧照的结果：step 说明命中的是 html / script / request 哪一步。 */
export interface GalleryTestResult {
  ok: boolean;
  message: string;
  count: number;
  urls: string[];
  step: string;
}
