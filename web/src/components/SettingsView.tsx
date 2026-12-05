import { useEffect, useState } from "react";
import {
  changePassword,
  getNetworkSettings,
  getSavedToken,
  listPlugins,
  updateNetworkSettings,
  updatePlugin,
} from "../api";
import type { NetworkSettings, PluginItem } from "../types";

interface Props {
  onToast: (msg: string) => void;
}

export function SettingsView({ onToast }: Props) {
  const [net, setNet] = useState<NetworkSettings | null>(null);
  const [plugins, setPlugins] = useState<PluginItem[]>([]);
  const [cookiesJson, setCookiesJson] = useState("{}");
  const [siteProxiesJson, setSiteProxiesJson] = useState("{}");
  const [pluginDrafts, setPluginDrafts] = useState<Record<string, string>>({});
  const [oldPwd, setOldPwd] = useState("");
  const [newPwd, setNewPwd] = useState("");

  const loadAll = async () => {
    const [n, p] = await Promise.all([getNetworkSettings(), listPlugins()]);
    setNet(n);
    setCookiesJson(JSON.stringify(n.cfBypass.cookies || {}, null, 2));
    setSiteProxiesJson(JSON.stringify(n.siteProxies || {}, null, 2));
    setPlugins(p.items);
    const drafts: Record<string, string> = {};
    for (const item of p.items) {
      drafts[`${item.kind}:${item.id}`] = JSON.stringify(item.config, null, 2);
    }
    setPluginDrafts(drafts);
  };

  useEffect(() => {
    loadAll().catch((e) => onToast(e instanceof Error ? e.message : "读取配置失败"));
  }, []);

  const handleSaveNetwork = async () => {
    if (!net) return;
    try {
      const parsedCookies = JSON.parse(cookiesJson || "{}");
      const parsedSiteProxies = JSON.parse(siteProxiesJson || "{}");
      const updated = await updateNetworkSettings({
        ...net,
        siteProxies: parsedSiteProxies,
        cfBypass: { ...net.cfBypass, cookies: parsedCookies },
      });
      setNet(updated);
      onToast("代理与 CF 绕过配置已保存（敏感凭证仅存服务端）");
    } catch (e) {
      onToast(e instanceof Error ? e.message : "保存失败，请检查 JSON 格式");
    }
  };

  const handleTogglePlugin = async (p: PluginItem) => {
    try {
      const updated = await updatePlugin(p.kind, p.id, { enabled: !p.enabled });
      setPlugins((prev) => prev.map((it) => (it.kind === p.kind && it.id === p.id ? updated : it)));
      onToast(`${p.manifest.name} 已${updated.enabled ? "启用" : "禁用"}`);
    } catch (e) {
      onToast(e instanceof Error ? e.message : "操作失败");
    }
  };

  const handleSavePluginConfig = async (p: PluginItem) => {
    try {
      const cfg = JSON.parse(pluginDrafts[`${p.kind}:${p.id}`] || "{}");
      const updated = await updatePlugin(p.kind, p.id, { config: cfg });
      setPlugins((prev) => prev.map((it) => (it.kind === p.kind && it.id === p.id ? updated : it)));
      setPluginDrafts((prev) => ({
        ...prev,
        [`${p.kind}:${p.id}`]: JSON.stringify(updated.config, null, 2),
      }));
      onToast(`${p.manifest.name} 参数已保存`);
    } catch (e) {
      onToast(e instanceof Error ? e.message : "插件配置 JSON 格式有误");
    }
  };

  const handlePasswordChange = async () => {
    try {
      await changePassword(oldPwd, newPwd);
      setOldPwd("");
      setNewPwd("");
      onToast("密码已更新，其他设备旧令牌已自动吊销");
    } catch (e) {
      onToast(e instanceof Error ? e.message : "密码修改失败");
    }
  };

  if (!net) return <p style={{ color: "var(--muted)" }}>加载系统配置中...</p>;

  return (
    <div>
      <div className="panel-card">
        <h3>网络代理与 Cloudflare 过墙配置</h3>
        <div className="form-grid">
          <div className="field">
            <label>
              全局代理地址 (HTTP / HTTPS / SOCKS5){" "}
              {net.proxyUrlConfigured ? "· 已配置" : ""}
            </label>
            <input
              value={net.proxyUrl}
              placeholder="例如 socks5://127.0.0.1:7890"
              onChange={(e) => setNet({ ...net, proxyUrl: e.target.value })}
            />
          </div>
          <div className="field">
            <label>请求超时 (ms)</label>
            <input
              type="number"
              value={net.timeoutMs}
              onChange={(e) => setNet({ ...net, timeoutMs: Number(e.target.value) || 20000 })}
            />
          </div>
          <div className="field">
            <label>
              FlareSolverr 求解地址 {net.cfBypass.solverUrlConfigured ? "· 已配置" : ""}
            </label>
            <input
              value={net.cfBypass.solverUrl}
              placeholder="例如 http://flaresolverr:8191/v1"
              onChange={(e) =>
                setNet({ ...net, cfBypass: { ...net.cfBypass, solverUrl: e.target.value } })
              }
            />
          </div>
          <div className="field">
            <label>User-Agent 会话复用</label>
            <input
              value={net.cfBypass.userAgent}
              onChange={(e) =>
                setNet({ ...net, cfBypass: { ...net.cfBypass, userAgent: e.target.value } })
              }
            />
          </div>
          <div className="field">
            <label>默认下载器插件 ID</label>
            <select
              value={net.defaultDownloaderId}
              onChange={(e) => setNet({ ...net, defaultDownloaderId: e.target.value })}
            >
              {plugins
                .filter((p) => p.kind === "downloader")
                .map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.manifest.name} ({p.id})
                  </option>
                ))}
            </select>
          </div>
          <div className="field">
            <label>默认保存路径</label>
            <input
              value={net.defaultSavePath}
              onChange={(e) => setNet({ ...net, defaultSavePath: e.target.value })}
            />
          </div>
        </div>

        <label style={{ display: "inline-flex", alignItems: "center", gap: 8, margin: "8px 0 14px" }}>
          <input
            type="checkbox"
            style={{ width: "auto" }}
            checked={net.cfBypass.enabled}
            onChange={(e) =>
              setNet({ ...net, cfBypass: { ...net.cfBypass, enabled: e.target.checked } })
            }
          />
          启用 Cloudflare 挑战自动绕过与 Cookie 复用
        </label>

        <div className="form-grid">
          <div className="field">
            <label>按站点代理覆盖 (JSON, key 为 sourceId)</label>
            <textarea
              rows={3}
              value={siteProxiesJson}
              onChange={(e) => setSiteProxiesJson(e.target.value)}
            />
          </div>
          <div className="field">
            <label>CF 会话 Cookies (JSON，服务端脱敏存储)</label>
            <textarea
              rows={3}
              value={cookiesJson}
              onChange={(e) => setCookiesJson(e.target.value)}
            />
          </div>
        </div>

        <button className="btn btn-primary" onClick={handleSaveNetwork}>
          保存网络与 CF 配置
        </button>
      </div>

      <div className="panel-card">
        <h3>采集与下载插件管理</h3>
        {plugins.map((p) => (
          <div
            key={`${p.kind}:${p.id}`}
            style={{
              border: "1px solid var(--border)",
              borderRadius: 10,
              padding: 14,
              marginBottom: 12,
              background: "var(--bg)",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
              <div>
                <strong>{p.manifest.name}</strong>{" "}
                <span className="tag-chip">{p.kind === "scraper" ? "采集插件" : "下载插件"}</span>{" "}
                <span style={{ color: "var(--muted)", fontSize: 12 }}>
                  {p.id} v{p.manifest.version}
                </span>
              </div>
              <button
                className={`btn btn-sm ${p.enabled ? "btn-primary" : "btn-secondary"}`}
                onClick={() => handleTogglePlugin(p)}
              >
                {p.enabled ? "已启用（点击禁用）" : "已禁用（点击启用）"}
              </button>
            </div>
            <div style={{ marginTop: 10 }}>
              <textarea
                rows={4}
                style={{ fontFamily: "monospace", fontSize: 12 }}
                value={pluginDrafts[`${p.kind}:${p.id}`] || "{}"}
                onChange={(e) =>
                  setPluginDrafts((prev) => ({ ...prev, [`${p.kind}:${p.id}`]: e.target.value }))
                }
              />
              <button
                className="btn btn-secondary btn-sm"
                style={{ marginTop: 8 }}
                onClick={() => handleSavePluginConfig(p)}
              >
                保存插件参数
              </button>
            </div>
          </div>
        ))}
      </div>

      <div className="panel-card">
        <h3>账号安全与浏览器油猴脚本令牌</h3>
        <div className="form-grid">
          <div>
            <div className="field">
              <label>当前密码</label>
              <input type="password" value={oldPwd} onChange={(e) => setOldPwd(e.target.value)} />
            </div>
            <div className="field">
              <label>新密码（至少 6 位）</label>
              <input type="password" value={newPwd} onChange={(e) => setNewPwd(e.target.value)} />
            </div>
            <button className="btn btn-primary" onClick={handlePasswordChange}>
              修改登录密码
            </button>
          </div>
          <div>
            <div className="field">
              <label>当前 Bearer Token（用于油猴脚本 avspider-helper.user.js）</label>
              <textarea rows={3} readOnly value={getSavedToken()} />
            </div>
            <button
              className="btn btn-secondary"
              onClick={() => {
                navigator.clipboard?.writeText(getSavedToken());
                onToast("Token 已复制到剪贴板");
              }}
            >
              复制 Token
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
