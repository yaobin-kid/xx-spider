import { useEffect, useState } from "react";
import { deleteMovie, getMovieDetail } from "../api";
import type { MovieDetail } from "../types";
import { AuthCoverImage } from "./AuthCoverImage";
import { AuthGalleryImage } from "./AuthGalleryImage";

interface Props {
  movieId: number;
  onClose: () => void;
  onDeleted?: () => void;
  onViewedChanged?: () => void;
  onPushDownload: (movieId: number, magnetId?: number) => Promise<void>;
  statusLabel: (status: string) => string;
}

export function MovieDetailModal({
  movieId,
  onClose,
  onDeleted,
  onViewedChanged,
  onPushDownload,
  statusLabel,
}: Props) {
  const [detail, setDetail] = useState<MovieDetail | null>(null);
  const [error, setError] = useState("");
  const [deleting, setDeleting] = useState(false);
  // 点击剧照后的放大预览序号
  const [previewIndex, setPreviewIndex] = useState<number | null>(null);

  const loadDetail = async () => {
    try {
      const d = await getMovieDetail(movieId);
      setDetail(d);
      onViewedChanged?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载详情失败");
    }
  };

  useEffect(() => {
    loadDetail();
  }, [movieId]);

  const handlePush = async (magnetId?: number) => {
    await onPushDownload(movieId, magnetId);
    await loadDetail();
  };

  const handleDelete = async () => {
    if (!window.confirm("确定删除这部影片吗？本地封面、剧照、详情和下载记录会一并删除，下载器中的任务不受影响。")) {
      return;
    }
    setDeleting(true);
    try {
      await deleteMovie(movieId);
      onDeleted?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "删除失败");
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-panel" onClick={(e) => e.stopPropagation()}>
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
