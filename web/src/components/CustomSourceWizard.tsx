import { useState } from "react";
import {
  createCustomSource,
  fetchCustomHtml,
  testCustomDetail,
  testCustomList,
  updateCustomSource,
} from "../api";
import type { CustomDefinition, CustomSource, CustomTestResult, FieldRule } from "../types";

interface Props {
  onToast: (msg: string) => void;
  onSaved: () => void;
  editing?: CustomSource | null;
}

const LIST_FIELD_LABELS: Array<{ key: string; label: string; required?: boolean }> = [
  { key: "detailUrl", label: "详情链接", required: true },
  { key: "title", label: "标题", required: true },
  { key: "code", label: "番号" },
  { key: "releaseDate", label: "发行日期" },
  { key: "coverUrl", label: "封面图" },
];

const DETAIL_FIELD_LABELS: Array<{ key: string; label: string; multiple?: boolean }> = [
  { key: "code", label: "番号" },
  { key: "title", label: "标题" },
  { key: "releaseDate", label: "发行日期" },
  { key: "duration", label: "时长" },
  { key: "studio", label: "片商" },
  { key: "actors", label: "演员", multiple: true },
  { key: "tags", label: "标签", multiple: true },
  { key: "coverUrl", label: "封面图" },
];

const EMPTY_RULE: FieldRule = { selector: "", attr: "text", multiple: false, regex: "", group: 1 };

function defaultDefinition(): CustomDefinition {
  return {
    baseUrl: "",
    list: {
      urlTemplate: "",
      firstPageUrl: "",
      searchUrlTemplate: "",
      itemSelector: "",
      fields: {},
      hasMoreSelector: "",
      nextUrlSelector: "",
      maxPages: 5,
    },
    detail: {
      enabled: true,
      urlTemplate: "",
      fields: {},
      magnets: {
        mode: "html",
        request: { urlTemplate: "", method: "GET", headers: {}, body: {} },
        vars: [],
        itemSelector: "",
        magnetSelector: "a[href^='magnet:']",
        nameSelector: "",
        sizeSelector: "",
        dateSelector: "",
        itemsPath: "",
        magnetPath: "magnet",
        namePath: "name",
        sizePath: "size",
        sizeBytesPath: "sizeBytes",
      },
    },
    network: {
      useProxy: true,
      useFlareSolverr: true,
      cookie: "",
      userAgent: "",
      headers: {},
      retries: 2,
      timeoutSec: 25,
    },
    behavior: {
      minDelayMs: 800,
      maxDelayMs: 2200,
      pageDelayMs: 2500,
      requestsPerMinute: 20,
      maxPagesPerRun: 5,
    },
  };
}

export function CustomSourceWizard({ onToast, onSaved, editing }: Props) {
  const [name, setName] = useState(editing?.name || "");
  const [definition, setDefinition] = useState<CustomDefinition>(
    editing ? JSON.parse(JSON.stringify(editing.definition)) : defaultDefinition()
  );
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const [listResult, setListResult] = useState<CustomTestResult | null>(null);
  const [detailResult, setDetailResult] = useState<CustomTestResult | null>(null);
  const [htmlPreview, setHtmlPreview] = useState("");
  const [detailUrl, setDetailUrl] = useState("");
  const [varsText, setVarsText] = useState(
    JSON.stringify(
      (editing?.definition.detail.magnets.vars || []).length > 0
        ? editing?.definition.detail.magnets.vars
        : definition.detail.magnets.vars,
      null,
      2
    )
  );

  const patch = (updater: (draft: CustomDefinition) => void) => {
    setDefinition((prev) => {
      const draft: CustomDefinition = JSON.parse(JSON.stringify(prev));
      updater(draft);
      return draft;
    });
  };

  const updateListField = (key: string, field: keyof FieldRule, value: unknown) => {
    patch((draft) => {
      const current: FieldRule = draft.list.fields[key] || { ...EMPTY_RULE };
      draft.list.fields[key] = { ...current, [field]: value } as FieldRule;
    });
  };

  const updateDetailField = (key: string, field: keyof FieldRule, value: unknown) => {
    patch((draft) => {
      const current: FieldRule = draft.detail.fields[key] || { ...EMPTY_RULE };
      draft.detail.fields[key] = { ...current, [field]: value } as FieldRule;
    });
  };

  const listUrl = () => {
    const cfg = definition.list;
    if (cfg.firstPageUrl) return cfg.firstPageUrl;
    return cfg.urlTemplate.replace("{page}", "2").replace("{baseUrl}", definition.baseUrl);
  };

  const handleFetchHtml = async (url: string) => {
    if (!url) {
      onToast("请先填写地址");
      return;
    }
    setBusy(true);
    try {
      const res = await fetchCustomHtml(url, definition);
      if (!res.ok) {
        onToast(res.message);
        setHtmlPreview("");
        return;
      }
      setHtmlPreview(res.html);
      onToast(`${res.message}，可复制下方 HTML 到本地查看结构`);
    } catch (e) {
      onToast(e instanceof Error ? e.message : "抓取失败");
    } finally {
      setBusy(false);
    }
  };

  const handleTestList = async () => {
    setBusy(true);
    try {
      const res = await testCustomList(definition, 1);
      setListResult(res);
      onToast(res.message);
      const first = res.items?.[0];
      if (first && typeof first.detailUrl === "string" && !detailUrl) {
        setDetailUrl(first.detailUrl);
      }
    } catch (e) {
      onToast(e instanceof Error ? e.message : "测试失败");
    } finally {
      setBusy(false);
    }
}

  const handleTestDetail = async () => {
    setBusy(true);
    try {
      const targetDetailUrl =
        detailUrl || (listResult?.items?.[0]?.detailUrl as string | undefined) || "";
      const listItem = (listResult?.items?.[0] as Record<string, unknown>) || {};
      const res = await testCustomDetail(definition, targetDetailUrl, listItem);
      setDetailResult(res);
      onToast(res.message);
    } catch (e) {
      onToast(e instanceof Error ? e.message : "测试失败");
    } finally {
      setBusy(false);
    }
  };

  const handleSave = async () => {
    if (!name.trim()) {
      onToast("请填写采集源名称");
      return;
    }
    let vars = definition.detail.magnets.vars;
    try {
      vars = JSON.parse(varsText || "[]");
    } catch {
      onToast("磁力参数变量不是合法 JSON");
      return;
    }
    const finalDef: CustomDefinition = {
      ...definition,
      detail: { ...definition.detail, magnets: { ...definition.detail.magnets, vars } },
    };
    setBusy(true);
    try {
      if (editing) {
        await updateCustomSource(editing.id, { name: name.trim(), definition: finalDef });
      } else {
        await createCustomSource({ name: name.trim(), enabled: true, definition: finalDef });
      }
      onToast(editing ? "采集源已更新" : "采集源已创建，可在影片库“立即采集入库”时选择它");
      onSaved();
    } catch (e) {
      onToast(e instanceof Error ? e.message : "保存失败");
    } finally {
      setBusy(false);
    }
  };

  const stepPills = [
    "1. 列表与地址",
    "2. 列表字段规则",
    "3. 详情页规则",
    "4. 磁力与网络策略",
  ];

  return (
    <div>
      <div className="step-bar">
        {stepPills.map((label, idx) => (
          <button
            key={label}
            type="button"
            className={`step-pill ${step === idx ? "active" : ""} ${idx < step ? "done" : ""}`}
            onClick={() => setStep(idx)}
          >
            {label}
          </button>
        ))}
      </div>

      <div className="field">
        <label>采集源名称</label>
        <input value={name} placeholder="例如：JavBus 无码区" onChange={(e) => setName(e.target.value)} />
      </div>

      {step === 0 && (
        <>
          <div className="form-grid">
            <div className="field">
              <label>站点根地址（拼接相对链接用）</label>
              <input
                value={definition.baseUrl}
                placeholder="https://www.example.com"
                onChange={(e) => patch((d) => (d.baseUrl = e.target.value))}
              />
            </div>
            <div className="field">
              <label>第一页列表地址</label>
              <div style={{ display: "flex", gap: 8 }}>
                <input
                  value={definition.list.firstPageUrl}
                  placeholder="https://www.example.com/list"
                  onChange={(e) => patch((d) => (d.list.firstPageUrl = e.target.value))}
                />
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  style={{ whiteSpace: "nowrap" }}
                  disabled={busy}
                  onClick={() => handleFetchHtml(definition.list.firstPageUrl)}
                >
                  抓取 HTML
                </button>
              </div>
            </div>
            <div className="field">
              <label>列表分页模板（{`{page}`} 会替换为页码）</label>
              <input
                value={definition.list.urlTemplate}
                placeholder="https://www.example.com/list/page/{page}"
                onChange={(e) => patch((d) => (d.list.urlTemplate = e.target.value))}
              />
            </div>
            <div className="field">
              <label>列表条目选择器（每部影片的外层容器）</label>
              <input
                value={definition.list.itemSelector}
                placeholder="div.item 或 .movie-card"
                onChange={(e) => patch((d) => (d.list.itemSelector = e.target.value))}
              />
            </div>
            <div className="field">
              <label>“下一页存在”选择器（可选）</label>
              <input
                value={definition.list.hasMoreSelector}
                placeholder="a#next"
                onChange={(e) => patch((d) => (d.list.hasMoreSelector = e.target.value))}
              />
            </div>
            <div className="field">
              <label>每次最多采集页数</label>
              <input
                type="number"
                min={1}
                max={20}
                value={definition.list.maxPages}
                onChange={(e) => patch((d) => (d.list.maxPages = Number(e.target.value) || 1))}
              />
            </div>
          </div>
          {htmlPreview && (
            <div className="preview-box" style={{ marginTop: 10 }}>
              {htmlPreview.slice(0, 6000)}
            </div>
          )}
        </>
      )}

      {step === 1 && (
        <>
          <p style={{ fontSize: 12, color: "var(--muted)", marginTop: 0 }}>
            在列表条目内用 CSS 选择器提取字段。属性可选：text（文本）/ href（链接）/ src（图片）/
            title（提示文字）。相对链接会自动按列表页地址补全。
          </p>
          {LIST_FIELD_LABELS.map(({ key, label, required }) => {
            const rule = definition.list.fields[key] || EMPTY_RULE;
            return (
              <div className="rule-row" key={key}>
                <label style={{ fontSize: 12, color: required ? "var(--text)" : "var(--muted)" }}>
                  {label}
                  {required ? " *" : ""}
                </label>
                <input
                  placeholder="CSS 选择器，如 a.movie-box"
                  value={rule.selector}
                  onChange={(e) => updateListField(key, "selector", e.target.value)}
                />
                <select
                  value={rule.attr}
                  onChange={(e) => updateListField(key, "attr", e.target.value)}
                >
                  <option value="text">text 文本</option>
                  <option value="href">href 链接</option>
                  <option value="src">src 图片</option>
                  <option value="title">title 属性</option>
                </select>
                <input
                  placeholder="正则(可选)"
                  value={rule.regex || ""}
                  onChange={(e) => updateListField(key, "regex", e.target.value)}
                />
                <input
                  type="number"
                  min={0}
                  value={rule.group ?? 1}
                  onChange={(e) => updateListField(key, "group", Number(e.target.value) || 0)}
                />
              </div>
            );
          })}
          <div style={{ display: "flex", gap: 8, marginTop: 10, flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              disabled={busy}
              onClick={() => handleFetchHtml(listUrl())}
            >
              抓取列表 HTML
            </button>
            <button type="button" className="btn btn-primary btn-sm" disabled={busy} onClick={handleTestList}>
              测试命中
            </button>
          </div>
          {listResult && (
            <div style={{ marginTop: 12 }}>
              <div className={listResult.ok ? "ok-banner" : "error-banner"} style={{ marginBottom: 8 }}>
                {listResult.message}
              </div>
              {listResult.items && listResult.items.length > 0 && (
                <div className="preview-box">
                  {listResult.items.map((it, idx) => (
                    <div key={idx} style={{ marginBottom: 8 }}>
                      {JSON.stringify(it, null, 2)}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
          {htmlPreview && (
            <div className="preview-box" style={{ marginTop: 10 }}>
              {htmlPreview.slice(0, 6000)}
            </div>
          )}
        </>
      )}

      {step === 2 && (
        <>
          <div className="form-grid">
            <div className="field">
              <label>详情页 URL 模板（可选，{`{externalId}`} 替换详情标识）</label>
              <input
                value={definition.detail.urlTemplate}
                placeholder="https://www.example.com/detail/{externalId}"
                onChange={(e) => patch((d) => (d.detail.urlTemplate = e.target.value))}
              />
            </div>
            <div className="field">
              <label>当前测试的详情页 URL</label>
              <div style={{ display: "flex", gap: 8 }}>
                <input
                  value={detailUrl}
                  placeholder="可从列表测试结果自动填入"
                  onChange={(e) => setDetailUrl(e.target.value)}
                />
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  style={{ whiteSpace: "nowrap" }}
                  disabled={busy}
                  onClick={() => handleFetchHtml(detailUrl)}
                >
                  抓取 HTML
                </button>
              </div>
            </div>
          </div>
          {DETAIL_FIELD_LABELS.map(({ key, label }) => {
            const rule = definition.detail.fields[key] || EMPTY_RULE;
            return (
              <div className="rule-row" key={key}>
                <label style={{ fontSize: 12, color: "var(--muted)" }}>{label}</label>
                <input
                  placeholder="CSS 选择器，如 .col-md-3.info p"
                  value={rule.selector}
                  onChange={(e) => updateDetailField(key, "selector", e.target.value)}
                />
                <select
                  value={rule.attr}
                  onChange={(e) => updateDetailField(key, "attr", e.target.value)}
                >
                  <option value="text">text 文本</option>
                  <option value="href">href 链接</option>
                  <option value="src">src 图片</option>
                  <option value="title">title 属性</option>
                </select>
                <input
                  placeholder="正则(可选)"
                  value={rule.regex || ""}
                  onChange={(e) => updateDetailField(key, "regex", e.target.value)}
                />
                <label style={{ fontSize: 11, color: "var(--muted)", display: "flex", gap: 4, alignItems: "center" }}>
                  <input
                    type="checkbox"
                    style={{ width: "auto" }}
                    checked={Boolean(rule.multiple)}
                    onChange={(e) => updateDetailField(key, "multiple", e.target.checked)}
                  />
                  多条
                </label>
              </div>
            );
          })}
          <div style={{ display: "flex", gap: 8, marginTop: 10, flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              disabled={busy}
              onClick={() => handleFetchHtml(detailUrl)}
            >
              抓取详情 HTML
            </button>
            <button type="button" className="btn btn-primary btn-sm" disabled={busy} onClick={handleTestDetail}>
              测试详情规则
            </button>
          </div>
          {detailResult && (
            <div style={{ marginTop: 12 }}>
              <div className={detailResult.ok ? "ok-banner" : "error-banner"} style={{ marginBottom: 8 }}>
                {detailResult.message}
                {detailResult.missingFields && detailResult.missingFields.length > 0
                  ? `（未命中字段：${detailResult.missingFields.join("、")}）`
                  : ""}
              </div>
              {detailResult.fields && (
                <div className="preview-box">{JSON.stringify(detailResult.fields, null, 2)}</div>
              )}
            </div>
          )}
          {htmlPreview && (
            <div className="preview-box" style={{ marginTop: 10 }}>
              {htmlPreview.slice(0, 6000)}
            </div>
          )}
        </>
      )}

      {step === 3 && (
        <>
          <div className="form-grid">
            <div className="field">
              <label>磁力获取方式</label>
              <select
                value={definition.detail.magnets.mode}
                onChange={(e) =>
                  patch((d) => {
                    d.detail.magnets.mode = e.target.value as "html" | "ajax-html" | "json";
                  })
                }
              >
                <option value="html">详情页 HTML 内直接解析</option>
                <option value="ajax-html">请求附加接口返回 HTML 片段</option>
                <option value="json">请求接口返回 JSON 数据</option>
              </select>
            </div>
            {definition.detail.magnets.mode !== "html" && (
              <div className="field">
                <label>接口地址模板（可用 {`{变量}`} 拼接口参数）</label>
                <input
                  value={definition.detail.magnets.request.urlTemplate}
                  placeholder="https://www.example.com/ajax.php?gid={gid}&uc={uc}"
                  onChange={(e) => patch((d) => (d.detail.magnets.request.urlTemplate = e.target.value))}
                />
              </div>
            )}
            {definition.detail.magnets.mode !== "html" && (
              <div className="field">
                <label>请求方法与 Referer</label>
                <div style={{ display: "flex", gap: 8 }}>
                  <select
                    value={definition.detail.magnets.request.method}
                    onChange={(e) =>
                      patch((d) => {
                        d.detail.magnets.request.method = e.target.value as "GET" | "POST";
                      })
                    }
                  >
                    <option value="GET">GET</option>
                    <option value="POST">POST</option>
                  </select>
                  <span style={{ fontSize: 12, color: "var(--muted)", alignSelf: "center" }}>
                    Referer 自动使用详情页地址
                  </span>
                </div>
              </div>
            )}
            {definition.detail.magnets.mode !== "html" && (
              <div className="field">
                <label>接口参数变量（JSON，支持从详情 HTML 正则提取、列表字段引用）</label>
                <textarea
                  rows={8}
                  style={{ fontFamily: "monospace", fontSize: 12 }}
                  value={varsText}
                  onChange={(e) => setVarsText(e.target.value)}
                  placeholder={`[\n  {"name":"gid","source":"detail-html","regex":"gid\\\\s*=\\\\s*(\\\\d+)"},\n  {"name":"uc","source":"detail-html","regex":"uc\\\\s*=\\\\s*(\\\\d+)"},\n  {"name":"floor","source":"random","min":1,"max":1000},\n  {"name":"code","source":"list-field","field":"code"}\n]`}
                />
                <span style={{ fontSize: 11, color: "var(--muted)" }}>
                  source 可选：detail-html / detail-field / list-field / fixed / random / now
                </span>
              </div>
            )}
            {definition.detail.magnets.mode === "json" ? (
              <div className="field">
                <label>JSON 字段路径</label>
                <div style={{ display: "grid", gap: 6 }}>
                  {(
                    [
                      ["itemsPath", "列表路径 itemsPath"],
                      ["magnetPath", "磁力字段 magnetPath"],
                      ["namePath", "名称字段 namePath"],
                      ["sizePath", "大小文本 sizePath"],
                      ["sizeBytesPath", "大小字节 sizeBytesPath"],
                    ] as const
                  ).map(([key, label]) => (
                    <input
                      key={key}
                      value={definition.detail.magnets[key]}
                      placeholder={label}
                      onChange={(e) => patch((d) => (d.detail.magnets[key] = e.target.value))}
                    />
                  ))}
                </div>
              </div>
            ) : (
              <div className="form-grid">
                <div className="field">
                  <label>磁力条目选择器</label>
                  <input
                    value={definition.detail.magnets.itemSelector}
                    onChange={(e) => patch((d) => (d.detail.magnets.itemSelector = e.target.value))}
                  />
                </div>
                <div className="field">
                  <label>磁力链接选择器</label>
                  <input
                    value={definition.detail.magnets.magnetSelector}
                    onChange={(e) => patch((d) => (d.detail.magnets.magnetSelector = e.target.value))}
                  />
                </div>
                <div className="field">
                  <label>文件名字段选择器（可选）</label>
                  <input
                    value={definition.detail.magnets.nameSelector}
                    onChange={(e) => patch((d) => (d.detail.magnets.nameSelector = e.target.value))}
                  />
                </div>
                <div className="field">
                  <label>大小字段选择器（可选）</label>
                  <input
                    value={definition.detail.magnets.sizeSelector}
                    placeholder="td:nth-of-type(2)"
                    onChange={(e) => patch((d) => (d.detail.magnets.sizeSelector = e.target.value))}
                  />
                </div>
              </div>
            )}
          </div>

          <button
            type="button"
            className="btn btn-secondary btn-sm"
            style={{ marginTop: 8 }}
            disabled={busy}
            onClick={handleTestDetail}
          >
            测试磁力规则
          </button>
          {detailResult?.magnets && (
            <div className="preview-box" style={{ marginTop: 10 }}>
              {detailResult.magnets.length === 0
                ? "未命中磁力链接"
                : JSON.stringify(detailResult.magnets, null, 2)}
            </div>
          )}

          <hr style={{ border: "none", borderTop: "1px solid var(--border)", margin: "18px 0" }} />
          <h4 style={{ margin: "0 0 10px" }}>网络与防风控策略</h4>
          <div className="form-grid">
            <div className="field">
              <label style={{ display: "flex", gap: 8, alignItems: "center", color: "var(--text)" }}>
                <input
                  type="checkbox"
                  style={{ width: "auto" }}
                  checked={definition.network.useProxy}
                  onChange={(e) => patch((d) => (d.network.useProxy = e.target.checked))}
                />
                使用全局/站点代理
              </label>
              <label style={{ display: "flex", gap: 8, alignItems: "center", color: "var(--text)" }}>
                <input
                  type="checkbox"
                  style={{ width: "auto" }}
                  checked={definition.network.useFlareSolverr}
                  onChange={(e) => patch((d) => (d.network.useFlareSolverr = e.target.checked))}
                />
                命中 Cloudflare 时使用 FlareSolverr 过墙
              </label>
            </div>
            <div className="field">
              <label>Cookie（分号分隔 key=value）</label>
              <textarea
                rows={2}
                value={definition.network.cookie}
                placeholder="cf_clearance=...; PHPSESSID=..."
                onChange={(e) => patch((d) => (d.network.cookie = e.target.value))}
              />
            </div>
            <div className="field">
              <label>User-Agent（留空使用内置浏览器 UA）</label>
              <input
                value={definition.network.userAgent}
                onChange={(e) => patch((d) => (d.network.userAgent = e.target.value))}
              />
            </div>
            <div className="field">
              <label>请求超时 / 重试次数</label>
              <div style={{ display: "flex", gap: 8 }}>
                <input
                  type="number"
                  min={5}
                  value={definition.network.timeoutSec}
                  onChange={(e) => patch((d) => (d.network.timeoutSec = Number(e.target.value) || 25))}
                />
                <input
                  type="number"
                  min={0}
                  max={5}
                  value={definition.network.retries}
                  onChange={(e) => patch((d) => (d.network.retries = Number(e.target.value) || 0))}
                />
              </div>
            </div>
          </div>
          <div className="form-grid" style={{ marginTop: 10 }}>
            <div className="field">
              <label>请求间隔下限 / 上限（毫秒，随机）</label>
              <div style={{ display: "flex", gap: 8 }}>
                <input
                  type="number"
                  min={0}
                  value={definition.behavior.minDelayMs}
                  onChange={(e) => patch((d) => (d.behavior.minDelayMs = Number(e.target.value) || 0))}
                />
                <input
                  type="number"
                  min={0}
                  value={definition.behavior.maxDelayMs}
                  onChange={(e) => patch((d) => (d.behavior.maxDelayMs = Number(e.target.value) || 0))}
                />
              </div>
            </div>
            <div className="field">
              <label>每分钟最多请求数（限速防封）</label>
              <input
                type="number"
                min={1}
                max={120}
                value={definition.behavior.requestsPerMinute}
                onChange={(e) =>
                  patch((d) => (d.behavior.requestsPerMinute = Number(e.target.value) || 20))
                }
              />
            </div>
            <div className="field">
              <label>每次采集页数上限</label>
              <input
                type="number"
                min={1}
                max={20}
                value={definition.behavior.maxPagesPerRun}
                onChange={(e) =>
                  patch((d) => (d.behavior.maxPagesPerRun = Number(e.target.value) || 5))
                }
              />
            </div>
          </div>
        </>
      )}

      <button
        type="button"
        className="btn btn-primary"
        style={{ marginTop: 16 }}
        disabled={busy}
        onClick={handleSave}
      >
        {editing ? "保存采集源修改" : "保存并启用采集源"}
      </button>
    </div>
  );
}
