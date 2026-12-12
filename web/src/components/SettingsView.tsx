import { useEffect, useRef, useState } from "react";
import {
  changePassword,
  createCustomSource,
  clearCustomSourceMovies,
  deleteCustomSource,
  getNetworkSettings,
  getSavedToken,
  listCustomSources,
  listCustomScrapeLogs,
  listPlugins,
  runScrape,
  testFlareSolverrConnection,
  testProxyConnection,
  updateCustomSource,
  updateNetworkSettings,
  updatePlugin,
} from "../api";
import type {
  CustomScrapeLog,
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

type Section = "scrape" | "download" | "network" | "account";

const SECTIONS: Array<{ id: Section; label: string; hint: string }> = [
  { id: "scrape", label: "采集管理", hint: "采集插件、自定义采集源、定时采集" },
  { id: "download", label: "下载管理", hint: "下载插件与默认下载参数" },
  { id: "network", label: "网络设置", hint: "代理、Cloudflare 过墙、Cookie" },
  { id: "account", label: "账号安全", hint: "登录密码与脚本令牌" },
];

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

function parseKeyValueText(text: string, splitByLines: boolean): Record<string, string> {
  const result: Record<string, string> = {};
  const chunks = splitByLines ? text.split(/\r?\n/) : text.split(";");
  for (const chunk of chunks) {
    const trimmed = chunk.trim();
    const idx = trimmed.indexOf("=");
    if (idx > 0) {
      result[trimmed.slice(0, idx).trim()] = trimmed.slice(idx + 1).trim();
    }
  }
  return result;
}

/** 采集日志时间：后端存 UTC，这里按浏览器本地时区展示。 */
function formatLogTime(iso: string): string {
  if (!iso) return "-";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString();
}

export function SettingsView({ onToast }: Props) {
  const [section, setSection] = useState<Section>("scrape");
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
  const [clearingId, setClearingId] = useState<string | null>(null);
  const [collectResult, setCollectResult] = useState<{
    name: string;
    message: string;
    logs: string[];
  } | null>(null);
  // 采集日志：按采集源查看最近 10 次采集的统计
  const [logSource, setLogSource] = useState<CustomSource | null>(null);
  const [scrapeLogs, setScrapeLogs] = useState<CustomScrapeLog[]>([]);
  const [logsLoading, setLogsLoading] = useState(false);
  const [showGuide, setShowGuide] = useState(false);
  const importInputRef = useRef<HTMLInputElement | null>(null);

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

  const persistNetwork = async (overrides: Partial<NetworkSettings>, successMsg: string) => {
    if (!net) return;
    try {
      const payload: NetworkSettings = {
        ...net,
        ...overrides,
        siteProxies: parseKeyValueText(siteProxiesText, true),
        cfBypass: { ...net.cfBypass, cookies: parseKeyValueText(cookiesText, false), ...(overrides.cfBypass || {}) },
      };
      const updated = await updateNetworkSettings(payload);
      setNet(updated);
      onToast(successMsg);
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

  const handleClearCustomMovies = async (source: CustomSource) => {
    if (
      !window.confirm(
        `确定清空采集源“${source.name}”已入库的全部影片吗？封面、详情和剧照文件会一起删除，操作不可恢复。`,
      )
    )
      return;
    setClearingId(source.id);
    try {
      const res = await clearCustomSourceMovies(source.id);
      onToast(res.deleted > 0 ? `已清空 ${res.deleted} 部影片，可重新采集` : "该采集源暂无已入库影片");
    } catch (e) {
      onToast(e instanceof Error ? e.message : "清空失败");
    } finally {
      setClearingId(null);
    }
  };

  const loadScrapeLogs = async (source: CustomSource) => {
    setLogsLoading(true);
    try {
      const res = await listCustomScrapeLogs(source.id, 10);
      setScrapeLogs(res.items);
    } catch (e) {
      onToast(e instanceof Error ? e.message : "加载采集日志失败");
    } finally {
      setLogsLoading(false);
    }
  };

  const handleOpenLogs = async (source: CustomSource) => {
    if (logSource?.id === source.id) {
      setLogSource(null);
      return;
    }
    setLogSource(source);
    setScrapeLogs([]);
    await loadScrapeLogs(source);
  };

  const handleCollectCustom = async (source: CustomSource) => {
    setCollectingId(source.id);
    setCollectResult(null);
    try {
      const pages = source.definition?.behavior?.maxPagesPerRun || 1;
      const res = await runScrape({ sourceId: source.id, pages, skipExisting: true });
      const noMagnet = res.noMagnetSkipped ?? 0;
      const failed = res.detailFailedCount ?? 0;
      const tombstone = res.tombstoneSkipped ?? 0;
      onToast(
        `采集完成：新增 ${res.savedCount} 部，已存在跳过 ${res.skippedCount ?? 0} 部` +
          (tombstone > 0 ? `，墓碑跳过 ${tombstone} 部` : "") +
          (noMagnet > 0 ? `，${noMagnet} 部无磁力未入库` : "") +
          (failed > 0 ? `，${failed} 部详情抓取失败` : "")
      );
      setCollectResult({
        name: source.name,
        message: res.message || "",
        logs: (res.logs || []).concat(res.errors?.length ? [`异常：${res.errors.join(" | ")}`] : []),
      });
      if (logSource?.id === source.id) {
        await loadScrapeLogs(source);
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : "采集失败";
      onToast(msg);
      setCollectResult({ name: source.name, message: msg, logs: [] });
    } finally {
      setCollectingId(null);
    }
  };

  const handleExportSources = (sources: CustomSource[]) => {
    if (sources.length === 0) {
      onToast("没有可导出的采集源");
      return;
    }
    const payload = sources.map((s) => ({
      name: s.name,
      enabled: s.enabled,
      definition: s.definition,
    }));
    const data = sources.length === 1 ? payload[0] : payload;
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download =
      sources.length === 1
        ? `${sources[0].name || "custom-source"}.json`
        : "avspider-custom-sources.json";
    a.click();
    URL.revokeObjectURL(url);
    onToast(`已导出 ${sources.length} 个采集源`);
  };

  const handleImportSources = async (file: File) => {
    try {
      const parsed = JSON.parse(await file.text());
      const items = Array.isArray(parsed) ? parsed : [parsed];
      let imported = 0;
      for (const item of items) {
        const definition = item?.definition ?? item;
        if (!definition?.list?.itemSelector) continue;
        await createCustomSource({
          name: String(item?.name || `导入采集源 ${imported + 1}`),
          enabled: item?.enabled !== false,
          definition,
        });
        imported += 1;
      }
      if (imported > 0) {
        const res = await listCustomSources();
        setCustomSources(res.items);
      }
      onToast(imported > 0 ? `已导入 ${imported} 个采集源` : "文件中没有可导入的采集源");
    } catch (e) {
      onToast(e instanceof Error ? e.message : "导入失败，请检查 JSON 格式");
    }
  };

  const renderPluginCard = (p: PluginItem) => {
    const pKey = `${p.kind}:${p.id}`;
    const cfg = pluginConfigs[pKey] || {};
    const schema = p.manifest.configSchema || [];
    return (
      <div
        key={pKey}
        className="plugin-card"
      >
        <div className="plugin-card-head">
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
            onChange={(e) => setPluginJsonFallback((prev) => ({ ...prev, [pKey]: e.target.value }))}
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
  };

  if (!net) return <p style={{ color: "var(--muted)" }}>加载系统配置中...</p>;

  const scraperPlugins = plugins.filter((p) => p.kind === "scraper");
  const downloaderPlugins = plugins.filter((p) => p.kind === "downloader");
  const enabledDownloaders = downloaderPlugins.filter((p) => p.enabled);
  const enabledScrapers = scraperPlugins.filter((p) => p.enabled);

  return (
    <div>
      <div className="section-tabs">
        {SECTIONS.map((item) => (
          <button
            key={item.id}
            type="button"
            className={`section-tab ${section === item.id ? "active" : ""}`}
            onClick={() => setSection(item.id)}
          >
            <span className="section-tab-label">{item.label}</span>
            <span className="section-tab-hint">{item.hint}</span>
          </button>
        ))}
      </div>

      {section === "scrape" && (
        <>
          <div className="panel-card">
            <div className="panel-head">
              <h3>自定义采集源</h3>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                <button
                  className="btn btn-secondary btn-sm"
                  onClick={() => setShowGuide((v) => !v)}
                >
                  {showGuide ? "收起使用指南" : "采集器怎么用？"}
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
            </div>
            <p className="panel-desc">
              不用写代码，按向导录入一个网站的采集规则。只有成功拿到磁力链接的影片才会入库。
            </p>

            {showGuide && <ScraperGuide />}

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
                onClick={() => importInputRef.current?.click()}
              >
                导入采集源
              </button>
              <button
                className="btn btn-secondary btn-sm"
                disabled={customSources.length === 0}
                onClick={() => handleExportSources(customSources)}
              >
                导出全部
              </button>
              <input
                ref={importInputRef}
                type="file"
                accept=".json,application/json"
                style={{ display: "none" }}
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (file) handleImportSources(file);
                  e.target.value = "";
                }}
              />
            </div>

            {customSources.length === 0 ? (
              <p style={{ color: "var(--muted)", fontSize: 13 }}>
                暂无自定义采集源。点击“新建采集源”，按 4 个步骤依次填写即可。
              </p>
            ) : (
              customSources.map((source) => (
                <div key={source.id} className="source-row">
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
                    <button
                      className={`btn btn-sm ${logSource?.id === source.id ? "btn-primary" : "btn-secondary"}`}
                      onClick={() => handleOpenLogs(source)}
                    >
                      采集日志
                    </button>
                    <button className="btn btn-secondary btn-sm" onClick={() => setEditingSource(source)}>
                      编辑
                    </button>
                    <button
                      className="btn btn-secondary btn-sm"
                      onClick={() => handleExportSources([source])}
                    >
                      导出
                    </button>
                    <button
                      className={`btn btn-sm ${source.enabled ? "btn-secondary" : "btn-primary"}`}
                      onClick={() => handleToggleCustom(source)}
                    >
                      {source.enabled ? "禁用" : "启用"}
                    </button>
                    <button
                      className="btn btn-secondary btn-sm"
                      disabled={clearingId === source.id || collectingId === source.id}
                      onClick={() => handleClearCustomMovies(source)}
                    >
                      {clearingId === source.id ? "清理中..." : "清空数据"}
                    </button>
                    <button className="btn btn-danger btn-sm" onClick={() => handleDeleteCustom(source)}>
                      删除
                    </button>
                  </div>
                </div>
              ))
            )}

            {collectResult && (
              <div className="collect-result">
                <div className="panel-head">
                  <strong>采集结果：{collectResult.name}</strong>
                  <button
                    className="btn btn-secondary btn-sm"
                    onClick={() => setCollectResult(null)}
                  >
                    关闭
                  </button>
                </div>
                <p className="collect-summary">{collectResult.message || "采集已结束"}</p>
                {collectResult.logs.length > 0 && (
                  <details open>
                    <summary style={{ cursor: "pointer", fontSize: 12, color: "var(--primary)" }}>
                      详细日志（{collectResult.logs.length} 条）
                    </summary>
                    <pre className="collect-log">{collectResult.logs.join("\n")}</pre>
                  </details>
                )}
              </div>
            )}

            {logSource && (
              <div className="collect-result">
                <div className="panel-head">
                  <strong>采集日志：{logSource.name}（最近 10 次）</strong>
                  <div style={{ display: "flex", gap: 6 }}>
                    <button
                      className="btn btn-secondary btn-sm"
                      disabled={logsLoading}
                      onClick={() => loadScrapeLogs(logSource)}
                    >
                      {logsLoading ? "刷新中..." : "刷新"}
                    </button>
                    <button className="btn btn-secondary btn-sm" onClick={() => setLogSource(null)}>
                      关闭
                    </button>
                  </div>
                </div>
                {logsLoading && scrapeLogs.length === 0 ? (
                  <p className="collect-summary">加载中...</p>
                ) : scrapeLogs.length === 0 ? (
                  <p className="collect-summary" style={{ color: "var(--muted)" }}>
                    还没有采集记录，点“采集此源”后每次执行都会在这里留痕。
                  </p>
                ) : (
                  <div style={{ display: "grid", gap: 8, marginTop: 8 }}>
                    {scrapeLogs.map((log) => (
                      <details
                        key={log.id}
                        style={{
                          border: "1px solid var(--border)",
                          borderRadius: 8,
                          padding: "8px 10px",
                        }}
                      >
                        <summary style={{ cursor: "pointer", fontSize: 13 }}>
                          <span style={{ color: log.status === "ok" ? "var(--primary)" : "#f87171" }}>
                            {log.status === "ok" ? "成功" : "失败"}
                          </span>
                          {" · "}
                          {formatLogTime(log.startedAt)}
                          {" · "}
                          解析 {log.listItemCount} 条，入库 {log.savedCount} 条，已存在跳过{" "}
                          {log.skippedCount} 条，墓碑跳过 {log.tombstoneSkipped} 条
                          {log.noMagnetSkipped > 0 ? `，无磁力 ${log.noMagnetSkipped} 条` : ""}
                          {log.detailFailedCount > 0 ? `，详情失败 ${log.detailFailedCount} 条` : ""}
                        </summary>
                        <p className="collect-summary" style={{ marginTop: 6 }}>
                          {log.message || "无摘要"}
                        </p>
                        {log.logs.length > 0 && (
                          <pre className="collect-log">{log.logs.join("\n")}</pre>
                        )}
                      </details>
                    ))}
                  </div>
                )}
              </div>
            )}

            <hr style={{ border: "none", borderTop: "1px solid var(--border)", margin: "18px 0" }} />
            <CustomSourceWizard
              key={editingSource ? editingSource.id : `new-${wizardKey}`}
              editing={editingSource}
              onToast={onToast}
              onSaved={handleCustomSaved}
            />
          </div>

          <div className="panel-card">
            <div className="panel-head">
              <h3>定时自动采集</h3>
            </div>
            <p className="panel-desc">每天在指定时间自动抓取新影片，已入库的会自动跳过。</p>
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
                  每天自动采集入库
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
                <label>定时采集源（仅显示已启用）</label>
                <select
                  value={net.autoScrapeSourceId}
                  onChange={(e) => setNet({ ...net, autoScrapeSourceId: e.target.value })}
                >
                  {net.autoScrapeSourceId === "" && <option value="">（未选择，不会自动采集）</option>}
                  {enabledScrapers.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.manifest.name}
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
                {enabledScrapers.length + customSources.filter((s) => s.enabled).length === 0 && (
                  <span style={{ fontSize: 11, color: "var(--muted)" }}>
                    没有已启用的采集源，请先创建并启用自定义采集源
                  </span>
                )}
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
            <button
              className="btn btn-primary"
              style={{ marginTop: 8 }}
              onClick={() => persistNetwork({}, "定时采集配置已保存")}
            >
              保存定时采集配置
            </button>
          </div>

          <div className="panel-card">
            <div className="panel-head">
              <h3>采集插件</h3>
            </div>
            <p className="panel-desc">启用后才会出现在采集源下拉列表中；禁用不会删除已入库影片。</p>
            {scraperPlugins.length === 0 ? (
              <p style={{ color: "var(--muted)", fontSize: 13 }}>未发现采集插件。</p>
            ) : (
              scraperPlugins.map(renderPluginCard)
            )}
          </div>
        </>
      )}

      {section === "download" && (
        <>
          <div className="panel-card">
            <div className="panel-head">
              <h3>默认下载设置</h3>
            </div>
            <div className="form-grid">
              <div className="field">
                <label>默认下载器插件（仅显示已启用）</label>
                <select
                  value={net.defaultDownloaderId}
                  onChange={(e) => setNet({ ...net, defaultDownloaderId: e.target.value })}
                >
                  {enabledDownloaders.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.manifest.name} ({p.id})
                    </option>
                  ))}
                </select>
                {enabledDownloaders.length === 0 && (
                  <span style={{ fontSize: 11, color: "var(--muted)" }}>
                    没有已启用的下载插件，请先在下方启用一个
                  </span>
                )}
              </div>
              <div className="field">
                <label>默认保存路径（留空使用下载器默认）</label>
                <input
                  value={net.defaultSavePath}
                  onChange={(e) => setNet({ ...net, defaultSavePath: e.target.value })}
                />
              </div>
            </div>
            <button
              className="btn btn-primary"
              style={{ marginTop: 8 }}
              onClick={() => persistNetwork({}, "默认下载设置已保存")}
            >
              保存默认下载设置
            </button>
          </div>

          <div className="panel-card">
            <div className="panel-head">
              <h3>下载插件</h3>
            </div>
            <p className="panel-desc">例如迅雷 NAS 下载器；只有启用后才会用于推送磁力链接。</p>
            {downloaderPlugins.length === 0 ? (
              <p style={{ color: "var(--muted)", fontSize: 13 }}>未发现下载插件。</p>
            ) : (
              downloaderPlugins.map(renderPluginCard)
            )}
          </div>
        </>
      )}

      {section === "network" && (
        <div className="panel-card">
          <div className="panel-head">
            <h3>代理、Cloudflare 过墙与连通性测试</h3>
          </div>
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
                placeholder="custom_xxx=http://127.0.0.1:7890"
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

          <button
            className="btn btn-primary"
            style={{ marginTop: 8 }}
            onClick={() => persistNetwork({}, "网络、代理与 CF 配置已保存")}
          >
            保存网络设置
          </button>
        </div>
      )}

      {section === "account" && (
        <div className="panel-card">
          <div className="panel-head">
            <h3>账号安全与浏览器油猴脚本令牌</h3>
          </div>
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
      )}
    </div>
  );
}
