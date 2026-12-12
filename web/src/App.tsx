import { FormEvent, useEffect, useRef, useState } from "react";
import {
  clearFailedDownloads,
  getMe,
  getSavedServerUrl,
  getSavedToken,
  getScrapeProgress,
  getSources,
  listDownloadHistory,
  listMovies,
  login,
  logout,
  pushDownload,
  runScrape,
  setSavedServerUrl,
  setUnauthorizedHandler,
} from "./api";
import { AuthCoverImage } from "./components/AuthCoverImage";
import { MovieDetailModal } from "./components/MovieDetailModal";
import { SettingsView } from "./components/SettingsView";
import { SimilarMoviesModal } from "./components/SimilarMoviesModal";
import type { DownloadTask, MovieSummary, ScrapeProgress, UserInfo } from "./types";

const STATUS_LABELS: Record<string, string> = {
  not_downloaded: "未下载",
  pushing: "推送中",
  queued: "已入队",
  downloading: "下载中",
  completed: "已完成",
  duplicate: "重复",
  failed: "失败",
};

function labelForStatus(s: string): string {
  return STATUS_LABELS[s] || s;
}

/** 首页每次加载的条数，配合“加载更多”按页追加。 */
const MOVIE_PAGE_SIZE = 24;

export function App() {
  const [user, setUser] = useState<UserInfo | null>(null);
  const [checkingAuth, setCheckingAuth] = useState(true);
  const [serverUrl, setServerUrl] = useState(getSavedServerUrl());
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const [authError, setAuthError] = useState("");

  const [tab, setTab] = useState<"movies" | "downloads" | "settings">("movies");
  const [movies, setMovies] = useState<MovieSummary[]>([]);
  const [totalMovies, setTotalMovies] = useState(0);
  const [page, setPage] = useState(1);
  /** 后端已经给不出新数据时置 false，避免无限滚动一直空转请求 */
  const [hasMore, setHasMore] = useState(true);
  /** 上一次自动加载失败后暂停自动触发，避免报错时无限重试；点“重试”恢复 */
  const [loadMoreBlocked, setLoadMoreBlocked] = useState(false);
  /** 列表底部的哨兵元素：进入视口就自动加载下一页 */
  const loadMoreRef = useRef<HTMLDivElement | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [sources, setSources] = useState<Array<{ id: string; name: string }>>([]);
  const [sourceFilter, setSourceFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [viewedFilter, setViewedFilter] = useState("all");
  const [keyword, setKeyword] = useState("");
  const [scraping, setScraping] = useState(false);
  /** 采集是阻塞接口，这里轮询进度快照来显示“跑到第几页”。 */
  const [scrapeProgress, setScrapeProgress] = useState<ScrapeProgress | null>(null);
  const progressTimerRef = useRef<number | null>(null);
  /** 只有先看到过 running=true，后面的 running=false 才代表“本次采集结束”。
      否则点下采集的瞬间会读到上一次的旧快照，误判为已结束而立刻停止轮询。 */
  const sawRunningRef = useRef(false);

  const [selectedMovieId, setSelectedMovieId] = useState<number | null>(null);
  // 相似影片板块：同番号跨采集源分组，便于批量清理
  const [showSimilar, setShowSimilar] = useState(false);
  const [history, setHistory] = useState<DownloadTask[]>([]);
  const [scrapeResult, setScrapeResult] = useState<{ message: string; logs: string[] } | null>(null);
  const [toast, setToast] = useState("");

  const showToast = (msg: string) => {
    setToast(msg);
    window.setTimeout(() => setToast(""), 3500);
  };

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setUser(null);
      setAuthError("登录会话已过期，请重新登录");
    });
    if (!getSavedToken()) {
      setCheckingAuth(false);
      return;
    }
    getMe()
      .then((u) => setUser(u))
      .catch(() => setUser(null))
      .finally(() => setCheckingAuth(false));
  }, []);

  const refreshMovies = async () => {
    const [res, src] = await Promise.all([
      listMovies({
        sourceId: sourceFilter || undefined,
        status: statusFilter || undefined,
        viewed: viewedFilter,
        keyword: keyword || undefined,
        page: 1,
        size: MOVIE_PAGE_SIZE,
      }),
      getSources(),
    ]);
    setMovies(res.items);
    setTotalMovies(res.total);
    setPage(1);
    setHasMore(res.items.length > 0);
    setLoadMoreBlocked(false);
    setSources(src.items);
  };

  /** 首页“加载更多”：追加下一页，避免只能看到第一页的 24 条。 */
  const loadMoreMovies = async () => {
    if (loadingMore || !hasMore || movies.length >= totalMovies) return;
    setLoadingMore(true);
    try {
      const res = await listMovies({
        sourceId: sourceFilter || undefined,
        status: statusFilter || undefined,
        viewed: viewedFilter,
        keyword: keyword || undefined,
        page: page + 1,
        size: MOVIE_PAGE_SIZE,
      });
      setMovies((prev) => [...prev, ...res.items]);
      setTotalMovies(res.total);
      setPage(page + 1);
      // 后端返回空页说明已经到底，避免滑动到底时反复空请求
      if (res.items.length === 0) setHasMore(false);
      setLoadMoreBlocked(false);
    } catch (e) {
      showToast(e instanceof Error ? e.message : "加载更多失败");
      // 失败后先停掉自动加载，避免哨兵一直可见导致反复报错
      setLoadMoreBlocked(true);
    } finally {
      setLoadingMore(false);
    }
  };

  // 滑动到列表末尾自动加载下一页（哨兵进入视口即触发），按钮作为兜底
  useEffect(() => {
    const node = loadMoreRef.current;
    if (!node || !hasMore || loadMoreBlocked || movies.length >= totalMovies) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          void loadMoreMovies();
        }
      },
      { rootMargin: "300px" }
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [
    movies.length,
    totalMovies,
    loadingMore,
    hasMore,
    loadMoreBlocked,
    page,
    tab,
    sourceFilter,
    statusFilter,
    keyword,
  ]);

  const refreshHistory = async () => {
    const res = await listDownloadHistory();
    setHistory(res.items);
  };

  const handleClearFailed = async () => {
    if (!window.confirm("确定清除所有失败的下载记录吗？该操作不可撤销。")) return;
    try {
      const res = await clearFailedDownloads();
      await refreshHistory();
      await refreshMovies();
      showToast(`已清除 ${res.deleted} 条失败记录`);
    } catch (e) {
      showToast(e instanceof Error ? e.message : "清除失败记录失败");
    }
  };

  useEffect(() => {
    if (!user) return;
    if (tab === "movies") {
      refreshMovies().catch((e) => showToast(e instanceof Error ? e.message : "加载影片失败"));
    } else if (tab === "downloads") {
      refreshHistory().catch((e) => showToast(e instanceof Error ? e.message : "加载下载记录失败"));
    }
  }, [user, tab, sourceFilter, statusFilter, viewedFilter]);

  const handleLogin = async (e: FormEvent) => {
    e.preventDefault();
    setAuthError("");
    setSavedServerUrl(serverUrl);
    try {
      const res = await login(username, password);
      setUser(res.user);
      setPassword("");
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "登录失败");
    }
  };

  const stopProgressPolling = () => {
    if (progressTimerRef.current !== null) {
      window.clearInterval(progressTimerRef.current);
      progressTimerRef.current = null;
    }
  };

  const startProgressPolling = () => {
    stopProgressPolling();
    sawRunningRef.current = false;
    const tick = async () => {
      try {
        const snapshot = await getScrapeProgress();
        setScrapeProgress(snapshot);
        if (snapshot.running) {
          sawRunningRef.current = true;
        } else if (sawRunningRef.current) {
          // 后端任务已结束：停止轮询并收起进度条
          stopProgressPolling();
          setScraping(false);
        }
      } catch {
        // 轮询失败不影响采集本身
      }
    };
    void tick();
    progressTimerRef.current = window.setInterval(tick, 900);
  };

  /**
   * 刷新页面 / 重新登录后恢复进行中的采集进度：
   * 采集请求虽然由旧页面发起，但后端任务仍在跑，进度快照也还在内存里。
   */
  useEffect(() => {
    if (!user) {
      stopProgressPolling();
      return;
    }
    let cancelled = false;
    getScrapeProgress()
      .then((snapshot) => {
        if (cancelled) return;
        if (snapshot.running) {
          setScrapeProgress(snapshot);
          setScraping(true);
          startProgressPolling();
        }
      })
      .catch(() => {
        // 拿不到进度不影响正常浏览
      });
    return () => {
      cancelled = true;
    };
  }, [user]);

  useEffect(() => stopProgressPolling, []);

  const handleScrape = async () => {
    const targetSource = sourceFilter || sources[0]?.id || "";
    if (!targetSource) {
      showToast("请先在「采集源」里创建自定义采集源");
      return;
    }
    setScraping(true);
    setScrapeResult(null);
    setScrapeProgress(null);
    startProgressPolling();
    try {
      const res = await runScrape({ sourceId: targetSource, keyword, pages: 1, skipExisting: true });
      await refreshMovies();
      const failed = res.detailFailedCount ?? 0;
      const noMagnet = res.noMagnetSkipped ?? 0;
      const tombstone = res.tombstoneSkipped ?? 0;
      showToast(
        `采集完成：新增 ${res.savedCount} 部，跳过已入库 ${res.skippedCount ?? 0} 部` +
          (tombstone > 0 ? `，墓碑跳过 ${tombstone} 部` : "") +
          (noMagnet > 0 ? `，${noMagnet} 部无磁力未入库` : "") +
          (failed > 0 ? `，${failed} 部详情抓取失败（可在设置里只重试失败条目）` : "")
      );
      setScrapeResult({
        message: res.message || "",
        logs: (res.logs || []).concat(res.errors?.length ? [`异常：${res.errors.join(" | ")}`] : []),
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : "采集失败";
      showToast(msg);
      setScrapeResult({ message: msg, logs: [] });
    } finally {
      stopProgressPolling();
      setScrapeProgress(null);
      setScraping(false);
    }
  };

  const handlePushDownload = async (movieId: number, magnetId?: number) => {
    try {
      const task = await pushDownload({ movieId, magnetId });
      showToast(`${labelForStatus(task.status)}：${task.message}`);
      await refreshMovies();
    } catch (err) {
      showToast(err instanceof Error ? err.message : "推送下载失败");
    }
  };

  if (checkingAuth) {
    return (
      <div className="login-shell">
        <p style={{ color: "var(--muted)" }}>正在校验登录会话...</p>
      </div>
    );
  }

  if (!user) {
    return (
      <div className="login-shell">
        <form className="login-card" onSubmit={handleLogin}>
          <h1>AVSpider 私有影视控制台</h1>
          <p className="subtitle">请连接服务端并登录账号后浏览影片与推送下载</p>
          {authError && <div className="error-banner">{authError}</div>}
          <div className="field">
            <label>服务端地址（同域部署可留空）</label>
            <input
              value={serverUrl}
              placeholder="http://127.0.0.1:8000"
              onChange={(e) => setServerUrl(e.target.value)}
            />
          </div>
          <div className="field">
            <label>账号</label>
            <input
              required
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
          </div>
          <div className="field">
            <label>密码</label>
            <input
              required
              type="password"
              value={password}
              placeholder="默认初始密码 admin123"
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>
          <button className="btn btn-primary" style={{ width: "100%" }} type="submit">
            登录系统
          </button>
        </form>
      </div>
    );
  }

  return (
    <div>
      <header className="topbar">
        <div className="brand">
          <span>AVSpider</span>
          <span style={{ fontSize: 12, color: "var(--muted)", fontWeight: 400 }}>v2.0</span>
        </div>
        <nav className="nav-tabs">
          <button
            className={`tab-btn ${tab === "movies" ? "active" : ""}`}
            onClick={() => setTab("movies")}
          >
            本地影片库 ({totalMovies})
          </button>
          <button
            className={`tab-btn ${tab === "downloads" ? "active" : ""}`}
            onClick={() => setTab("downloads")}
          >
            下载记录
          </button>
          <button
            className={`tab-btn ${tab === "settings" ? "active" : ""}`}
            onClick={() => setTab("settings")}
          >
            设置
          </button>
        </nav>
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <span style={{ fontSize: 13, color: "var(--muted)" }}>{user.username}</span>
          <button
            className="btn btn-secondary btn-sm"
            onClick={() => logout().then(() => setUser(null))}
          >
            退出
          </button>
        </div>
      </header>

      <main className="container">
        {tab === "movies" && (
          <>
            <div className="toolbar">
              <select value={sourceFilter} onChange={(e) => setSourceFilter(e.target.value)}>
                <option value="">全部采集源</option>
                {sources.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name} ({s.id})
                  </option>
                ))}
              </select>
              <select value={viewedFilter} onChange={(e) => setViewedFilter(e.target.value)}>
                <option value="all">全部浏览状态</option>
                <option value="unviewed">未查看</option>
                <option value="viewed">已查看</option>
              </select>
              <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
                <option value="">全部下载状态</option>
                {Object.entries(STATUS_LABELS).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
              <input
                className="search-input"
                value={keyword}
                placeholder="搜索片名 / 番号 / 演员 / 标签..."
                onChange={(e) => setKeyword(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && refreshMovies()}
              />
              <button className="btn btn-secondary" onClick={refreshMovies}>
                搜索
              </button>
              <button
                className="btn btn-secondary"
                disabled={totalMovies === 0}
                onClick={() => setShowSimilar(true)}
              >
                相似影片
              </button>
              <button className="btn btn-primary" disabled={scraping} onClick={handleScrape}>
                {scraping
                  ? scrapeProgress && scrapeProgress.totalPages > 0
                    ? `采集中 ${scrapeProgress.page}/${scrapeProgress.totalPages} 页`
                    : "采集中..."
                  : "立即采集入库"}
              </button>
            </div>

            {scraping && (
              <div className="scrape-progress">
                <div className="scrape-progress-head">
                  <strong>{scrapeProgress?.message || "正在启动采集…"}</strong>
                  <span>
                    {scrapeProgress && scrapeProgress.totalItems > 0
                      ? `已处理 ${scrapeProgress.processed}/${scrapeProgress.totalItems} 条`
                      : ""}
                  </span>
                </div>
                <div className="scrape-progress-bar">
                  <span
                    style={{
                      width: `${
                        scrapeProgress && scrapeProgress.totalItems > 0
                          ? Math.min(
                              100,
                              Math.round(
                                (scrapeProgress.processed / scrapeProgress.totalItems) * 100
                              )
                            )
                          : 0
                      }%`,
                    }}
                  />
                </div>
                <p className="scrape-progress-foot">
                  入库 {scrapeProgress?.savedCount ?? 0} 条 · 失败{" "}
                  {scrapeProgress?.failedCount ?? 0} 条
                  {scrapeProgress?.currentTitle ? ` · 当前：${scrapeProgress.currentTitle}` : ""}
                </p>
              </div>
            )}

            {scrapeResult && (
              <div className="collect-result">
                <div className="panel-head">
                  <strong>本次采集结果</strong>
                  <button
                    className="btn btn-secondary btn-sm"
                    onClick={() => setScrapeResult(null)}
                  >
                    关闭
                  </button>
                </div>
                <p className="collect-summary">{scrapeResult.message || "采集已结束"}</p>
                {scrapeResult.logs.length > 0 && (
                  <details open>
                    <summary style={{ cursor: "pointer", fontSize: 12, color: "var(--primary)" }}>
                      详细日志（{scrapeResult.logs.length} 条）
                    </summary>
                    <pre className="collect-log">{scrapeResult.logs.join("\n")}</pre>
                  </details>
                )}
              </div>
            )}

            {movies.length === 0 ? (
              <div className="panel-card" style={{ textAlign: "center", padding: 48 }}>
                <p style={{ color: "var(--muted)" }}>
                  本地库暂无匹配影片，点击右上角“立即采集入库”从插件抓取影片。
                </p>
              </div>
            ) : (
              <div className="movie-grid">
                {movies.map((m) => (
                  <div key={m.id} className="movie-card">
                    <div className="cover-box" onClick={() => setSelectedMovieId(m.id)}>
                      <AuthCoverImage movieId={m.id} alt={m.title} />
                      <span className={`badge badge-overlay status-${m.downloadStatus}`}>
                        {labelForStatus(m.downloadStatus)}
                      </span>
                      {m.isNew && <span className="badge badge-new-overlay">NEW</span>}
                      {m.isViewed && <span className="badge badge-viewed-overlay">已看</span>}
                      {m.ratingScore > 0 && (
                        <span className="badge badge-score-overlay">★ {m.ratingScore.toFixed(2)}</span>
                      )}
                    </div>
                    <div className="card-body">
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                        <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                          <span className="code-pill">{m.code || m.externalId}</span>
                          {m.isNew && <span className="badge badge-new">NEW</span>}
                        </span>
                        <span style={{ fontSize: 11, color: m.hasMagnet ? "#34d399" : "var(--muted)" }}>
                          {m.hasMagnet ? `含磁力(${m.magnetCount})` : "无磁力"}
                        </span>
                      </div>
                      <div className="card-title" onClick={() => setSelectedMovieId(m.id)}>
                        {m.title}
                      </div>
                      {m.actors.length > 0 && (
                        <div style={{ fontSize: 12, color: "var(--muted)", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                          演员：{m.actors.join(" / ")}
                        </div>
                      )}
                      <div className="card-actions">
                        <button
                          className="btn btn-secondary btn-sm"
                          onClick={() => setSelectedMovieId(m.id)}
                        >
                          {m.magnetCount > 1 ? "详情 / 选链" : "详情"}
                        </button>
                        <button
                          className="btn btn-primary btn-sm"
                          disabled={!m.hasMagnet}
                          onClick={() => handlePushDownload(m.id)}
                        >
                          一键下载
                        </button>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}

            {movies.length > 0 && (
              <div
                ref={loadMoreRef}
                style={{
                  display: "flex",
                  flexDirection: "column",
                  alignItems: "center",
                  gap: 8,
                  margin: "18px 0 8px",
                }}
              >
                <span style={{ fontSize: 12, color: "var(--muted)" }}>
                  已加载 {movies.length} / {totalMovies} 部
                </span>
                {hasMore && movies.length < totalMovies ? (
                  <button
                    className="btn btn-secondary"
                    disabled={loadingMore}
                    onClick={() => {
                      setLoadMoreBlocked(false);
                      void loadMoreMovies();
                    }}
                  >
                    {loadingMore ? "加载中..." : loadMoreBlocked ? "重试加载更多" : "加载更多"}
                  </button>
                ) : (
                  <span style={{ fontSize: 12, color: "var(--muted)" }}>已经到底了</span>
                )}
              </div>
            )}
          </>
        )}

        {tab === "downloads" && (
          <div className="panel-card table-wrap">
            <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 12, gap: 8 }}>
              <h3 style={{ margin: 0 }}>下载推送历史</h3>
              <div style={{ display: "flex", gap: 8 }}>
                <button
                  className="btn btn-danger btn-sm"
                  disabled={!history.some((t) => t.status === "failed")}
                  onClick={handleClearFailed}
                >
                  清除失败记录
                </button>
                <button className="btn btn-secondary btn-sm" onClick={refreshHistory}>
                  刷新
                </button>
              </div>
            </div>
            <table>
              <thead>
                <tr>
                  <th>任务 ID</th>
                  <th>影片</th>
                  <th>下载器</th>
                  <th>InfoHash</th>
                  <th>状态</th>
                  <th>反馈信息</th>
                  <th>更新时间</th>
                </tr>
              </thead>
              <tbody>
                {history.map((t) => (
                  <tr key={t.id}>
                    <td><code>{t.id}</code></td>
                    <td>{t.movieTitle}</td>
                    <td>{t.downloaderId}</td>
                    <td><code>{t.infoHash.slice(0, 12)}...</code></td>
                    <td>
                      <span className={`badge status-${t.status}`}>{labelForStatus(t.status)}</span>
                    </td>
                    <td>{t.message}</td>
                    <td>{new Date(t.updatedAt).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {tab === "settings" && <SettingsView onToast={showToast} />}
      </main>

      {showSimilar && (
        <SimilarMoviesModal
          onClose={() => setShowSimilar(false)}
          onOpenMovie={(id) => {
            setShowSimilar(false);
            setSelectedMovieId(id);
          }}
          onMoviesChanged={refreshMovies}
        />
      )}

      {selectedMovieId !== null && (
        <MovieDetailModal
          movieId={selectedMovieId}
          onClose={() => setSelectedMovieId(null)}
          onDeleted={() => {
            setSelectedMovieId(null);
            refreshMovies();
            showToast("影片已删除");
          }}
          onViewedChanged={refreshMovies}
          onMoviesChanged={refreshMovies}
          onPushDownload={handlePushDownload}
          statusLabel={labelForStatus}
        />
      )}

      {toast && <div className="toast">{toast}</div>}
    </div>
  );
}
