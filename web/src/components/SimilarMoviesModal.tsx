import { useEffect, useState } from "react";
import { deleteMovies, listSimilarGroups } from "../api";
import type { SimilarGroup } from "../types";
import { AuthCoverImage } from "./AuthCoverImage";

interface Props {
  onClose: () => void;
  /** 打开某部影片的详情（详情里还能继续看相关推荐） */
  onOpenMovie: (movieId: number) => void;
  /** 批量删除后通知首页刷新列表 */
  onMoviesChanged?: () => void;
}

/**
 * 相似影片板块（对齐 iOS 端）：把同番号的影片（多为不同采集源）聚成组，
 * 方便在 PC 上快速发现重复并批量删除；删除会留下墓碑，采集时不会再次入库。
 */
export function SimilarMoviesModal({ onClose, onOpenMovie, onMoviesChanged }: Props) {
  const [groups, setGroups] = useState<SimilarGroup[]>([]);
  const [loading, setLoading] = useState(false);
  const [selecting, setSelecting] = useState(false);
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState("");

  const load = async () => {
    setLoading(true);
    setError("");
    try {
      const res = await listSimilarGroups(40, 2);
      setGroups(res.groups);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载相似影片失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const allIds = groups.flatMap((group) => group.items.map((item) => item.id));
  const toggleSelected = (id: number) => {
    setSelectedIds((ids) =>
      ids.includes(id) ? ids.filter((item) => item !== id) : [...ids, id]
    );
  };

  const handleDeleteSelected = async () => {
    if (selectedIds.length === 0) return;
    if (
      !window.confirm(
        `确定删除选中的 ${selectedIds.length} 部影片吗？删除后会留下墓碑，采集时不会再次入库。`
      )
    ) {
      return;
    }
    setDeleting(true);
    try {
      const deleted = await deleteMovies(selectedIds);
      setSelectedIds([]);
      setSelecting(false);
      await load();
      onMoviesChanged?.();
      if (deleted === 0) setError("删除失败，请稍后重试");
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div
        className="modal-panel"
        style={{ maxWidth: "min(1100px, 94vw)" }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-header">
          <div style={{ flex: 1, minWidth: 0 }}>
            <h2 style={{ margin: 0, fontSize: 19 }}>相似影片</h2>
            <div style={{ color: "var(--muted)", fontSize: 13, marginTop: 6 }}>
              同一番号跨采集源的影片会聚成一组，共 {groups.length} 组；可批量删除重复条目。
            </div>
          </div>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexShrink: 0 }}>
            {selecting ? (
              <>
                <span style={{ fontSize: 12, color: "var(--muted)" }}>
                  已选 {selectedIds.length} 部
                </span>
                <button
                  className="btn btn-secondary btn-sm"
                  onClick={() =>
                    setSelectedIds(
                      allIds.length > 0 && selectedIds.length === allIds.length ? [] : allIds
                    )
                  }
                >
                  {allIds.length > 0 && selectedIds.length === allIds.length ? "取消全选" : "全选"}
                </button>
                <button
                  className="btn btn-danger btn-sm"
                  disabled={selectedIds.length === 0 || deleting}
                  onClick={handleDeleteSelected}
                >
                  {deleting ? "删除中..." : `删除选中 (${selectedIds.length})`}
                </button>
                <button
                  className="btn btn-secondary btn-sm"
                  disabled={deleting}
                  onClick={() => {
                    setSelecting(false);
                    setSelectedIds([]);
                  }}
                >
                  取消
                </button>
              </>
            ) : (
              <button
                className="btn btn-secondary btn-sm"
                disabled={allIds.length === 0 || loading}
                onClick={() => setSelecting(true)}
              >
                管理
              </button>
            )}
            <button className="btn btn-secondary btn-sm" onClick={onClose}>
              关闭
            </button>
          </div>
        </div>

        {error && <div className="error-banner">{error}</div>}

        {loading ? (
          <p style={{ color: "var(--muted)", fontSize: 13 }}>加载相似影片...</p>
        ) : groups.length === 0 ? (
          <p style={{ color: "var(--muted)", fontSize: 13 }}>
            暂无重复影片。只有同一番号出现在多个采集源时才会聚到相似影片里。
          </p>
        ) : (
          groups.map((group) => (
            <div key={group.key} style={{ marginBottom: 20 }}>
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 10,
                  marginBottom: 8,
                  flexWrap: "wrap",
                }}
              >
                <span className="code-pill">{group.code || group.key}</span>
                <strong style={{ fontSize: 13 }}>{group.title || "（无标题）"}</strong>
                <span style={{ fontSize: 12, color: "var(--muted)" }}>
                  {group.items.length} 个来源
                </span>
              </div>
              <div className="similar-grid">
                {group.items.map((item) => {
                  const selected = selectedIds.includes(item.id);
                  return (
                    <button
                      key={item.id}
                      type="button"
                      className={`similar-card ${selected ? "selected" : ""}`}
                      title={item.title}
                      onClick={() => (selecting ? toggleSelected(item.id) : onOpenMovie(item.id))}
                    >
                      {selecting && <span className="similar-check">{selected ? "✓" : ""}</span>}
                      <div className="similar-cover">
                        <AuthCoverImage movieId={item.id} alt={item.title} />
                      </div>
                      <span className="similar-code">{item.code || item.externalId}</span>
                      <span className="similar-title">{item.title}</span>
                      <span className="similar-meta">
                        <span className="similar-source">{item.sourceName || item.sourceId}</span>
                        <span className="badge status-queued">{item.downloadStatus === "completed" ? "已下载" : "未下载"}</span>
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
