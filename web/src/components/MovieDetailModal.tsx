import { useEffect, useState } from "react";
import { fetchDetailPageHtml, getMovieDetail } from "../api";
import type { MovieDetail } from "../types";
import { AuthCoverImage } from "./AuthCoverImage";

interface Props {
  movieId: number;
  onClose: () => void;
  onPushDownload: (movieId: number, magnetId?: number) => Promise<void>;
  statusLabel: (status: string) => string;
}

export function MovieDetailModal({ movieId, onClose, onPushDownload, statusLabel }: Props) {
  const [detail, setDetail] = useState<MovieDetail | null>(null);
  const [snapshotHtml, setSnapshotHtml] = useState<string | null>(null);
  const [showSnapshot, setShowSnapshot] = useState(false);
  const [loadingSnapshot, setLoadingSnapshot] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    getMovieDetail(movieId)
      .then(setDetail)
      .catch((e) => setError(e instanceof Error ? e.message : "加载详情失败"));
  }, [movieId]);

  const handleLoadSnapshot = async () => {
    if (snapshotHtml !== null) {
      setShowSnapshot((prev) => !prev);
      return;
    }
    setLoadingSnapshot(true);
    try {
      const html = await fetchDetailPageHtml(movieId);
      setSnapshotHtml(html);
      setShowSnapshot(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载本地详情页失败");
    } finally {
      setLoadingSnapshot(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-panel" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div>
            <h2 style={{ margin: 0, fontSize: 19 }}>{detail?.title || "加载中..."}</h2>
            {detail && (
              <div style={{ color: "var(--muted)", fontSize: 13, marginTop: 4 }}>
                来源：{detail.sourceId} · ID：{detail.externalId} · 状态：
                <span className={`badge status-${detail.downloadStatus}`} style={{ marginLeft: 4 }}>
                  {statusLabel(detail.downloadStatus)}
                </span>
              </div>
            )}
          </div>
          <button className="btn btn-secondary btn-sm" onClick={onClose}>
            关闭
          </button>
        </div>

        {error && <div className="error-banner">{error}</div>}

        {detail && (
          <>
            <div className="detail-grid">
              <div className="cover-box" style={{ borderRadius: 10, cursor: "default" }}>
                <AuthCoverImage movieId={detail.id} alt={detail.title} />
              </div>

              <div>
                <div className="tags-row" style={{ marginBottom: 12 }}>
                  {detail.tags.map((t) => (
                    <span key={t} className="tag-chip">
                      {t}
                    </span>
                  ))}
                </div>
                <div style={{ fontSize: 13, color: "var(--muted)", marginBottom: 12 }}>
                  <div>封面存储：{detail.hasLocalCover ? detail.coverLocalPath : "待拉取"}</div>
                  <div>详情快照：{detail.hasLocalDetail ? detail.detailLocalPath : "暂无"}</div>
                </div>

                <div style={{ display: "flex", gap: 10, marginBottom: 16 }}>
                  <button
                    className="btn btn-primary"
                    disabled={detail.magnets.length === 0}
                    onClick={() => onPushDownload(detail.id)}
                  >
                    一键推送最优磁力
                  </button>
                  <button
                    className="btn btn-secondary"
                    onClick={handleLoadSnapshot}
                    disabled={loadingSnapshot}
                  >
                    {loadingSnapshot
                      ? "读取快照中..."
                      : showSnapshot
                      ? "收起本地详情页快照"
                      : "查看本地详情页快照"}
                  </button>
                </div>

                <h4 style={{ margin: "8px 0" }}>磁力链接列表 ({detail.magnets.length})</h4>
                {detail.magnets.length === 0 ? (
                  <p style={{ color: "var(--muted)", fontSize: 13 }}>暂无磁力链接</p>
                ) : (
                  detail.magnets.map((m) => (
                    <div key={m.id} className="magnet-item">
                      <div className="magnet-meta">
                        <div style={{ fontWeight: 600, fontSize: 13 }}>
                          {m.fileName || m.infoHash}{" "}
                          {m.sizeText && <span style={{ color: "#93c5fd" }}>({m.sizeText})</span>}
                        </div>
                        <div className="magnet-uri">{m.magnetUri}</div>
                        <div style={{ fontSize: 11, color: "var(--muted)" }}>
                          已推送次数：{m.pushedCount}
                        </div>
                      </div>
                      <button
                        className="btn btn-primary btn-sm"
                        onClick={() => onPushDownload(detail.id, m.id)}
                      >
                        推送下载
                      </button>
                    </div>
                  ))
                )}
              </div>
            </div>

            {showSnapshot && snapshotHtml !== null && (
              <iframe
                title="本地详情页快照"
                className="snapshot-frame"
                sandbox="allow-same-origin"
                srcDoc={snapshotHtml}
              />
            )}
          </>
        )}
      </div>
    </div>
  );
}
