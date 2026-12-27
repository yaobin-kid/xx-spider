import { useEffect, useRef, useState } from "react";
import { deleteMovie, deleteMovies, getMovieDetail, getSimilarMovies } from "../api";
import type { MovieDetail, SimilarMovie } from "../types";
import { AuthCoverImage } from "./AuthCoverImage";
import { AuthGalleryImage } from "./AuthGalleryImage";

interface Props {
  movieId: number;
  onClose: () => void;
  onDeleted?: () => void;
  onViewedChanged?: () => void;
  /** 在详情里批量删除相关推荐后，通知首页刷新列表（不关闭弹窗） */
  onMoviesChanged?: () => void;
  onPushDownload: (movieId: number, magnetId?: number) => Promise<void>;
  statusLabel: (status: string) => string;
}

/** 相关推荐的匹配原因标签 */
const MATCH_LABELS: Record<string, string> = {
  code: "同番号",
  title: "标题相似",
  actor: "演员相同",
  tag: "标签相同",
};

function formatCreatedAt(value: string): string {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", { hour12: false });
}

export function MovieDetailModal({
  movieId,
  onClose,
  onDeleted,
  onViewedChanged,
  onMoviesChanged,
  onPushDownload,
  statusLabel,
}: Props) {
  // 点击相关推荐会在同一个弹窗里切换影片，activeId 才是当前展示的影片
  const [activeId, setActiveId] = useState(movieId);
  const [detail, setDetail] = useState<MovieDetail | null>(null);
  const [error, setError] = useState("");
  const [deleting, setDeleting] = useState(false);
  // 点击剧照后的放大预览序号
  const [previewIndex, setPreviewIndex] = useState<number | null>(null);

  // 相关推荐（跨采集源，按番号/标题/演员/标签打分）
  const [similar, setSimilar] = useState<SimilarMovie[]>([]);
  const [similarLoading, setSimilarLoading] = useState(false);
  // 相关推荐的选择模式：勾选后可批量删除重复影片
  const [similarSelecting, setSimilarSelecting] = useState(false);
  const [selectedSimilarIds, setSelectedSimilarIds] = useState<number[]>([]);
  const [deletingSimilar, setDeletingSimilar] = useState(false);
  const panelRef = useRef<HTMLDivElement | null>(null);

  const loadDetail = async (id: number) => {
    try {
      const d = await getMovieDetail(id);
      setDetail(d);
      onViewedChanged?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载详情失败");
    }
  };

  const loadSimilar = async (id: number) => {
    setSimilarLoading(true);
    try {
      const res = await getSimilarMovies(id, 12);
      setSimilar(res.items);
    } catch {
      // 相关推荐失败不影响详情本身
      setSimilar([]);
    } finally {
      setSimilarLoading(false);
    }
  };

  useEffect(() => {
    setActiveId(movieId);
    setError("");
    setSimilarSelecting(false);
    setSelectedSimilarIds([]);
    setPreviewIndex(null);
  }, [movieId]);

  useEffect(() => {
    setSimilar([]);
    void loadDetail(activeId);
    void loadSimilar(activeId);
  }, [activeId]);

  /** 打开一部相关推荐：在同一个弹窗里切换，返回按钮由关闭弹窗承担。 */
  const openMovie = (id: number) => {
    if (id === activeId) return;
    setActiveId(id);
    setDetail(null);
    panelRef.current?.scrollTo({ top: 0 });
  };

  const toggleSimilarSelected = (id: number) => {
    setSelectedSimilarIds((ids) =>
      ids.includes(id) ? ids.filter((item) => item !== id) : [...ids, id]
    );
  };

  const handleDeleteSimilar = async () => {
    if (selectedSimilarIds.length === 0) return;
    if (
      !window.confirm(
        `确定删除选中的 ${selectedSimilarIds.length} 部相关推荐吗？删除后会留下墓碑，采集时不会再次入库。`
      )
    ) {
      return;
    }
    setDeletingSimilar(true);
    try {
      const deleted = await deleteMovies(selectedSimilarIds);
      setSelectedSimilarIds([]);
      setSimilarSelecting(false);
      await loadSimilar(activeId);
      onMoviesChanged?.();
      if (deleted === 0) {
        setError("删除失败，请稍后重试");
      }
    } finally {
      setDeletingSimilar(false);
    }
  };

  const handlePush = async (magnetId?: number) => {
    await onPushDownload(detail?.id ?? activeId, magnetId);
    await loadDetail(activeId);
  };

  const handleDelete = async () => {
    if (!window.confirm("确定删除这部影片吗？本地封面、剧照、详情和下载记录会一并删除，下载器中的任务不受影响。")) {
      return;
    }
    setDeleting(true);
    try {
      await deleteMovie(activeId);
      onDeleted?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "删除失败");
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-panel" ref={panelRef} onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div style={{ flex: 1, minWidth: 0 }}>
            <h2
              style={{
                margin: 0,
                fontSize: 19,
                lineHeight: 1.35,
                overflowWrap: "anywhere",
                wordBreak: "break-word",
              }}
            >
              {detail?.title || "加载中..."}
            </h2>
            {detail && (
              <div style={{ color: "var(--muted)", fontSize: 13, marginTop: 6, display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
                {detail.code && <span className="code-pill">{detail.code}</span>}
                <span title={detail.sourceId}>来源：{detail.sourceName || detail.sourceId}</span>
                {detail.rating && <span>评分：★ {detail.rating}</span>}
                <span className={`badge status-${detail.downloadStatus}`}>
                  {statusLabel(detail.downloadStatus)}
                </span>
                {detail.isViewed && <span className="badge badge-viewed">已查看</span>}
                {detail.isNew && <span className="badge badge-new">NEW</span>}
              </div>
            )}
          </div>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexShrink: 0 }}>
            {activeId !== movieId && (
              <button
                className="btn btn-secondary btn-sm"
                style={{ whiteSpace: "nowrap" }}
                onClick={() => setActiveId(movieId)}
              >
                返回
              </button>
            )}
            {detail && (
              <button
                className="btn btn-danger btn-sm"
                style={{ whiteSpace: "nowrap" }}
                disabled={deleting}
                onClick={handleDelete}
              >
                {deleting ? "删除中..." : "删除影片"}
              </button>
            )}
            <button
              className="btn btn-secondary btn-sm"
              style={{ whiteSpace: "nowrap" }}
              onClick={onClose}
            >
              关闭
            </button>
          </div>
        </div>

        {error && <div className="error-banner">{error}</div>}

        {detail && (
          <div className="detail-grid">
            <div className="cover-box" style={{ borderRadius: 12, cursor: "default" }}>
              <AuthCoverImage movieId={detail.id} alt={detail.title} />
            </div>

            <div>
              <div className="meta-grid">
                <div><span>番号</span><strong>{detail.code || detail.externalId}</strong></div>
                <div><span>日期</span><strong>{detail.releaseDate || "-"}</strong></div>
                <div><span>时长</span><strong>{detail.duration || "-"}</strong></div>
                <div><span>片商</span><strong>{detail.studio || "-"}</strong></div>
                <div><span>入库时间</span><strong>{formatCreatedAt(detail.createdAt)}</strong></div>
              </div>

              {detail.actors.length > 0 && (
                <div style={{ marginBottom: 10 }}>
                  <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 4 }}>演员</div>
                  <div className="tags-row">
                    {detail.actors.map((a) => (
                      <span key={a} className="tag-chip actor-chip">
                        {a}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {detail.tags.length > 0 && (
                <div style={{ marginBottom: 12 }}>
                  <div style={{ fontSize: 12, color: "var(--muted)", marginBottom: 4 }}>类别标签</div>
                  <div className="tags-row">
                    {detail.tags.map((t) => (
                      <span key={t} className="tag-chip">
                        {t}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              <div style={{ display: "flex", flexWrap: "wrap", gap: 10, marginBottom: 16 }}>
                <button
                  className="btn btn-primary"
                  disabled={detail.magnets.length === 0}
                  onClick={() => handlePush(undefined)}
                >
                  一键推送最优磁力
                </button>
                {detail.detailUrl && (
                  <a
                    className="btn btn-secondary"
                    href={detail.detailUrl}
                    target="_blank"
                    rel="noreferrer"
                    style={{ textDecoration: "none" }}
                  >
                    打开原始详情页 ↗
                  </a>
                )}
              </div>

              <h4 style={{ margin: "8px 0" }}>磁力链接列表 ({detail.magnets.length})</h4>
              {detail.magnets.length === 0 ? (
                <p style={{ color: "var(--muted)", fontSize: 13 }}>暂无磁力链接</p>
              ) : (
                detail.magnets.map((m) => (
                  <div
                    key={m.id}
                    className={`magnet-item ${m.isRecommended ? "magnet-recommended" : ""}`}
                  >
                    <div className="magnet-meta">
                      <div style={{ fontWeight: 600, fontSize: 13, display: "flex", flexWrap: "wrap", alignItems: "center", gap: 6 }}>
                        <span>{m.fileName || m.infoHash}</span>
                        {m.sizeText && <span style={{ color: "#93c5fd" }}>({m.sizeText})</span>}
                        {m.isRecommended && <span className="badge badge-recommend">★ 一键默认最优</span>}
                        {m.pushedCount > 0 && (
                          <span className="badge status-completed">已推送 {m.pushedCount} 次</span>
                        )}
                      </div>
                      <div className="magnet-uri">{m.magnetUri}</div>
                    </div>
                    <button
                      className="btn btn-primary btn-sm"
                      onClick={() => handlePush(m.id)}
                    >
                      选择下载
                    </button>
                  </div>
                ))
              )}
            </div>
          </div>
        )}

        {detail && detail.imageCount > 0 && (
          <div style={{ marginTop: 18 }}>
            <h4 style={{ margin: "8px 0" }}>剧照 ({detail.imageCount})</h4>
            <div className="gallery-grid">
              {Array.from({ length: detail.imageCount }, (_, i) => (
                <AuthGalleryImage
                  key={i}
                  movieId={detail.id}
                  index={i}
                  alt={`${detail.title} 剧照 ${i + 1}`}
                  onClick={() => setPreviewIndex(i)}
                />
              ))}
            </div>
          </div>
        )}

        <div style={{ marginTop: 20 }}>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 10,
              flexWrap: "wrap",
              marginBottom: 10,
            }}
          >
            <h4 style={{ margin: 0 }}>相关推荐 ({similar.length})</h4>
            <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
              {similarSelecting ? (
                <>
                  <span style={{ fontSize: 12, color: "var(--muted)" }}>
                    已选 {selectedSimilarIds.length} 部
                  </span>
                  <button
                    className="btn btn-secondary btn-sm"
                    onClick={() =>
                      setSelectedSimilarIds(
                        selectedSimilarIds.length === similar.length
                          ? []
                          : similar.map((item) => item.id)
                      )
                    }
                  >
                    {similar.length > 0 && selectedSimilarIds.length === similar.length
                      ? "取消全选"
                      : "全选"}
                  </button>
                  <button
                    className="btn btn-danger btn-sm"
                    disabled={selectedSimilarIds.length === 0 || deletingSimilar}
                    onClick={handleDeleteSimilar}
                  >
                    {deletingSimilar
                      ? "删除中..."
                      : `删除选中 (${selectedSimilarIds.length})`}
                  </button>
                  <button
                    className="btn btn-secondary btn-sm"
                    disabled={deletingSimilar}
                    onClick={() => {
                      setSimilarSelecting(false);
                      setSelectedSimilarIds([]);
                    }}
                  >
                    取消
                  </button>
                </>
              ) : (
                <button
                  className="btn btn-secondary btn-sm"
                  disabled={similar.length === 0 || similarLoading}
                  onClick={() => setSimilarSelecting(true)}
                >
                  管理
                </button>
              )}
            </div>
          </div>

          {similarLoading ? (
            <p style={{ color: "var(--muted)", fontSize: 13 }}>加载相关推荐...</p>
          ) : similar.length === 0 ? (
            <p style={{ color: "var(--muted)", fontSize: 13 }}>暂无相关推荐</p>
          ) : (
            <div className="similar-grid">
              {similar.map((item) => {
                const selected = selectedSimilarIds.includes(item.id);
                return (
                  <button
                    key={item.id}
                    type="button"
                    className={`similar-card ${selected ? "selected" : ""}`}
                    title={item.title}
                    onClick={() =>
                      similarSelecting ? toggleSimilarSelected(item.id) : openMovie(item.id)
                    }
                  >
                    {similarSelecting && (
                      <span className="similar-check">{selected ? "✓" : ""}</span>
                    )}
                    <div className="similar-cover">
                      <AuthCoverImage movieId={item.id} alt={item.title} />
                    </div>
                    <span className="similar-code">{item.code || item.externalId}</span>
                    <span className="similar-title">{item.title}</span>
                    <span className="similar-meta">
                      <span className="similar-match">
                        {MATCH_LABELS[item.matchType] || "相似"}
                      </span>
                      <span className="similar-source">{item.sourceName || item.sourceId}</span>
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {detail && previewIndex !== null && (
          <div className="gallery-preview-overlay" onClick={() => setPreviewIndex(null)}>
            <AuthGalleryImage movieId={detail.id} index={previewIndex} alt="剧照预览" />
            <button
              type="button"
              className="btn btn-secondary btn-sm gallery-preview-close"
              onClick={(e) => {
                e.stopPropagation();
                setPreviewIndex(null);
              }}
            >
              关闭
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
