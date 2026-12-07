import { useEffect, useState } from "react";
import {
  changePassword,
  deleteCustomSource,
  getNetworkSettings,
  getSavedToken,
  listCustomSources,
  listPlugins,
  runScrape,
  testFlareSolverrConnection,
  testProxyConnection,
  updateCustomSource,
  updateNetworkSettings,
  updatePlugin,
} from "../api";
import type {
  CustomSource,
  NetworkSettings,
  NetworkTestResult,
  PluginItem,
  PluginSchemaField,
} from "../types";
import { CustomSourceWizard, ScraperGuide } from "./CustomSourceWizard";

interface Props {
  onToast: (msg: string) => void;
}

function getNestedValue(obj: Record<string, unknown>, path: string): unknown {
  return path.split(".").reduce<unknown>((acc, key) => {
    if (acc && typeof acc === "object" && !Array.isArray(acc)) {
      return (acc as Record<string, unknown>)[key];
    }
    return undefined;
  }, obj);
}

function setNestedValue(obj: Record<string, unknown>, path: string, value: unknown): Record<string, unknown> {
  const parts = path.split(".");
  const clone: Record<string, unknown> = { ...obj };
  let cur = clone;
  for (let i = 0; i < parts.length - 1; i++) {
    const k = parts[i];
    const next = cur[k];
    cur[k] = next && typeof next === "object" && !Array.isArray(next) ? { ...(next as Record<string, unknown>) } : {};
    cur = cur[k] as Record<string, unknown>;
  }
  cur[parts[parts.length - 1]] = value;
  return clone;
}

export function SettingsView({ onToast }: Props) {
  const [net, setNet] = useState<NetworkSettings | null>(null);
  const [plugins, setPlugins] = useState<PluginItem[]>([]);
  const [cookiesText, setCookiesText] = useState("");
  const [siteProxiesText, setSiteProxiesText] = useState("");
  const [pluginConfigs, setPluginConfigs] = useState<Record<string, Record<string, unknown>>>({});
  const [pluginJsonFallback, setPluginJsonFallback] = useState<Record<string, string>>({});
  const [proxyTest, setProxyTest] = useState<NetworkTestResult | null>(null);
  const [testingProxy, setTestingProxy] = useState(false);
  const [cfTest, setCfTest] = useState<NetworkTestResult | null>(null);
  const [testingCf, setTestingCf] = useState(false);
  const [oldPwd, setOldPwd] = useState("");
  const [newPwd, setNewPwd] = useState("");
  const [customSources, setCustomSources] = useState<CustomSource[]>([]);
  const [editingSource, setEditingSource] = useState<CustomSource | null>(null);
  const [wizardKey, setWizardKey] = useState(0);
  const [collectingId, setCollectingId] = useState<string | null>(null);

  const loadAll = async () => {
    const [n, p, cs] = await Promise.all([
      getNetworkSettings(),
      listPlugins(),
      listCustomSources(),
    ]);
    setNet(n);
    setCookiesText(
      Object.entries(n.cfBypass.cookies || {})
        .map(([k, v]) => `${k}=${v}`)
        .join("; ")
    );
    setSiteProxiesText(
      Object.entries(n.siteProxies || {})
        .map(([k, v]) => `${k}=${v}`)
        .join("\n")
    );
    setPlugins(p.items);
    setCustomSources(cs.items);
    const cfgMap: Record<string, Record<string, unknown>> = {};
    const jsonMap: Record<string, string> = {};
    for (const item of p.items) {
      const key = `${item.kind}:${item.id}`;
      cfgMap[key] = item.config || {};
      jsonMap[key] = JSON.stringify(item.config || {}, null, 2);
    }
    setPluginConfigs(cfgMap);
    setPluginJsonFallback(jsonMap);
  };

  useEffect(() => {
    loadAll().catch((e) => onToast(e instanceof Error ? e.message : "读取配置失败"));
  }, []);

  const handleSaveNetwork = async () => {
    if (!net) return;
    try {
      const parsedCookies: Record<string, string> = {};
      for (const part of cookiesText.split(";")) {
        const trimmed = part.trim();
        const idx = trimmed.indexOf("=");
        if (idx > 0) {
          parsedCookies[trimmed.slice(0, idx).trim()] = trimmed.slice(idx + 1).trim();
        }
      }
      const parsedSiteProxies: Record<string, string> = {};
      for (const line of siteProxiesText.split(/\r?\n/)) {
        const trimmed = line.trim();
        const idx = trimmed.indexOf("=");
        if (idx > 0) {
          parsedSiteProxies[trimmed.slice(0, idx).trim()] = trimmed.slice(idx + 1).trim();
        }
      }
      const updated = await updateNetworkSettings({
        ...net,
        siteProxies: parsedSiteProxies,
        cfBypass: { ...net.cfBypass, cookies: parsedCookies },
      });
      setNet(updated);
      onToast("代理、CF 绕过与定时采集配置已保存（敏感凭证仅存服务端）");
    } catch (e) {
      onToast(e instanceof Error ? e.message : "保存失败");
    }
  };

  const handleTestProxy = async () => {
    if (!net) return;
    setTestingProxy(true);
    try {
      const res = await testProxyConnection(net.proxyUrl);
      setProxyTest(res);
    } catch (e) {
      setProxyTest({ ok: false, latencyMs: 0, message: e instanceof Error ? e.message : "测试失败" });
    } finally {
      setTestingProxy(false);
    }
  };

  const handleTestFlareSolverr = async () => {
    if (!net) return;
    setTestingCf(true);
    try {
      const res = await testFlareSolverrConnection(net.cfBypass.solverUrl);
      setCfTest(res);
    } catch (e) {
      setCfTest({ ok: false, latencyMs: 0, message: e instanceof Error ? e.message : "测试失败" });
    } finally {
      setTestingCf(false);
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

  const handleFieldChange = (pKey: string, field: PluginSchemaField, rawVal: string | boolean) => {
    setPluginConfigs((prev) => {
      const cur = prev[pKey] || {};
      let parsedVal: unknown = rawVal;
      if (field.type === "number" && typeof rawVal === "string") {
        parsedVal = rawVal === "" ? 0 : Number(rawVal);
      }
      return { ...prev, [pKey]: setNestedValue(cur, field.key, parsedVal) };
    });
  };

  const handleSavePluginConfig = async (p: PluginItem) => {
    const pKey = `${p.kind}:${p.id}`;
    try {
      const cfg = p.manifest.configSchema?.length
        ? pluginConfigs[pKey] || {}
        : JSON.parse(pluginJsonFallback[pKey] || "{}");
      const updated = await updatePlugin(p.kind, p.id, { config: cfg });
      setPlugins((prev) => prev.map((it) => (it.kind === p.kind && it.id === p.id ? updated : it)));
      setPluginConfigs((prev) => ({ ...prev, [pKey]: updated.config || {} }));
      setPluginJsonFallback((prev) => ({ ...prev, [pKey]: JSON.stringify(updated.config || {}, null, 2) }));
      onToast(`${p.manifest.name} 参数已保存`);
    } catch (e) {
      onToast(e instanceof Error ? e.message : "保存插件参数失败");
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

  const handleCustomSaved = async () => {
    const res = await listCustomSources();
    setCustomSources(res.items);
    if (editingSource) {
      const updated = res.items.find((it) => it.id === editingSource.id);
      setEditingSource(updated || null);
    } else {
      setWizardKey((k) => k + 1);
    }
  };

  const handleToggleCustom = async (source: CustomSource) => {
    try {
      const updated = await updateCustomSource(source.id, { enabled: !source.enabled });
      setCustomSources((prev) => prev.map((it) => (it.id === source.id ? updated : it)));
      onToast(`${source.name} 已${updated.enabled ? "启用" : "禁用"}`);
    } catch (e) {
      onToast(e instanceof Error ? e.message : "操作失败");
    }
  };

  const handleDeleteCustom = async (source: CustomSource) => {
    if (!window.confirm(`确定删除采集源“${source.name}”吗？已入库影片不会删除。`)) return;
    try {
      await deleteCustomSource(source.id);
      setCustomSources((prev) => prev.filter((it) => it.id !== source.id));
      if (editingSource?.id === source.id) setEditingSource(null);
      onToast("采集源已删除");
    } catch (e) {
      onToast(e instanceof Error ? e.message : "删除失败");
    }
  };

  const handleCollectCustom = async (source: CustomSource) => {
    setCollectingId(source.id);
    try {
      const pages = source.definition?.behavior?.maxPagesPerRun || 1;
      const res = await runScrape({ sourceId: source.id, pages, skipExisting: true });
      const noMagnet = res.noMagnetSkipped ?? 0;
      onToast(
        `采集完成：新增 ${res.savedCount} 部，跳过 ${res.skippedCount ?? 0} 部` +
          (noMagnet > 0 ? `，${noMagnet} 部无磁力未入库` : "")
      );
    } catch (e) {
      onToast(e instanceof Error ? e.message : "采集失败");
    } finally {
      setCollectingId(null);
    }
  };

  if (!net) return <p style={{ color: "var(--muted)" }}>加载系统配置中...</p>;

  return (
    <div>
      <div className="panel-card">
        <h3>网络代理、Cloudflare 过墙与连通性测试</h3>
        <div className="form-grid">
          <div className="field">
            <label>
              全局代理地址 (HTTP / HTTPS / SOCKS5) {net.proxyUrlConfigured ? "· 已配置" : ""}
            </label>
            <div style={{ display: "flex", gap: 8 }}>
              <input
                value={net.proxyUrl}
                placeholder="例如 http://127.0.0.1:7890 或 socks5://127.0.0.1:7890"
                onChange={(e) => setNet({ ...net, proxyUrl: e.target.value })}
              />
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                style={{ whiteSpace: "nowrap" }}
                disabled={testingProxy}
                onClick={handleTestProxy}
              >
                {testingProxy ? "测试中..." : "测试代理"}
              </button>
            </div>
            {proxyTest && (
              <div className={proxyTest.ok ? "ok-banner" : "error-banner"} style={{ marginTop: 6, marginBottom: 0 }}>
                {proxyTest.message}
              </div>
            )}
          </div>

          <div className="field">
            <label>
              FlareSolverr 求解地址 {net.cfBypass.solverUrlConfigured ? "· 已配置" : ""}
            </label>
            <div style={{ display: "flex", gap: 8 }}>
              <input
                value={net.cfBypass.solverUrl}
                placeholder="例如 http://127.0.0.1:8191/v1"
                onChange={(e) =>
                  setNet({ ...net, cfBypass: { ...net.cfBypass, solverUrl: e.target.value } })
                }
              />
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                style={{ whiteSpace: "nowrap" }}
                disabled={testingCf}
                onClick={handleTestFlareSolverr}
              >
                {testingCf ? "测试中..." : "测试 CF"}
              </button>
            </div>
            {cfTest && (
              <div className={cfTest.ok ? "ok-banner" : "error-banner"} style={{ marginTop: 6, marginBottom: 0 }}>
                {cfTest.message}
              </div>
            )}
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
            <label>User-Agent 会话复用</label>
            <input
              value={net.cfBypass.userAgent}
              onChange={(e) =>
                setNet({ ...net, cfBypass: { ...net.cfBypass, userAgent: e.target.value } })
              }
            />
          </div>
          <div className="field">
            <label>默认下载器插件</label>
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

        <label style={{ display: "inline-flex", alignItems: "center", gap: 8, margin: "10px 0 14px" }}>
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
            <label>按站点代理覆盖（每行一条：sourceId=代理地址）</label>
            <textarea
              rows={2}
              placeholder="javdb=http://127.0.0.1:7890"
              value={siteProxiesText}
              onChange={(e) => setSiteProxiesText(e.target.value)}
            />
          </div>
          <div className="field">
            <label>全局 CF Cookies（分号分隔 key=value，服务端脱敏保存）</label>
            <textarea
              rows={2}
              placeholder="cf_clearance=..."
              value={cookiesText}
              onChange={(e) => setCookiesText(e.target.value)}
            />
          </div>
        </div>

        <hr style={{ border: "none", borderTop: "1px solid var(--border)", margin: "18px 0" }} />
        <h4 style={{ margin: "0 0 10px" }}>每日定时自动采集</h4>
        <div className="form-grid">
          <div className="field">
            <label>定时任务开关</label>
            <label style={{ display: "inline-flex", alignItems: "center", gap: 8, color: "var(--text)" }}>
              <input
                type="checkbox"
                style={{ width: "auto" }}
                checked={net.autoScrapeEnabled}
                onChange={(e) => setNet({ ...net, autoScrapeEnabled: e.target.checked })}
              />
              每天自动采集入库（跳过已入库影片）
            </label>
          </div>
          <div className="field">
            <label>每日触发时间（24小时制）</label>
            <input
              type="time"
              value={net.autoScrapeTime}
              onChange={(e) => setNet({ ...net, autoScrapeTime: e.target.value })}
            />
          </div>
          <div className="field">
            <label>定时采集插件</label>
            <select
              value={net.autoScrapeSourceId}
              onChange={(e) => setNet({ ...net, autoScrapeSourceId: e.target.value })}
            >
              {plugins
                .filter((p) => p.kind === "scraper")
                .map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.manifest.name} ({p.id})
                  </option>
                ))}
              {customSources
                .filter((s) => s.enabled)
                .map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}（自定义）
                  </option>
                ))}
            </select>
          </div>
          <div className="field">
            <label>每次采集页数</label>
            <input
              type="number"
              min={1}
              max={20}
              value={net.autoScrapePages}
              onChange={(e) => setNet({ ...net, autoScrapePages: Number(e.target.value) || 5 })}
            />
          </div>
        </div>
        {net.lastAutoScrapeMessage && (
          <p style={{ fontSize: 12, color: "var(--muted)", marginTop: 4 }}>
            最近一次自动采集（{net.lastAutoScrapeAt ? new Date(net.lastAutoScrapeAt).toLocaleString() : "-"}）：{net.lastAutoScrapeMessage}
          </p>
        )}

        <button className="btn btn-primary" style={{ marginTop: 8 }} onClick={handleSaveNetwork}>
          保存网络、CF 与定时配置
        </button>
      </div>

      <div className="panel-card">
        <h3>采集与下载插件管理（表单可视化配置）</h3>
        {plugins.map((p) => {
          const pKey = `${p.kind}:${p.id}`;
          const cfg = pluginConfigs[pKey] || {};
          const schema = p.manifest.configSchema || [];
          return (
            <div
              key={pKey}
              style={{
                border: "1px solid var(--border)",
                borderRadius: 12,
                padding: 16,
                marginBottom: 14,
                background: "var(--bg)",
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, marginBottom: 12 }}>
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

              {schema.length > 0 ? (
                <div className="form-grid">
                  {schema.map((field) => {
                    const val = getNestedValue(cfg, field.key);
                    if (field.type === "boolean") {
                      return (
                        <div key={field.key} className="field">
                          <label>{field.label}</label>
                          <label style={{ display: "inline-flex", alignItems: "center", gap: 8, color: "var(--text)" }}>
                            <input
                              type="checkbox"
                              style={{ width: "auto" }}
                              checked={Boolean(val)}
                              onChange={(e) => handleFieldChange(pKey, field, e.target.checked)}
                            />
                            {field.helpText || "启用"}
                          </label>
                        </div>
                      );
                    }
                    return (
                      <div key={field.key} className="field">
                        <label>{field.label}</label>
                        <input
                          type={field.type === "password" ? "password" : field.type === "number" ? "number" : "text"}
                          value={val === undefined || val === null ? "" : String(val)}
                          placeholder={field.placeholder || ""}
                          onChange={(e) => handleFieldChange(pKey, field, e.target.value)}
                        />
                        {field.helpText && (
                          <span style={{ fontSize: 11, color: "var(--muted)" }}>{field.helpText}</span>
                        )}
                      </div>
                    );
                  })}
                </div>
              ) : (
                <textarea
                  rows={3}
                  style={{ fontFamily: "monospace", fontSize: 12 }}
                  value={pluginJsonFallback[pKey] || "{}"}
                  onChange={(e) =>
                    setPluginJsonFallback((prev) => ({ ...prev, [pKey]: e.target.value }))
                  }
                />
              )}

              <button
                className="btn btn-secondary btn-sm"
                style={{ marginTop: 8 }}
                onClick={() => handleSavePluginConfig(p)}
              >
                保存 {p.manifest.name} 参数
              </button>
            </div>
          );
        })}
      </div>

      <div className="panel-card">
        <h3>自定义采集源（分步录入规则）</h3>
        <p style={{ fontSize: 12, color: "var(--muted)", marginTop: 0 }}>
          按向导分步配置：列表地址 → 抓取 HTML 并测试列表字段 → 配置详情字段 → 配置磁力
          HTML/接口规则与网络防风控策略。采集入库时只有拿到磁力链接的影片才会保存。
        </p>
        {!editingSource && <ScraperGuide />}
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 14 }}>
          <button
            className="btn btn-primary btn-sm"
            onClick={() => {
              setEditingSource(null);
              setWizardKey((k) => k + 1);
            }}
          >
            + 新建采集源
          </button>
          <button
            className="btn btn-secondary btn-sm"
            onClick={() =>
              listCustomSources()
                .then((res) => setCustomSources(res.items))
                .catch((e) => onToast(e instanceof Error ? e.message : "刷新失败"))
            }
          >
            刷新列表
          </button>
        </div>

        {customSources.length === 0 ? (
          <p style={{ color: "var(--muted)", fontSize: 13 }}>
            暂无自定义采集源，点击“新建采集源”按向导录入第一个站点。
          </p>
        ) : (
          customSources.map((source) => (
            <div
              key={source.id}
              style={{
                border: "1px solid var(--border)",
                borderRadius: 12,
                padding: "12px 14px",
                marginBottom: 10,
                background: "var(--bg)",
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: 10,
                flexWrap: "wrap",
              }}
            >
              <div>
                <strong>{source.name}</strong>
                <span className="tag-chip" style={{ marginLeft: 8 }}>
                  {source.enabled ? "已启用" : "已禁用"}
                </span>
                <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 3 }}>
                  {source.id} · 列表规则 {Object.keys(source.definition?.list?.fields || {}).length} 项 ·
                  磁力方式 {source.definition?.detail?.magnets?.mode || "html"}
                </div>
              </div>
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                <button
                  className="btn btn-secondary btn-sm"
                  disabled={collectingId === source.id}
                  onClick={() => handleCollectCustom(source)}
                >
                  {collectingId === source.id ? "采集中..." : "采集此源"}
                </button>
                <button className="btn btn-secondary btn-sm" onClick={() => setEditingSource(source)}>
                  编辑
                </button>
                <button
                  className={`btn btn-sm ${source.enabled ? "btn-secondary" : "btn-primary"}`}
                  onClick={() => handleToggleCustom(source)}
                >
                  {source.enabled ? "禁用" : "启用"}
                </button>
                <button className="btn btn-danger btn-sm" onClick={() => handleDeleteCustom(source)}>
                  删除
                </button>
              </div>
            </div>
          ))
        )}

        <hr style={{ border: "none", borderTop: "1px solid var(--border)", margin: "18px 0" }} />
        <h4 style={{ margin: "0 0 12px" }}>
          {editingSource ? `编辑采集源：${editingSource.name}` : "新建采集源向导"}
        </h4>
        <CustomSourceWizard
          key={editingSource ? editingSource.id : `new-${wizardKey}`}
          editing={editingSource}
          onToast={onToast}
          onSaved={handleCustomSaved}
        />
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
