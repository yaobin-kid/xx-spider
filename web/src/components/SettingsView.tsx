import { useEffect, useRef, useState } from "react";
import {
  abandonAllScrapeFailures,
  abandonScrapeFailure,
  changePassword,
  clearTombstones,
  createCustomSource,
  clearCustomSourceMovies,
  deleteCustomSource,
  deleteSiteCookie,
  deleteTombstone,
  getNetworkSettings,
  getSavedToken,
  getScrapeProgress,
  listCustomSources,
  listCustomScrapeLogs,
  listPlugins,
  listScrapeFailures,
  listSiteCookies,
  listTombstones,
  normalizeMovieCodes,
  retryScrapeFailures,
  runScrape,
  runScrapeBatch,
  saveSiteCookie,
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
  ScrapeFailure,
  ScrapeProgress,
  SiteCookieEntry,
  Tombstone,
} from "../types";
import { CustomSourceWizard, ScraperGuide } from "./CustomSourceWizard";

interface Props {
  onToast: (msg: string) => void;
}

type Section = "scrape" | "download" | "network" | "account";

/** 墓碑列表每页条数 */
const TOMBSTONE_PAGE_SIZE = 20;

const SECTIONS: Array<{ id: Section; label: string; hint: string }> = [
  { id: "scrape", label: "采集管理", hint: "自定义采集源、定时采集、墓碑数据" },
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

/** 采集规则列表的「上次采集」时间：今天只显示「今天 HH:mm:ss」，其余显示完整日期。 */
function formatLastScrapeTime(iso: string): string {
  if (!iso) return "-";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const pad = (n: number) => String(n).padStart(2, "0");
  const time = `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
  const now = new Date();
  const sameDay =
    date.getFullYear() === now.getFullYear() &&
    date.getMonth() === now.getMonth() &&
    date.getDate() === now.getDate();
  if (sameDay) return `今天 ${time}`;
  return `${date.getFullYear()}/${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${time}`;
}

/** 采集耗时：用开始/结束时间算出来，不用额外存字段。 */
function formatLogDuration(startedAt: string, finishedAt: string): string {
  if (!startedAt || !finishedAt) return "-";
  const start = new Date(startedAt).getTime();
  const end = new Date(finishedAt).getTime();
  if (Number.isNaN(start) || Number.isNaN(end) || end < start) return "-";
  const seconds = Math.round((end - start) / 1000);
  if (seconds < 60) return `${seconds} 秒`;
  return `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
}

export function SettingsView({ onToast }: Props) {
  const [section, setSection] = useState<Section>("scrape");
  const [net, setNet] = useState<NetworkSettings | null>(null);
  const [plugins, setPlugins] = useState<PluginItem[]>([]);
  const [cookiesText, setCookiesText] = useState("");
  const [siteCookies, setSiteCookies] = useState<SiteCookieEntry[]>([]);
  const [editingCookieId, setEditingCookieId] = useState<string | null>(null);
  const [cookieDraft, setCookieDraft] = useState({ name: "", domain: "", cookie: "", enabled: true });
  const [savingCookie, setSavingCookie] = useState(false);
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
  const [clearTarget, setClearTarget] = useState<CustomSource | null>(null);
  const [clearFrom, setClearFrom] = useState("");
  const [clearTo, setClearTo] = useState("");
  const [collectResult, setCollectResult] = useState<{
    name: string;
    message: string;
    logs: string[];
  } | null>(null);
  // 采集日志：按采集源查看最近 10 次采集的统计
  const [logSource, setLogSource] = useState<CustomSource | null>(null);
  const [scrapeLogs, setScrapeLogs] = useState<CustomScrapeLog[]>([]);
  const [logsLoading, setLogsLoading] = useState(false);
  // 日志筛选：只看成功 / 只看进行中 / 只看失败
  const [logFilter, setLogFilter] = useState<"all" | "ok" | "running" | "error">("all");
  // 采集实时进度：采集接口是阻塞的，只能轮询快照
  const [progress, setProgress] = useState<ScrapeProgress | null>(null);
  // 失败条目队列：每个源的未解决失败条数
  const [failureCounts, setFailureCounts] = useState<Record<string, number>>({});
  const [failures, setFailures] = useState<ScrapeFailure[]>([]);
  const [retrying, setRetrying] = useState(false);
  // 批量采集：勾选多个采集源后按站点分组并行（同站点仍串行）
  const [selectedSourceIds, setSelectedSourceIds] = useState<string[]>([]);
  const [batchRunning, setBatchRunning] = useState(false);
  // 墓碑管理：手动删除后留下、采集时会跳过的条目
  const [tombstones, setTombstones] = useState<Tombstone[]>([]);
  const [tombstoneTotal, setTombstoneTotal] = useState(0);
  const [tombstoneKeyword, setTombstoneKeyword] = useState("");
  const [tombstonePage, setTombstonePage] = useState(1);
  const [tombstonesLoading, setTombstonesLoading] = useState(false);
  // 存量番号重写：按采集规则里的「番号归一化」批量改写已有数据
  const [normalizingCodes, setNormalizingCodes] = useState(false);
  const progressTimerRef = useRef<number | null>(null);
  const [showGuide, setShowGuide] = useState(false);
  const importInputRef = useRef<HTMLInputElement | null>(null);

  const loadFailureCounts = async (sources: CustomSource[]) => {
    const entries = await Promise.all(
      sources.map(async (source) => {
        try {
          const res = await listScrapeFailures(source.id);
          return [source.id, res.unresolvedCount] as const;
        } catch {
          return [source.id, 0] as const;
        }
      })
    );
    setFailureCounts(Object.fromEntries(entries));
  };

  const loadTombstones = async (keywordArg?: string, pageArg?: number) => {
    const kw = keywordArg ?? tombstoneKeyword;
    const targetPage = Math.max(1, pageArg ?? tombstonePage);
    setTombstonesLoading(true);
    try {
      const res = await listTombstones({
        keyword: kw.trim() || undefined,
        page: targetPage,
        size: TOMBSTONE_PAGE_SIZE,
      });
      setTombstones(res.items);
      setTombstoneTotal(res.total);
      setTombstonePage(targetPage);
    } catch (e) {
      onToast(e instanceof Error ? e.message : "加载墓碑数据失败");
    } finally {
      setTombstonesLoading(false);
    }
  };

  const handleDeleteTombstone = async (item: Tombstone) => {
    try {
      await deleteTombstone(item.sourceId, item.externalId);
      onToast("已移出墓碑，之后采集可以重新入库");
      // 删掉当前页最后一条时回退一页，避免停在空白页
      const nextPage = tombstones.length === 1 && tombstonePage > 1 ? tombstonePage - 1 : tombstonePage;
      await loadTombstones(tombstoneKeyword, nextPage);
    } catch (e) {
      onToast(e instanceof Error ? e.message : "移出墓碑失败");
    }
  };

  const handleClearTombstones = async () => {
    if (tombstoneTotal === 0) return;
    if (
      !window.confirm(
        `确定清空全部 ${tombstoneTotal} 条墓碑吗？清空后这些影片可能被重新采集入库。`
      )
    ) {
      return;
    }
    try {
      const res = await clearTombstones();
      onToast(`已清空 ${res.deleted} 条墓碑`);
      await loadTombstones(tombstoneKeyword, 1);
    } catch (e) {
      onToast(e instanceof Error ? e.message : "清空墓碑失败");
    }
  };

  const handleNormalizeCodes = async () => {
    if (normalizingCodes) return;
    setNormalizingCodes(true);
    try {
      // 先试算一遍：没有可改写的数据就不弹确认框
      const preview = await normalizeMovieCodes({ dryRun: true });
      if (preview.updated === 0) {
        onToast(preview.message);
        return;
      }
      const samples = preview.samples
        .slice(0, 3)
        .map((item) => `${item.from} → ${item.to}`)
        .join("，");
      if (
        !window.confirm(
          `${preview.message}（例如：${samples}${preview.updated > 3 ? " 等" : ""}）。\n` +
            "将改写影片、墓碑和失败队列里的番号，是否继续？"
        )
      ) {
        return;
      }
      const res = await normalizeMovieCodes({});
      onToast(res.message);
      await loadTombstones(tombstoneKeyword, tombstonePage);
    } catch (e) {
      onToast(e instanceof Error ? e.message : "番号重写失败");
    } finally {
      setNormalizingCodes(false);
    }
  };

  const loadAll = async () => {
    const [n, p, cs, cookieResp] = await Promise.all([
      getNetworkSettings(),
      listPlugins(),
      listCustomSources(),
      listSiteCookies(),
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
    setSiteCookies(cookieResp.items);
    void loadFailureCounts(cs.items);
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
    void loadTombstones("");
  }, []);

  const resetCookieDraft = () => {
    setEditingCookieId(null);
    setCookieDraft({ name: "", domain: "", cookie: "", enabled: true });
  };

  const handleSaveCookie = async () => {
    if (!cookieDraft.domain.trim() || !cookieDraft.cookie.trim()) {
      onToast("请填写站点域名和 Cookie");
      return;
    }
    setSavingCookie(true);
    try {
      const saved = await saveSiteCookie(cookieDraft, editingCookieId || undefined);
      setSiteCookies((items) => {
        const rest = items.filter((item) => item.id !== saved.id);
        return [...rest, saved].sort((a, b) => a.domain.localeCompare(b.domain));
      });
      resetCookieDraft();
      onToast("站点 Cookie 已保存，采集时会按域名自动使用");
    } catch (e) {
      onToast(e instanceof Error ? e.message : "保存 Cookie 失败");
    } finally {
      setSavingCookie(false);
    }
  };

  const handleDeleteCookie = async (item: SiteCookieEntry) => {
    if (!window.confirm(`删除 ${item.domain} 的 Cookie？之后采集该站点将不再自动携带。`)) return;
    try {
      await deleteSiteCookie(item.id);
      setSiteCookies((items) => items.filter((entry) => entry.id !== item.id));
      if (editingCookieId === item.id) resetCookieDraft();
      onToast("站点 Cookie 已删除");
    } catch (e) {
      onToast(e instanceof Error ? e.message : "删除 Cookie 失败");
    }
  };

  const handleToggleCookie = async (item: SiteCookieEntry) => {
    try {
      const saved = await saveSiteCookie(
        { name: item.name, domain: item.domain, cookie: item.cookie, enabled: !item.enabled },
        item.id
      );
      setSiteCookies((items) => items.map((entry) => (entry.id === item.id ? saved : entry)));
    } catch (e) {
      onToast(e instanceof Error ? e.message : "更新 Cookie 状态失败");
    }
  };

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

  /** 重新拉采集源列表：刷新每条规则上的「上次采集」统计。 */
  const refreshCustomSources = async () => {
    try {
      const res = await listCustomSources();
      setCustomSources(res.items);
    } catch {
      // 统计刷新失败不影响正在进行的操作
    }
  };

  const handleToggleCustom = async (source: CustomSource) => {
    try {
      const updated = await updateCustomSource(source.id, { enabled: !source.enabled });
      // 保留列表上的最近采集统计（更新接口不返回 lastScrape）
      setCustomSources((prev) =>
        prev.map((it) => (it.id === source.id ? { ...it, ...updated } : it))
      );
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

  const openClearDialog = (source: CustomSource) => {
    setClearTarget(source);
    setClearFrom("");
    setClearTo("");
  };

  const handleClearCustomMovies = async () => {
    const source = clearTarget;
    if (!source) return;
    if (clearFrom && clearTo && clearFrom > clearTo) {
      onToast("开始日期不能晚于结束日期");
      return;
    }
    // 浏览器本地日期转成 UTC 边界；结束日期用次日 0 点，保证整天都包含。
    const createdFrom = clearFrom
      ? new Date(`${clearFrom}T00:00:00`).toISOString()
      : undefined;
    let createdTo: string | undefined;
    if (clearTo) {
      const end = new Date(`${clearTo}T00:00:00`);
      end.setDate(end.getDate() + 1);
      createdTo = end.toISOString();
    }
    setClearingId(source.id);
    try {
      const res = await clearCustomSourceMovies(source.id, { createdFrom, createdTo });
      const rangeText = clearFrom || clearTo
        ? `（${clearFrom || "最早"} 至 ${clearTo || "现在"}）`
        : "";
      onToast(
        res.deleted > 0
          ? `已清空 ${res.deleted} 部影片${rangeText}，可重新采集`
          : "该时间范围内没有已入库影片",
      );
      setClearTarget(null);
    } catch (e) {
      onToast(e instanceof Error ? e.message : "清空失败");
    } finally {
      setClearingId(null);
    }
  };

  const loadScrapeLogs = async (source: CustomSource) => {
    setLogsLoading(true);
    try {
      const res = await listCustomScrapeLogs(source.id, 50);
      setScrapeLogs(res.items);
      const fails = await listScrapeFailures(source.id);
      setFailures(fails.items);
      setFailureCounts((prev) => ({ ...prev, [source.id]: fails.unresolvedCount }));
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
    setFailures([]);
    await loadScrapeLogs(source);
  };

  /** 把日志拼成纯文本，供一键复制 / 导出。 */
  const buildLogsText = (logs: CustomScrapeLog[]) =>
    logs
      .map((log) => {
        const statusText =
          log.status === "ok" ? "成功" : log.status === "running" ? "采集中" : "失败";
        const durationText =
          log.status === "running"
            ? "进行中"
            : `耗时 ${formatLogDuration(log.startedAt, log.finishedAt)}`;
        const head =
          `[${formatLogTime(log.startedAt)}] ${statusText}` +
          ` ${durationText}` +
          ` 解析 ${log.listItemCount} 入库 ${log.savedCount} 跳过 ${log.skippedCount}`;
        return [head, log.message, ...log.logs].filter(Boolean).join("\n");
      })
      .join("\n\n----------------\n\n");

  /** 当前筛选条件下的日志（全部 / 只看成功 / 只看失败）。 */
  const pickLogs = () =>
    logFilter === "all" ? scrapeLogs : scrapeLogs.filter((log) => log.status === logFilter);

  const handleCopyLogs = async () => {
    const text = buildLogsText(pickLogs());
    if (!text) {
      onToast("当前没有可复制的日志");
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      onToast("日志已复制到剪贴板");
    } catch {
      onToast("复制失败，请检查浏览器剪贴板权限");
    }
  };

  const handleExportLogs = () => {
    const logs = pickLogs();
    if (logs.length === 0) {
      onToast("当前没有可导出的日志");
      return;
    }
    const blob = new Blob([buildLogsText(logs)], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${logSource?.name || "scrape"}-logs.txt`;
    a.click();
    URL.revokeObjectURL(url);
  };

  /** 停止进度轮询（采集结束、组件卸载都要清掉定时器）。 */
  const stopProgressPolling = () => {
    if (progressTimerRef.current !== null) {
      window.clearInterval(progressTimerRef.current);
      progressTimerRef.current = null;
    }
  };

  /** 采集是阻塞调用，只能轮询进度快照来展示“跑到第几页、第几条”。 */
  const sawRunningRef = useRef(false);
  const startProgressPolling = () => {
    stopProgressPolling();
    sawRunningRef.current = false;
    const tick = async () => {
      try {
        const snapshot = await getScrapeProgress();
        setProgress(snapshot);
        if (snapshot.running) {
          sawRunningRef.current = true;
        } else if (sawRunningRef.current) {
          // 后端任务已结束：停止轮询并清掉“正在采集”的界面状态
          stopProgressPolling();
          setCollectingId(null);
          setBatchRunning(false);
        }
      } catch {
        // 轮询失败不影响采集本身，下一次继续
      }
    };
    void tick();
    progressTimerRef.current = window.setInterval(tick, 900);
  };

  // 刷新页面后恢复进行中的采集（单源或批量），后端任务仍在跑，进度不应丢
  useEffect(() => {
    let cancelled = false;
    getScrapeProgress()
      .then((snapshot) => {
        if (cancelled || !snapshot.running) return;
        setProgress(snapshot);
        if (snapshot.sourceId) {
          setCollectingId(snapshot.sourceId);
        } else {
          setBatchRunning(true);
        }
        startProgressPolling();
      })
      .catch(() => {
        // 没有正在进行的采集时不用展示任何东西
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => stopProgressPolling, []);

  // 有 running 日志时自动轮询刷新，采集过程中也能看到日志实时变化
  const hasRunningLog = scrapeLogs.some((log) => log.status === "running");
  useEffect(() => {
    if (!logSource || !hasRunningLog) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      listCustomScrapeLogs(logSource.id, 50)
        .then((res) => {
          if (!cancelled) setScrapeLogs(res.items);
        })
        .catch(() => {
          /* 轮询失败静默重试，不影响正在看的日志 */
        });
    }, 2000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [logSource, hasRunningLog]);

  /** 放弃单条失败条目：入墓碑后采集与重试都不再处理，可在墓碑管理里恢复。 */
  const handleAbandonFailure = async (item: ScrapeFailure) => {
    if (!logSource) return;
    if (
      !window.confirm(
        `放弃「${item.title || item.externalId}」？放弃后该条目会加入墓碑，采集和重试都不再处理（可在墓碑管理中恢复）。`
      )
    ) {
      return;
    }
    try {
      await abandonScrapeFailure(logSource.id, item.externalId);
      onToast("已放弃该失败条目，并加入墓碑");
      await loadScrapeLogs(logSource);
      await loadTombstones();
    } catch (e) {
      onToast(e instanceof Error ? e.message : "放弃失败条目失败");
    }
  };

  /** 一次性放弃该源的全部失败条目，不再反复重试。 */
  const handleAbandonAllFailures = async () => {
    if (!logSource || failures.length === 0) return;
    if (
      !window.confirm(
        `放弃全部 ${failures.length} 条失败条目？它们会加入墓碑，之后采集和重试都不再处理（可在墓碑管理中恢复）。`
      )
    ) {
      return;
    }
    try {
      const res = await abandonAllScrapeFailures(logSource.id);
      onToast(`已放弃 ${res.abandoned} 条失败条目，并加入墓碑`);
      await loadScrapeLogs(logSource);
      await loadTombstones();
    } catch (e) {
      onToast(e instanceof Error ? e.message : "全部放弃失败");
    }
  };

  const handleRetryFailures = async (source: CustomSource) => {    setRetrying(true);
    startProgressPolling();
    try {
      const res = await retryScrapeFailures(source.id);
      onToast(
        res.attempted === 0
          ? "失败队列为空，无需重试"
          : `失败重试：成功 ${res.savedCount} 条` +
              (res.failedCount > 0 ? `，仍失败 ${res.failedCount} 条` : "")
      );
      await loadScrapeLogs(source);
      await refreshCustomSources();
    } catch (e) {
      onToast(e instanceof Error ? e.message : "重试失败");
    } finally {
      stopProgressPolling();
      setProgress(null);
      setRetrying(false);
    }
  };

  const handleCollectCustom = async (source: CustomSource) => {
    setCollectingId(source.id);
    setCollectResult(null);
    setProgress(null);
    startProgressPolling();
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
          (failed > 0 ? `，${failed} 部详情抓取失败（可在日志里只重试失败条目）` : "")
      );
      setCollectResult({
        name: source.name,
        message: res.message || "",
        logs: (res.logs || []).concat(res.errors?.length ? [`异常：${res.errors.join(" | ")}`] : []),
      });
      if (logSource?.id === source.id) {
        await loadScrapeLogs(source);
      } else {
        await loadFailureCounts(customSources);
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : "采集失败";
      onToast(msg);
      setCollectResult({ name: source.name, message: msg, logs: [] });
    } finally {
      stopProgressPolling();
      setProgress(null);
      setCollectingId(null);
      await refreshCustomSources();
    }
  };

  const toggleSourceSelected = (sourceId: string) => {
    setSelectedSourceIds((ids) =>
      ids.includes(sourceId) ? ids.filter((id) => id !== sourceId) : [...ids, sourceId]
    );
  };

  /** 批量采集：同站点分组串行、不同站点并行，并发组数由后端设置控制。 */
  const handleCollectSelected = async () => {
    const targets = customSources.filter((s) => selectedSourceIds.includes(s.id));
    if (targets.length === 0) {
      onToast("请先勾选要采集的采集源");
      return;
    }
    setBatchRunning(true);
    setCollectResult(null);
    setProgress(null);
    startProgressPolling();
    try {
      // 不传 pages：让每个源按自己配置的「单次最多页数」执行
      const res = await runScrapeBatch({
        sourceIds: targets.map((s) => s.id),
        skipExisting: true,
      });
      onToast(res.message);
      setCollectResult({
        name: `${targets.length} 个采集源（${res.groupCount} 个站点分组）`,
        message: res.message,
        logs: res.items.map(
          (item) =>
            `${item.sourceName || item.sourceId} [${item.group}]：` +
            (item.ok
              ? `入库 ${item.savedCount} 条，跳过 ${item.skippedCount} 条`
              : item.error || "采集失败")
        ),
      });
      await loadFailureCounts(customSources);
    } catch (e) {
      const msg = e instanceof Error ? e.message : "批量采集失败";
      onToast(msg);
      setCollectResult({ name: "批量采集", message: msg, logs: [] });
    } finally {
      stopProgressPolling();
      setProgress(null);
      setBatchRunning(false);
      await refreshCustomSources();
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

  const downloaderPlugins = plugins.filter((p) => p.kind === "downloader");
  const enabledDownloaders = downloaderPlugins.filter((p) => p.enabled);
  const collectBusy = Boolean(collectingId) || retrying || batchRunning;
  const progressPercent =
    progress && progress.totalItems > 0
      ? Math.min(100, Math.round((progress.processed / progress.totalItems) * 100))
      : 0;
  const visibleLogs =
    logFilter === "all" ? scrapeLogs : scrapeLogs.filter((log) => log.status === logFilter);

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
              <button
                className="btn btn-secondary btn-sm"
                disabled={normalizingCodes || customSources.length === 0}
                onClick={handleNormalizeCodes}
                title="按各采集源里配置的「番号归一化」规则，批量改写已入库影片、墓碑和失败队列的番号"
              >
                {normalizingCodes ? "重写中..." : "按规则重写存量番号"}
              </button>
              <button
                className="btn btn-secondary btn-sm"
                disabled={customSources.length === 0 || batchRunning}
                onClick={() =>
                  setSelectedSourceIds(
                    selectedSourceIds.length === customSources.length
                      ? []
                      : customSources.map((s) => s.id)
                  )
                }
              >
                {customSources.length > 0 && selectedSourceIds.length === customSources.length
                  ? "取消全选"
                  : "全选"}
              </button>
              <button
                className="btn btn-primary btn-sm"
                disabled={selectedSourceIds.length === 0 || batchRunning}
                onClick={handleCollectSelected}
              >
                {batchRunning
                  ? "并行采集中..."
                  : `并行采集选中（${selectedSourceIds.length}）`}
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

            {collectBusy && (
              <div className="scrape-progress">
                <div className="scrape-progress-head">
                  <strong>{progress?.message || "正在启动采集…"}</strong>
                  <span>
                    {progress && progress.totalPages > 0
                      ? `第 ${Math.max(1, progress.page)}/${progress.totalPages} 页 · 已处理 ${progress.processed}/${progress.totalItems || 0} 条`
                      : ""}
                  </span>
                </div>
                <div className="scrape-progress-bar">
                  <span style={{ width: `${progressPercent}%` }} />
                </div>
                <p className="scrape-progress-foot">
                  {progress?.currentTitle ? `当前：${progress.currentTitle} · ` : ""}
                  入库 {progress?.savedCount ?? 0} 条 · 失败 {progress?.failedCount ?? 0} 条
                </p>
                {progress?.sources && progress.sources.length > 1 && (
                  <div style={{ marginTop: 10, display: "grid", gap: 6 }}>
                    {progress.sources.map((item) => (
                      <div
                        key={item.sourceId}
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          gap: 10,
                          fontSize: 12,
                        }}
                      >
                        <span
                          style={{
                            overflow: "hidden",
                            textOverflow: "ellipsis",
                            whiteSpace: "nowrap",
                          }}
                        >
                          [{item.running ? "进行中" : item.status === "ok" ? "完成" : "失败"}]{" "}
                          {item.sourceName || item.sourceId}
                        </span>
                        <span style={{ color: "var(--muted)", whiteSpace: "nowrap" }}>
                          {item.totalPages > 0
                            ? `${Math.max(1, item.page)}/${item.totalPages} 页 · `
                            : ""}
                          入库 {item.savedCount} · 失败 {item.failedCount}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {customSources.length === 0 ? (
              <p style={{ color: "var(--muted)", fontSize: 13 }}>
                暂无自定义采集源。点击“新建采集源”，按 4 个步骤依次填写即可。
              </p>
            ) : (
              customSources.map((source) => (
                <div key={source.id} className="source-row">
                  <div>
                    <input
                      type="checkbox"
                      style={{ width: "auto", marginRight: 8 }}
                      checked={selectedSourceIds.includes(source.id)}
                      disabled={batchRunning}
                      onChange={() => toggleSourceSelected(source.id)}
                      aria-label={`选择采集源 ${source.name}`}
                    />
                    <strong>{source.name}</strong>
                    <span className="tag-chip" style={{ marginLeft: 8 }}>
                      {source.enabled ? "已启用" : "已禁用"}
                    </span>
                    {(failureCounts[source.id] ?? 0) > 0 && (
                      <span className="tag-chip tag-chip-warn" style={{ marginLeft: 6 }}>
                        失败 {failureCounts[source.id]} 条待重试
                      </span>
                    )}
                    <div style={{ fontSize: 11, color: "var(--muted)", marginTop: 3 }}>
                      {source.id} · 列表规则 {Object.keys(source.definition?.list?.fields || {}).length} 项 ·
                      磁力方式 {source.definition?.detail?.magnets?.mode || "html"}
                    </div>
                    {/* 上次采集统计：不用点开日志也能看到结果；状态颜色区分异常 */}
                    <div
                      className={`source-last-scrape ${
                        !source.lastScrape
                          ? ""
                          : source.lastScrape.status === "ok"
                            ? "is-ok"
                            : source.lastScrape.status === "running"
                              ? "is-running"
                              : "is-error"
                      }`}
                    >
                      {source.lastScrape ? (
                        <>
                          <span className="source-last-scrape-time">
                            上次采集 {formatLastScrapeTime(source.lastScrape.startedAt)}
                          </span>
                          <span
                            className={`scrape-log-status ${
                              source.lastScrape.status === "ok"
                                ? "ok"
                                : source.lastScrape.status === "running"
                                  ? "running"
                                  : "error"
                            }`}
                          >
                            {source.lastScrape.status === "ok"
                              ? "成功"
                              : source.lastScrape.status === "running"
                                ? "采集中"
                                : "失败"}
                          </span>
                          <span>解析 {source.lastScrape.listItemCount}</span>
                          <span>入库 {source.lastScrape.savedCount}</span>
                          <span>跳过 {source.lastScrape.skippedCount}</span>
                          {source.lastScrape.tombstoneSkipped > 0 && (
                            <span>墓碑跳过 {source.lastScrape.tombstoneSkipped}</span>
                          )}
                          {source.lastScrape.noMagnetSkipped > 0 && (
                            <span>无磁力 {source.lastScrape.noMagnetSkipped}</span>
                          )}
                          {source.lastScrape.detailFailedCount > 0 && (
                            <span className="source-last-scrape-warn">
                              详情失败 {source.lastScrape.detailFailedCount}
                            </span>
                          )}
                          {source.lastScrape.message && (
                            <span
                              className="source-last-scrape-message"
                              title={source.lastScrape.message}
                            >
                              {source.lastScrape.message}
                            </span>
                          )}
                        </>
                      ) : (
                        <span className="source-last-scrape-empty">还没有采集记录</span>
                      )}
                    </div>
                  </div>
                  <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                    <button
                      className="btn btn-secondary btn-sm"
                      disabled={collectingId !== null || retrying || batchRunning}
                      onClick={() => handleCollectCustom(source)}
                    >
                      {collectingId === source.id ? "采集中..." : "采集此源"}
                    </button>
                    {(failureCounts[source.id] ?? 0) > 0 && (
                      <button
                        className="btn btn-primary btn-sm"
                        disabled={retrying || collectingId !== null || batchRunning}
                        onClick={() => handleRetryFailures(source)}
                      >
                        {retrying ? "重试中..." : `重试失败 ${failureCounts[source.id]} 条`}
                      </button>
                    )}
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
                      onClick={() => openClearDialog(source)}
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
              <h3>墓碑数据（{tombstoneTotal} 条）</h3>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                <button
                  className="btn btn-secondary btn-sm"
                  disabled={tombstonesLoading}
                  onClick={() => loadTombstones()}
                >
                  {tombstonesLoading ? "刷新中..." : "刷新"}
                </button>
                <button
                  className="btn btn-danger btn-sm"
                  disabled={tombstoneTotal === 0}
                  onClick={handleClearTombstones}
                >
                  清空全部墓碑
                </button>
              </div>
            </div>
            <p className="panel-desc">
              手动删除的影片会留下墓碑，采集时自动跳过。移出墓碑后该条目可以重新入库。
            </p>
            <div style={{ display: "flex", gap: 8, marginBottom: 10, flexWrap: "wrap" }}>
              <input
                className="search-input"
                value={tombstoneKeyword}
                placeholder="搜索墓碑番号 / 标题 / 外部 ID"
                onChange={(e) => setTombstoneKeyword(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && loadTombstones(tombstoneKeyword, 1)}
              />
              <button className="btn btn-secondary btn-sm" onClick={() => loadTombstones(tombstoneKeyword, 1)}>
                搜索
              </button>
            </div>
            {tombstonesLoading ? (
              <p style={{ color: "var(--muted)", fontSize: 13 }}>加载墓碑数据...</p>
            ) : tombstones.length === 0 ? (
              <p style={{ color: "var(--muted)", fontSize: 13 }}>暂无墓碑数据</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>番号</th>
                      <th>影片</th>
                      <th>来源</th>
                      <th>外部 ID</th>
                      <th>删除时间</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {tombstones.map((item) => (
                      <tr key={`${item.sourceId}:${item.externalId}`}>
                        <td>
                          {item.code ? <span className="code-pill">{item.code}</span> : "-"}
                        </td>
                        <td>{item.title || "-"}</td>
                        <td>{item.sourceName || item.sourceId}</td>
                        <td>
                          <code>{item.externalId}</code>
                        </td>
                        <td>
                          {item.deletedAt ? new Date(item.deletedAt).toLocaleString() : "-"}
                        </td>
                        <td>
                          <button
                            className="btn btn-secondary btn-sm"
                            onClick={() => handleDeleteTombstone(item)}
                          >
                            移出墓碑
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {tombstoneTotal > 0 && (
              <div className="tombstone-pager">
                <button
                  className="btn btn-secondary btn-sm"
                  disabled={tombstonesLoading || tombstonePage <= 1}
                  onClick={() => loadTombstones(tombstoneKeyword, tombstonePage - 1)}
                >
                  上一页
                </button>
                <span>
                  第 {tombstonePage} / {Math.max(1, Math.ceil(tombstoneTotal / TOMBSTONE_PAGE_SIZE))} 页
                  · 共 {tombstoneTotal} 条
                </span>
                <button
                  className="btn btn-secondary btn-sm"
                  disabled={
                    tombstonesLoading ||
                    tombstonePage >= Math.max(1, Math.ceil(tombstoneTotal / TOMBSTONE_PAGE_SIZE))
                  }
                  onClick={() => loadTombstones(tombstoneKeyword, tombstonePage + 1)}
                >
                  下一页
                </button>
              </div>
            )}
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
                <label>每日触发时间（服务器本地时间，24 小时制）</label>
                <input
                  type="time"
                  value={net.autoScrapeTime}
                  onChange={(e) => setNet({ ...net, autoScrapeTime: e.target.value })}
                />
                <span style={{ fontSize: 11, color: "var(--muted)" }}>
                  到点自动采集全部已启用规则，同站点串行、不同站点并行；每页数量按各规则自己的「单次最多页数」执行。
                </span>
              </div>
              <div className="field">
                <label>并行采集并发数（站点分组同时执行上限）</label>
                <input
                  type="number"
                  min={1}
                  max={10}
                  value={net.scrapeConcurrency}
                  onChange={(e) =>
                    setNet({ ...net, scrapeConcurrency: Number(e.target.value) || 3 })
                  }
                />
                <span style={{ fontSize: 11, color: "var(--muted)" }}>
                  同域名下的多个源始终串行，不同域名才并行
                </span>
              </div>
            </div>
            <div className={`auto-scrape-last ${net.lastAutoScrapeMessage.includes("失败") ? "is-error" : ""}`}>
              <span>
                最近一次自动采集：
                {net.lastAutoScrapeAt ? formatLastScrapeTime(net.lastAutoScrapeAt) : "还没有执行记录"}
              </span>
              {net.lastAutoScrapeMessage && <span>{net.lastAutoScrapeMessage}</span>}
            </div>
            <button
              className="btn btn-primary"
              style={{ marginTop: 8 }}
              onClick={() => persistNetwork({}, "定时采集配置已保存")}
            >
              保存定时采集配置
            </button>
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

          <div className="cookie-manager">
            <div className="cookie-manager-head">
              <div>
                <strong>站点 Cookie 管理器</strong>
                <p>
                  按请求域名自动匹配，采集规则无需再填写。填根域名即可覆盖子域；规则内手填 Cookie 仍优先。
                </p>
              </div>
              <span>{siteCookies.filter((item) => item.enabled).length} 个站点启用</span>
            </div>

            {siteCookies.length > 0 && (
              <div className="cookie-list">
                {siteCookies.map((item) => (
                  <div className={`cookie-row ${item.enabled ? "" : "is-disabled"}`} key={item.id}>
                    <label className="cookie-toggle" title={item.enabled ? "停用" : "启用"}>
                      <input
                        type="checkbox"
                        checked={item.enabled}
                        onChange={() => handleToggleCookie(item)}
                      />
                    </label>
                    <div className="cookie-site">
                      <strong>{item.domain}</strong>
                      <span>{item.name || "未命名站点"}</span>
                    </div>
                    <span className={`cookie-state ${item.enabled ? "is-on" : ""}`}>
                      {item.enabled ? "自动使用" : "已停用"}
                    </span>
                    <div className="cookie-actions">
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => {
                          setEditingCookieId(item.id);
                          setCookieDraft({
                            name: item.name,
                            domain: item.domain,
                            cookie: item.cookie,
                            enabled: item.enabled,
                          });
                        }}
                      >
                        编辑
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => handleDeleteCookie(item)}
                      >
                        删除
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}

            <div className="cookie-editor">
              <div className="form-grid">
                <div className="field">
                  <label>站点名称（可选）</label>
                  <input
                    placeholder="例如：某采集站"
                    value={cookieDraft.name}
                    onChange={(e) => setCookieDraft({ ...cookieDraft, name: e.target.value })}
                  />
                </div>
                <div className="field">
                  <label>站点域名或完整网址</label>
                  <input
                    placeholder="example.com 或 https://www.example.com/"
                    value={cookieDraft.domain}
                    onChange={(e) => setCookieDraft({ ...cookieDraft, domain: e.target.value })}
                  />
                </div>
              </div>
              <div className="field">
                <label>Cookie（从浏览器请求头复制，分号分隔）</label>
                <textarea
                  rows={3}
                  placeholder="sessionid=...; cf_clearance=..."
                  value={cookieDraft.cookie}
                  onChange={(e) => setCookieDraft({ ...cookieDraft, cookie: e.target.value })}
                />
              </div>
              <div className="cookie-editor-actions">
                <label>
                  <input
                    type="checkbox"
                    checked={cookieDraft.enabled}
                    onChange={(e) => setCookieDraft({ ...cookieDraft, enabled: e.target.checked })}
                  />
                  启用并自动用于匹配站点
                </label>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  disabled={savingCookie}
                  onClick={handleSaveCookie}
                >
                  {savingCookie ? "保存中..." : editingCookieId ? "保存修改" : "添加站点 Cookie"}
                </button>
                {editingCookieId && (
                  <button type="button" className="btn btn-secondary btn-sm" onClick={resetCookieDraft}>
                    取消编辑
                  </button>
                )}
              </div>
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
      {clearTarget && (
        <div className="modal-backdrop" onClick={() => !clearingId && setClearTarget(null)}>
          <div
            className="modal-panel clear-range-dialog"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="modal-header">
              <div>
                <h2>清空「{clearTarget.name}」的数据</h2>
                <p>按影片入库时间筛选；留空表示不限制该端。</p>
              </div>
              <button
                className="btn btn-secondary btn-sm"
                disabled={Boolean(clearingId)}
                onClick={() => setClearTarget(null)}
              >
                关闭
              </button>
            </div>
            <div className="form-grid">
              <div className="field">
                <label>入库开始日期（含）</label>
                <input
                  type="date"
                  value={clearFrom}
                  max={clearTo || undefined}
                  onChange={(e) => setClearFrom(e.target.value)}
                />
              </div>
              <div className="field">
                <label>入库结束日期（含）</label>
                <input
                  type="date"
                  value={clearTo}
                  min={clearFrom || undefined}
                  onChange={(e) => setClearTo(e.target.value)}
                />
              </div>
            </div>
            <div className="clear-range-warning">
              {clearFrom || clearTo
                ? `将删除 ${clearFrom || "最早时间"} 至 ${clearTo || "现在"} 入库的影片。`
                : "未选择日期，将清空该采集源的全部影片。"}
              封面、详情和剧照文件会一起删除，操作不可恢复；删除后可重新采集。
            </div>
            <div className="clear-range-actions">
              <button
                className="btn btn-secondary"
                disabled={Boolean(clearingId)}
                onClick={() => {
                  setClearFrom("");
                  setClearTo("");
                }}
              >
                清除日期
              </button>
              <button
                className="btn btn-danger"
                disabled={Boolean(clearingId)}
                onClick={handleClearCustomMovies}
              >
                {clearingId ? "清理中..." : clearFrom || clearTo ? "删除该时间段" : "确认清空全部"}
              </button>
            </div>
          </div>
        </div>
      )}
      {logSource && (
        <div className="scrape-drawer-layer">
          <div className="scrape-drawer-mask" onClick={() => setLogSource(null)} />
          <aside className="scrape-drawer">
            <div className="scrape-drawer-head">
              <div>
                <strong>采集日志</strong>
                <span className="scrape-drawer-sub">
                  {logSource.name} · 最近 50 次
                </span>
              </div>
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                <button
                  className="btn btn-secondary btn-sm"
                  disabled={logsLoading || retrying}
                  onClick={() => handleRetryFailures(logSource)}
                >
                  {retrying ? "重试中..." : `重试失败条目 (${failures.length})`}
                </button>
                <button className="btn btn-secondary btn-sm" onClick={handleCopyLogs}>
                  复制日志
                </button>
                <button className="btn btn-secondary btn-sm" onClick={handleExportLogs}>
                  导出日志
                </button>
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

            <div className="scrape-drawer-body">
              <div className="scrape-log-filter">
                {([
                  ["all", `全部 ${scrapeLogs.length}`],
                  ["ok", `成功 ${scrapeLogs.filter((l) => l.status === "ok").length}`],
                  ["running", `采集中 ${scrapeLogs.filter((l) => l.status === "running").length}`],
                  [
                    "error",
                    `失败 ${scrapeLogs.filter((l) => l.status !== "ok" && l.status !== "running").length}`,
                  ],
                ] as const).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    className={`scrape-log-filter-btn ${logFilter === key ? "active" : ""}`}
                    onClick={() => setLogFilter(key)}
                  >
                    {label}
                  </button>
                ))}
              </div>

              {failures.length > 0 && (
                <div className="scrape-failure-box">
                  <div className="scrape-failure-head">
                    <div>
                      <strong>失败条目 {failures.length} 条</strong>
                      <span>
                        可只重试失败条目；一直失败就点「放弃」，放弃后加入墓碑、不再采集与重试
                      </span>
                    </div>
                    <button
                      className="btn btn-secondary btn-sm"
                      onClick={handleAbandonAllFailures}
                    >
                      全部放弃
                    </button>
                  </div>
                  <div className="scrape-failure-list">
                    {failures.slice(0, 20).map((item) => (
                      <div key={item.externalId} className="scrape-failure-row">
                        <span className="scrape-failure-title">{item.title || item.externalId}</span>
                        <span className="scrape-failure-error">
                          {item.error} · 已尝试 {item.attempts} 次
                        </span>
                        <button
                          className="btn btn-secondary btn-sm"
                          style={{ flexShrink: 0 }}
                          onClick={() => handleAbandonFailure(item)}
                        >
                          放弃
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {logsLoading && scrapeLogs.length === 0 ? (
                <p style={{ color: "var(--muted)", fontSize: 13 }}>加载中...</p>
              ) : visibleLogs.length === 0 ? (
                <p style={{ color: "var(--muted)", fontSize: 13 }}>
                  {scrapeLogs.length === 0
                    ? "还没有采集记录，点“采集此源”后每次执行都会在这里留痕。"
                    : "当前筛选条件下没有日志。"}
                </p>
              ) : (
                visibleLogs.map((log) => (
                  <details key={log.id} className="scrape-log-card" open={log === visibleLogs[0]}>
                    <summary>
                      <span
                        className={`scrape-log-status ${
                          log.status === "ok"
                            ? "ok"
                            : log.status === "running"
                              ? "running"
                              : "error"
                        }`}
                      >
                        {log.status === "ok" ? "成功" : log.status === "running" ? "采集中" : "失败"}
                      </span>
                      <span className="scrape-log-time">{formatLogTime(log.startedAt)}</span>
                      <span className="scrape-log-duration">
                        {log.status === "running"
                          ? "进行中"
                          : `耗时 ${formatLogDuration(log.startedAt, log.finishedAt)}`}
                      </span>
                    </summary>
                    <div className="scrape-log-stats">
                      <span>解析 {log.listItemCount}</span>
                      <span>入库 {log.savedCount}</span>
                      <span>已存在 {log.skippedCount}</span>
                      <span>墓碑跳过 {log.tombstoneSkipped}</span>
                      {log.noMagnetSkipped > 0 && <span>无磁力 {log.noMagnetSkipped}</span>}
                      {log.detailFailedCount > 0 && <span>详情失败 {log.detailFailedCount}</span>}
                    </div>
                    {log.message && <p className="collect-summary">{log.message}</p>}
                    {log.logs.length > 0 && <pre className="collect-log">{log.logs.join("\n")}</pre>}
                  </details>
                ))
              )}
            </div>
          </aside>
        </div>
      )}
    </div>
  );
}
