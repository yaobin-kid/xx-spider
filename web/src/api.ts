import type {
  CustomDefinition,
  CustomLintResult,
  CustomScrapeLog,
  CustomSource,
  CustomTestResult,
  DownloadHistoryResponse,
  DownloadTask,
  LoginResponse,
  MovieDetail,
  MovieListResponse,
  MovieSummary,
  NetworkSettings,
  NetworkTestResult,
  PluginItem,
  ScrapeFailuresResponse,
  ScrapeProgress,
  ScrapeRetryResult,
  SimilarGroupsResponse,
  SimilarMoviesResponse,
  SiteCookieEntry,
  SiteCookiePayload,
  TombstoneListResponse,
  UserInfo,
} from "./types";

const TOKEN_KEY = "avspider_token";
const SERVER_KEY = "avspider_server_url";

export function getSavedToken(): string {
  return localStorage.getItem(TOKEN_KEY) || "";
}

export function setSavedToken(token: string): void {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

export function getSavedServerUrl(): string {
  return localStorage.getItem(SERVER_KEY) || "";
}

export function setSavedServerUrl(url: string): void {
  const clean = url.trim().replace(/\/+$/, "");
  if (clean) localStorage.setItem(SERVER_KEY, clean);
  else localStorage.removeItem(SERVER_KEY);
}

let onUnauthorizedHandler: (() => void) | null = null;
export function setUnauthorizedHandler(fn: () => void): void {
  onUnauthorizedHandler = fn;
}

function buildUrl(path: string): string {
  const base = getSavedServerUrl();
  return base ? `${base}${path}` : path;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getSavedToken();
  const headers = new Headers(init.headers);
  if (!headers.has("Content-Type") && init.body) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const resp = await fetch(buildUrl(path), { ...init, headers });
  if (resp.status === 401) {
    setSavedToken("");
    onUnauthorizedHandler?.();
    throw new Error("登录状态已过期，请重新登录");
  }
  if (!resp.ok) {
    const errData = await resp.json().catch(() => ({}));
    throw new Error(errData.detail || `请求失败 (${resp.status})`);
  }
  return resp.json() as Promise<T>;
}

export async function login(username: string, password: string): Promise<LoginResponse> {
  const resp = await fetch(buildUrl("/api/auth/login"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  if (!resp.ok) {
    const errData = await resp.json().catch(() => ({}));
    throw new Error(errData.detail || "账号或密码错误");
  }
  const data = (await resp.json()) as LoginResponse;
  setSavedToken(data.token);
  return data;
}

export async function logout(): Promise<void> {
  try {
    await request("/api/auth/logout", { method: "POST" });
  } finally {
    setSavedToken("");
  }
}

export function getMe(): Promise<UserInfo> {
  return request<UserInfo>("/api/auth/me");
}

export function changePassword(oldPassword: string, newPassword: string): Promise<{ ok: boolean }> {
  return request("/api/auth/change-password", {
    method: "POST",
    body: JSON.stringify({ oldPassword, newPassword }),
  });
}

export function getSources(): Promise<{ items: Array<{ id: string; name: string }> }> {
  return request("/api/sources");
}

export function listSiteCookies(): Promise<{ items: SiteCookieEntry[] }> {
  return request("/api/cookies");
}

export function saveSiteCookie(
  payload: SiteCookiePayload,
  id?: string
): Promise<SiteCookieEntry> {
  return request(id ? `/api/cookies/${encodeURIComponent(id)}` : "/api/cookies", {
    method: id ? "PUT" : "POST",
    body: JSON.stringify(payload),
  });
}

export function deleteSiteCookie(id: string): Promise<{ ok: boolean }> {
  return request(`/api/cookies/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function listMovies(params: {
  sourceId?: string;
  keyword?: string;
  status?: string;
  viewed?: string;
  page?: number;
  size?: number;
}): Promise<MovieListResponse> {
  const sp = new URLSearchParams();
  if (params.sourceId) sp.set("sourceId", params.sourceId);
  if (params.keyword) sp.set("keyword", params.keyword);
  if (params.status) sp.set("status", params.status);
  if (params.viewed && params.viewed !== "all") sp.set("viewed", params.viewed);
  sp.set("page", String(params.page ?? 1));
  sp.set("size", String(params.size ?? 24));
  return request<MovieListResponse>(`/api/movies?${sp.toString()}`);
}

export function getMovieDetail(id: number): Promise<MovieDetail> {
  return request<MovieDetail>(`/api/movies/${id}`);
}

/** 相关推荐：按番号、标题、演员、标签综合打分，附带匹配方式 */
export function getSimilarMovies(id: number, limit = 12): Promise<SimilarMoviesResponse> {
  return request<SimilarMoviesResponse>(`/api/movies/${id}/similar?limit=${limit}`);
}

/** 相似影片板块：同番号跨采集源分组，用于批量清理重复影片 */
export function listSimilarGroups(limit = 40, minSize = 2): Promise<SimilarGroupsResponse> {
  return request<SimilarGroupsResponse>(
    `/api/movies/similar-groups?limit=${limit}&minSize=${minSize}`
  );
}

/** 批量删除多部影片（逐个删除，每个都会留下墓碑，避免被重新采集） */
export async function deleteMovies(ids: number[]): Promise<number> {
  let deleted = 0;
  for (const id of ids) {
    try {
      await deleteMovie(id);
      deleted += 1;
    } catch {
      // 单部删除失败不影响其余条目，最终返回成功数量
    }
  }
  return deleted;
}

export function deleteMovie(id: number): Promise<{ ok: boolean }> {
  return request<{ ok: boolean }>(`/api/movies/${id}`, { method: "DELETE" });
}

export function markMovieViewed(id: number, viewed: boolean): Promise<MovieSummary> {
  return request<MovieSummary>(`/api/movies/${id}/viewed`, {
    method: "POST",
    body: JSON.stringify({ viewed }),
  });
}

export async function fetchCoverBlobUrl(movieId: number): Promise<string> {
  const token = getSavedToken();
  const resp = await fetch(buildUrl(`/api/movies/${movieId}/cover`), {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!resp.ok) throw new Error("cover unavailable");
  const blob = await resp.blob();
  return URL.createObjectURL(blob);
}

/** 详情剧照：按序号取图，需带登录令牌 */
export async function fetchGalleryBlobUrl(movieId: number, index: number): Promise<string> {
  const token = getSavedToken();
  const resp = await fetch(buildUrl(`/api/movies/${movieId}/images/${index}`), {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!resp.ok) throw new Error("gallery image unavailable");
  const blob = await resp.blob();
  return URL.createObjectURL(blob);
}

// ---------------------------------------------------------------------------
// 墓碑管理：已手动删除的影片，采集时自动跳过
// ---------------------------------------------------------------------------

export function listTombstones(params: {
  sourceId?: string;
  keyword?: string;
  page?: number;
  size?: number;
}): Promise<TombstoneListResponse> {
  const sp = new URLSearchParams();
  if (params.sourceId) sp.set("sourceId", params.sourceId);
  if (params.keyword) sp.set("keyword", params.keyword);
  sp.set("page", String(params.page ?? 1));
  sp.set("size", String(params.size ?? 50));
  return request<TombstoneListResponse>(`/api/movies/tombstones?${sp.toString()}`);
}

export function deleteTombstone(sourceId: string, externalId: string): Promise<{ ok: boolean }> {
  return request<{ ok: boolean }>(
    `/api/movies/tombstones/${encodeURIComponent(sourceId)}/${encodeURIComponent(externalId)}`,
    { method: "DELETE" }
  );
}

export function clearTombstones(sourceId?: string): Promise<{ deleted: number }> {
  const qs = sourceId ? `?sourceId=${encodeURIComponent(sourceId)}` : "";
  return request<{ deleted: number }>(`/api/movies/tombstones${qs}`, { method: "DELETE" });
}

/** 按采集规则里的「番号归一化」批量重写存量番号；dryRun 只预览不改。 */
export function normalizeMovieCodes(params: {
  sourceId?: string;
  dryRun?: boolean;
}): Promise<{
  scanned: number;
  updated: number;
  dryRun: boolean;
  samples: Array<{ from: string; to: string }>;
  message: string;
}> {
  return request("/api/movies/normalize-codes", {
    method: "POST",
    body: JSON.stringify({ sourceId: params.sourceId, dryRun: params.dryRun ?? false }),
  });
}

export function pushDownload(payload: {
  movieId: number;
  magnetId?: number;
  downloaderId?: string;
}): Promise<DownloadTask> {
  return request<DownloadTask>("/api/downloads/push", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function listDownloadHistory(page = 1, size = 30): Promise<DownloadHistoryResponse> {
  return request<DownloadHistoryResponse>(`/api/downloads/history?page=${page}&size=${size}`);
}

export function clearFailedDownloads(): Promise<{ deleted: number }> {
  return request<{ deleted: number }>("/api/downloads/history/failed", { method: "DELETE" });
}

export function getNetworkSettings(): Promise<NetworkSettings> {
  return request<NetworkSettings>("/api/settings/network");
}

export function updateNetworkSettings(payload: NetworkSettings): Promise<NetworkSettings> {
  return request<NetworkSettings>("/api/settings/network", {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function testProxyConnection(proxyUrl?: string): Promise<NetworkTestResult> {
  return request<NetworkTestResult>("/api/settings/network/test-proxy", {
    method: "POST",
    body: JSON.stringify({ proxyUrl: proxyUrl || null }),
  });
}

export function testFlareSolverrConnection(solverUrl?: string): Promise<NetworkTestResult> {
  return request<NetworkTestResult>("/api/settings/network/test-flaresolverr", {
    method: "POST",
    body: JSON.stringify({ solverUrl: solverUrl || null }),
  });
}

export function listPlugins(): Promise<{ items: PluginItem[] }> {
  return request<{ items: PluginItem[] }>("/api/plugins");
}

export function updatePlugin(
  kind: "scraper" | "downloader",
  id: string,
  payload: { enabled?: boolean; config?: Record<string, unknown> }
): Promise<PluginItem> {
  return request<PluginItem>(`/api/plugins/${kind}/${id}`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function runScrape(payload: {
  sourceId: string;
  keyword?: string;
  page?: number;
  pages?: number;
  skipExisting?: boolean;
}): Promise<{
  savedCount: number;
  skippedCount?: number;
  tombstoneSkipped?: number;
  noMagnetSkipped?: number;
  detailFailedCount?: number;
  listItemCount?: number;
  detailOkCount?: number;
  message?: string;
  logs?: string[];
  errors: string[];
}> {
  return request("/api/scrape/run", {
    method: "POST",
    body: JSON.stringify({
      sourceId: payload.sourceId,
      action: "list",
      keyword: payload.keyword || "",
      page: payload.page ?? 1,
      pages: payload.pages,
      skipExisting: payload.skipExisting ?? true,
      fetchDetails: true,
    }),
  });
}

export function runScrapeBatch(payload: {
  sourceIds?: string[];
  pages?: number;
  skipExisting?: boolean;
}): Promise<{
  sourceCount: number;
  groupCount: number;
  concurrency: number;
  succeeded: number;
  failed: number;
  savedCount: number;
  skippedCount: number;
  failedCount: number;
  message: string;
  items: Array<{
    sourceId: string;
    sourceName: string;
    group: string;
    ok: boolean;
    savedCount: number;
    skippedCount: number;
    failedCount: number;
    message: string;
    error?: string;
  }>;
}> {
  return request("/api/scrape/run-batch", {
    method: "POST",
    body: JSON.stringify({
      sourceIds: payload.sourceIds || [],
      action: "list",
      pages: payload.pages,
      skipExisting: payload.skipExisting ?? true,
      fetchDetails: true,
    }),
  });
}

// ---------------------------------------------------------------------------
// 自定义采集源
// ---------------------------------------------------------------------------

export function listCustomSources(): Promise<{ items: CustomSource[] }> {
  return request<{ items: CustomSource[] }>("/api/custom-sources");
}

export function createCustomSource(payload: {
  name: string;
  enabled: boolean;
  definition: CustomDefinition;
}): Promise<CustomSource> {
  return request<CustomSource>("/api/custom-sources", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateCustomSource(
  sourceId: string,
  payload: { name?: string; enabled?: boolean; definition?: CustomDefinition }
): Promise<CustomSource> {
  return request<CustomSource>(`/api/custom-sources/${sourceId}`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function deleteCustomSource(sourceId: string): Promise<{ ok: boolean }> {
  return request<{ ok: boolean }>(`/api/custom-sources/${sourceId}`, { method: "DELETE" });
}

export function clearCustomSourceMovies(
  sourceId: string,
  range: { createdFrom?: string; createdTo?: string } = {},
): Promise<{ ok: boolean; deleted: number }> {
  const sp = new URLSearchParams();
  if (range.createdFrom) sp.set("createdFrom", range.createdFrom);
  if (range.createdTo) sp.set("createdTo", range.createdTo);
  const qs = sp.size ? `?${sp.toString()}` : "";
  return request<{ ok: boolean; deleted: number }>(`/api/custom-sources/${sourceId}/movies${qs}`, {
    method: "DELETE",
  });
}

export function listCustomScrapeLogs(
  sourceId: string,
  limit = 50,
): Promise<{ items: CustomScrapeLog[] }> {
  return request<{ items: CustomScrapeLog[] }>(
    `/api/custom-sources/${sourceId}/logs?limit=${limit}`,
  );
}

/** 采集实时进度：采集执行期间轮询，展示“第几页 / 第几条”。 */
export function getScrapeProgress(): Promise<ScrapeProgress> {
  return request<ScrapeProgress>("/api/scrape/progress");
}

/** 失败条目队列：详情补抓或入库失败的条目。 */
export function listScrapeFailures(
  sourceId: string,
  includeResolved = false,
): Promise<ScrapeFailuresResponse> {
  return request<ScrapeFailuresResponse>(
    `/api/custom-sources/${sourceId}/failures?includeResolved=${includeResolved}`,
  );
}

/** 只重试失败队列里的条目，不用整源重跑。 */
export function retryScrapeFailures(sourceId: string): Promise<ScrapeRetryResult> {
  return request<ScrapeRetryResult>(
    `/api/custom-sources/${sourceId}/failures/retry`,
    { method: "POST" },
  );
}

/** 放弃单条失败条目：移出队列并写入墓碑，后续采集/重试都不再处理。 */
export function abandonScrapeFailure(
  sourceId: string,
  externalId: string,
): Promise<{ ok: boolean }> {
  return request<{ ok: boolean }>(
    `/api/custom-sources/${sourceId}/failures/${encodeURIComponent(externalId)}`,
    { method: "DELETE" },
  );
}

/** 全部放弃失败条目（默认同时写墓碑，避免下次采集又回到队列）。 */
export function abandonAllScrapeFailures(sourceId: string): Promise<{ abandoned: number }> {
  return request<{ abandoned: number }>(`/api/custom-sources/${sourceId}/failures`, {
    method: "DELETE",
  });
}

/** 规则自检：保存/测试前先跑一遍静态检查。 */
export function lintCustomSource(definition: CustomDefinition): Promise<CustomLintResult> {
  return request<CustomLintResult>("/api/custom-sources/lint", {
    method: "POST",
    body: JSON.stringify({ definition }),
  });
}

export function fetchCustomHtml(
  url: string,
  definition?: CustomDefinition
): Promise<{ ok: boolean; message: string; html: string }> {
  return request("/api/custom-sources/fetch-html", {
    method: "POST",
    body: JSON.stringify({ url, definition: definition ?? null }),
  });
}

export function testCustomList(
  definition: CustomDefinition,
  page = 1,
  url = ""
): Promise<CustomTestResult> {
  return request<CustomTestResult>("/api/custom-sources/test-list", {
    method: "POST",
    body: JSON.stringify({ definition, page, url }),
  });
}

export function testCustomDetail(
  definition: CustomDefinition,
  detailUrl: string,
  listItem: Record<string, unknown> = {}
): Promise<CustomTestResult> {
  return request<CustomTestResult>("/api/custom-sources/test-detail", {
    method: "POST",
    body: JSON.stringify({ definition, detailUrl, listItem }),
  });
}

export interface MagnetRequestTestResult {
  ok: boolean;
  message: string;
  mode: string;
  sentUrl: string;
  requestUrl: string;
  statusCode: number;
  contentType: string;
  raw: string;
  rawTruncated: boolean;
  variables: Record<string, string>;
  magnets: Array<Record<string, unknown>>;
  magnetCount: number;
}

export function testCustomMagnet(
  definition: CustomDefinition,
  detailUrl: string,
  listItem: Record<string, unknown> = {}
): Promise<MagnetRequestTestResult> {
  return request<MagnetRequestTestResult>("/api/custom-sources/test-magnet", {
    method: "POST",
    body: JSON.stringify({ definition, detailUrl, listItem }),
  });
}
