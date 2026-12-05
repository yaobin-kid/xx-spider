import { FormEvent, useEffect, useState } from "react";
import {
  getMe,
  getSavedServerUrl,
  getSavedToken,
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
import type { DownloadTask, MovieSummary, UserInfo } from "./types";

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
  const [sources, setSources] = useState<Array<{ id: string; name: string }>>([]);
  const [sourceFilter, setSourceFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [keyword, setKeyword] = useState("");
  const [scraping, setScraping] = useState(false);

  const [selectedMovieId, setSelectedMovieId] = useState<number | null>(null);
  const [history, setHistory] = useState<DownloadTask[]>([]);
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
        keyword: keyword || undefined,
      }),
      getSources(),
    ]);
    setMovies(res.items);
    setTotalMovies(res.total);
    setSources(src.items);
  };

  const refreshHistory = async () => {
    const res = await listDownloadHistory();
    setHistory(res.items);
  };

  useEffect(() => {
    if (!user) return;
    if (tab === "movies") {
      refreshMovies().catch((e) => showToast(e instanceof Error ? e.message : "加载影片失败"));
    } else if (tab === "downloads") {
      refreshHistory().catch((e) => showToast(e instanceof Error ? e.message : "加载下载记录失败"));
    }
  }, [user, tab, sourceFilter, statusFilter]);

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

  const handleScrape = async () => {
    const targetSource = sourceFilter || sources[0]?.id || "site_example";
    setScraping(true);
    try {
      const res = await runScrape({ sourceId: targetSource, keyword });
      await refreshMovies();
      showToast(`采集完成：已入库 ${res.savedCount} 部影片`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : "采集失败");
    } finally {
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
            插件与网络配置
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
              <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
                <option value="">全部状态</option>
                {Object.entries(STATUS_LABELS).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
              <input
                className="search-input"
                value={keyword}
                placeholder="搜索片名 / 番号 / 标签..."
                onChange={(e) => setKeyword(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && refreshMovies()}
              />
              <button className="btn btn-secondary" onClick={refreshMovies}>
                搜索
              </button>
              <button className="btn btn-primary" disabled={scraping} onClick={handleScrape}>
                {scraping ? "采集中..." : "立即采集入库"}
              </button>
            </div>

            {movies.length === 0 ? (
              <div className="panel-card" style={{ textAlign: "center", padding: 48 }}>
                <p style={{ color: "var(--muted)" }}>
                  本地库暂无影片，点击右上角“立即采集入库”从示例插件抓取影片。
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
                    </div>
                    <div className="card-body">
                      <div className="card-title" onClick={() => setSelectedMovieId(m.id)}>
                        {m.title}
                      </div>
                      <div style={{ fontSize: 12, color: "var(--muted)" }}>
                        {m.sourceId} · {m.magnetCount} 条磁力
                      </div>
                      <div className="tags-row">
                        {m.tags.slice(0, 4).map((t) => (
                          <span key={t} className="tag-chip">
                            {t}
                          </span>
                        ))}
                      </div>
                      <div className="card-actions">
                        <button
                          className="btn btn-secondary btn-sm"
                          onClick={() => setSelectedMovieId(m.id)}
                        >
                          详情/快照
                        </button>
                        <button
                          className="btn btn-primary btn-sm"
                          disabled={m.magnetCount === 0}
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
          </>
        )}

        {tab === "downloads" && (
          <div className="panel-card table-wrap">
            <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 12 }}>
              <h3 style={{ margin: 0 }}>下载推送历史</h3>
              <button className="btn btn-secondary btn-sm" onClick={refreshHistory}>
                刷新
              </button>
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

      {selectedMovieId !== null && (
        <MovieDetailModal
          movieId={selectedMovieId}
          onClose={() => setSelectedMovieId(null)}
          onPushDownload={handlePushDownload}
          statusLabel={labelForStatus}
        />
      )}

      {toast && <div className="toast">{toast}</div>}
    </div>
  );
}
