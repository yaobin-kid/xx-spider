import { useState } from "react";
import {
  createCustomSource,
  fetchCustomHtml,
  lintCustomSource,
  testCustomDetail,
  testCustomList,
  testCustomMagnet,
  updateCustomSource,
} from "../api";
import type { MagnetRequestTestResult } from "../api";
import type {
  ClickStep,
  CustomDefinition,
  CustomLintItem,
  CustomSource,
  CustomTestResult,
  FieldRule,
  GalleryConfig,
  MagnetVar,
} from "../types";

const BUILTIN_MAGNET_VARS = new Set(["detailUrl", "externalId", "code", "title", "baseUrl"]);

/** 扫描详情 HTML 里的 var/let/const 与隐藏 input，方便用户发现可用参数。 */
function scanDetailParams(html: string): Array<{ name: string; value: string }> {
  const found = new Map<string, string>();
  const jsPattern = /(?:var|let|const)\s+([A-Za-z_$][\w$]*)\s*=\s*['"]?([^'";\n]+?)['"]?\s*;/g;
  let match: RegExpExecArray | null;
  while ((match = jsPattern.exec(html)) !== null) {
    const name = match[1];
    const value = match[2].trim();
    if (!value || value.length > 120) continue;
    if (!found.has(name)) found.set(name, value);
  }
  const inputPattern = /<input[^>]*name=["']([\w-]+)["'][^>]*value=["']([^"']*)["'][^>]*>/gi;
  while ((match = inputPattern.exec(html)) !== null) {
    if (!found.has(match[1])) found.set(match[1], match[2]);
  }
  return Array.from(found.entries())
    .slice(0, 40)
    .map(([name, value]) => ({ name, value }));
}

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function parseMagnetVars(text: string): MagnetVar[] | null {
  try {
    const parsed = JSON.parse(text || "[]");
    return Array.isArray(parsed) ? (parsed as MagnetVar[]) : null;
  } catch {
    return null;
  }
}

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
  { key: "galleryUrls", label: "详情剧照（多张）", multiple: true },
];

const EMPTY_RULE: FieldRule = { selector: "", attr: "text", multiple: false, regex: "", group: 1 };

/** 详情剧照默认配置：选择器/属性走 detail.fields["galleryUrls"]，这里只管兜底方式。 */
const DEFAULT_GALLERY: GalleryConfig = {
  enabled: true,
  mode: "auto",
  request: { urlTemplate: "", method: "GET", headers: {}, body: {} },
  vars: [],
  itemsPath: "",
  imagePath: "",
  scriptRegex: "",
};

/** 剧照获取方式的说明：直接告诉用户什么情况该选哪个。 */
const GALLERY_MODE_HINTS: Record<GalleryConfig["mode"], string> = {
  auto: "推荐先用这个：先看上面「剧照规则」在详情页取到什么 → 取不到再扫页面 script 里的图片数组 → 最后才请求剧照接口，命中一次就停。",
  html: "只认上面那条「剧照规则」，不做任何兜底。适用于详情页 HTML 里本来就有剧照地址的站点。",
  "ajax-html": "剧照由接口返回一段 HTML 时用：填接口地址（可用 {gid} 等变量），返回的 HTML 会用上面那条「剧照规则」解析。",
  json: "剧照由接口返回 JSON 时用：除了接口地址，还要填「图片数组路径」和「单张图片字段」。",
};

/** 让 iframe 预览能正确加载相对路径的图片/样式：补一个 <base href>。 */
function buildPreviewDoc(html: string, baseUrl: string): string {
  if (!baseUrl) return html;
  const baseTag = `<base href="${baseUrl.replace(/"/g, "&quot;")}">`;
  if (/<head[^>]*>/i.test(html)) {
    return html.replace(/<head[^>]*>/i, (match) => `${match}${baseTag}`);
  }
  return `<!DOCTYPE html><html><head><meta charset="utf-8">${baseTag}</head><body>${html}</body></html>`;
}

function defaultDefinition(): CustomDefinition {
  return {
    baseUrl: "",
    cleanup: [],
    codeNormalize: [],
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
      clicks: [],
      script: "",
      fields: {},
      magnets: {
        mode: "html",
        request: { urlTemplate: "", method: "GET", headers: {}, body: {} },
        vars: [],
        itemSelector: "",
        magnetSelector: "a[href^='magnet:']",
        magnetAttr: "href",
        magnetRegex: "",
        magnetDecode: "",
        rules: [],
        nameSelector: "",
        sizeSelector: "",
        dateSelector: "",
        itemsPath: "",
        magnetPath: "magnet",
        namePath: "name",
        sizePath: "size",
        sizeBytesPath: "sizeBytes",
      },
      gallery: { ...DEFAULT_GALLERY },
    },
    network: {
      useProxy: true,
      useFlareSolverr: true,
      mediaProxyMode: "auto",
      forceRender: false,
      renderEngine: "auto",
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

export function ScraperGuide() {
  return (
    <div className="scraper-guide">
      <h4>采集器使用指南</h4>
      <ol className="guide-steps">
        <li>
          <strong>准备列表地址</strong>
          <p>
            填写站点根地址、第一页列表地址；如果有分页，在“分页模板”里用{" "}
            <code>{"{page}"}</code> 表示页码，例如{" "}
            <code>https://www.example.com/list/page/{"{page}"}</code>。
            如果站点是查询参数分页（<code>?page=1</code>），直接把第一页地址粘进去即可，
            采集时会自动把 <code>page</code> 参数换成对应页码。
            再填写列表条目选择器，通常就是每部影片的外层容器，如 <code>div.item</code>。
          </p>
        </li>
        <li>
          <strong>抓取 HTML 并测试列表规则</strong>
          <p>
            点“抓取列表 HTML”，在预览里找到封面、标题、详情链接所在标签，分别填写 CSS
            选择器，点“测试命中”。只要示例里能看到标题、详情链接和封面地址，列表规则就算通过。
          </p>
        </li>
        <li>
          <strong>配置详情页与磁力规则（第 4 步）</strong>
          <p>
            点“抓取详情 HTML”查看详情结构，填写番号、发行日期、时长、片商、演员、标签、封面、剧照；
            演员/标签/剧照这类多个值的字段勾选“多条”。填好后点“测试详情规则”确认。
          </p>
          <p>
            磁力在详情页里就直接选“详情页 HTML”；如果磁力由接口返回：
            选择“AJAX HTML 片段”或“JSON 数据”，填写接口地址模板（如{" "}
            <code>https://site.com/ajax.php?gid={"{"}gid{"}"}&amp;uc=1</code>
            ），并在“接口参数变量”里用 JSON 定义 <code>gid</code> 怎么来
            （从详情 HTML 正则提取、引用列表字段、固定值或随机数）。可点“抓取详情页并扫描参数”
            自动列出页面里可用的参数，再点“按接口地址生成变量”一键生成。点“测试磁力规则”确认能拿到{" "}
            <code>magnet:</code> 链接。
          </p>
        </li>
        <li>
          <strong>网络与频率，然后保存</strong>
          <p>
            按需开启代理、FlareSolverr、填写 Cookie/UA；请求间隔与每分钟上限用于模拟人的浏览节奏、降低风控。
            保存后可在采集源列表点“采集此源”，或到影片库“立即采集入库”选择它。只有拿到磁力链接的影片才会入库。
          </p>
        </li>
      </ol>

      <div className="guide-selector">
        <h5>选择器怎么写</h5>
        <ul>
          <li>
            <code>div.item</code> = 标签名 + class；<code>#next</code> = id；
            <code>a.movie-box</code> = a 标签且 class 为 movie-box
          </li>
          <li>
            <code>.list .item</code> = class 为 list 内部任意层级的 item；
            <code>.list &gt; .item</code> = 只取直接子级
          </li>
          <li>
            取文字、链接、图片：属性选 <code>text</code> / <code>href</code> /{" "}
            <code>src</code>；懒加载图片可直接在属性框填 <code>data-src</code>
          </li>
          <li>
            列表字段只在“当前这一条影片”内部查找；详情字段在整张详情页查找
          </li>
        </ul>
      </div>

      <div className="guide-selector">
        <h5>同一个父级下多个相同标签，怎么取第几个</h5>
        <pre>{`<div class="info">
  <p>識別碼: AAA-001</p>
  <p>發行日期: 2026-12-18</p>
  <p>時長: 120分鐘</p>
</div>`}</pre>
        <ul>
          <li>
            第 1 个 p：<code>.info &gt; p:nth-of-type(1)</code>
          </li>
          <li>
            第 2 个 p：<code>.info &gt; p:nth-of-type(2)</code>
          </li>
          <li>
            最后一个 p：<code>.info &gt; p:last-of-type</code>
          </li>
          <li>
            第 2 个开始的所有 p：<code>.info &gt; p:nth-of-type(n+2)</code>
          </li>
          <li>
            第 2 个子元素（不管标签名）：<code>.info &gt; *:nth-child(2)</code>
          </li>
        </ul>
        <p className="help-warn">
          区别：<code>nth-of-type(2)</code> 只数“同名标签”里的第 2 个；
          <code>nth-child(2)</code> 数所有子元素里的第 2 个。两个 p 中间夹了 span 时，
          用 <code>nth-of-type</code> 才不会错位。
        </p>
        <p>
          按钮、标签等同类元素同理：<code>button.btn:nth-of-type(2)</code>、
          <code>span.badge:nth-of-type(2)</code>。
          演员、标签这种要把多个结果全部取出来的字段，勾选“多条”，
          选择器会收集所有匹配项并自动去重。
        </p>
      </div>

      <div className="guide-selector">
        <h5>正则怎么截取</h5>
        <ul>
          <li>
            默认取第 1 个括号里的内容：文本 <code>發行日期: 2026-12-18</code> 用{" "}
            <code>(\d&#123;4&#125;)</code> 得到 <code>2026</code>
          </li>
          <li>
            完整日期：<code>\d&#123;4&#125;-\d&#123;2&#125;-\d&#123;2&#125;</code>；
            时长：<code>\d+\s*分鐘</code>；番号：<code>[:：]\s*(\S+)</code>
          </li>
          <li>不写括号时保存整个匹配结果；分组序号填错会取不到期望内容</li>
        </ul>
      </div>
    </div>
  );
}

const REGEX_PRESETS: Array<{ label: string; pattern: string; sample: string }> = [
  { label: "完整日期", pattern: "\\d{4}-\\d{2}-\\d{2}", sample: "2026-12-18" },
  { label: "只取年份", pattern: "(\\d{4})", sample: "2026-12-18 → 2026" },
  { label: "年月", pattern: "\\d{4}[-/年]\\d{1,2}", sample: "2026-12 / 2026年12" },
  { label: "时分秒", pattern: "\\d{1,2}:\\d{2}:\\d{2}", sample: "01:23:45" },
  { label: "中文时长", pattern: "\\d+\\s*(?:分钟|分鐘|min)", sample: "120分钟" },
  { label: "番号", pattern: "([A-Z]{2,6}-\\d{2,5})", sample: "HEYZO-3999" },
  { label: "分辨率", pattern: "(\\d{3,4})\\s*[x×]\\s*(\\d{3,4})", sample: "1920x1080" },
  { label: "文件大小", pattern: "([\\d.]+\\s*(?:GB|MB|TB|GiB|MiB))", sample: "4.08GB" },
  { label: "磁力链接", pattern: "(magnet:\\?xt=urn:btih:[A-Za-z0-9]+)", sample: "magnet:?xt=urn:btih:…" },
];

function RegexPresetList() {
  const [copied, setCopied] = useState("");
  const copy = async (pattern: string) => {
    try {
      await navigator.clipboard.writeText(pattern);
      setCopied(pattern);
      window.setTimeout(() => setCopied(""), 1500);
    } catch {
      // 剪贴板不可用时忽略，用户仍可手动选中复制
    }
  };
  return (
    <div>
      <h5>常用正则（点复制）</h5>
      {REGEX_PRESETS.map((item) => (
        <div className="regex-preset" key={item.label}>
          <div className="regex-preset-body">
            <strong>{item.label}</strong>
            <code>{item.pattern}</code>
            <span className="regex-sample">示例：{item.sample}</span>
          </div>
          <button type="button" className="ghost" onClick={() => copy(item.pattern)}>
            {copied === item.pattern ? "已复制" : "复制"}
          </button>
        </div>
      ))}
      <p className="regex-tip">
        默认取第 1 个括号里的内容；不需要截取时把正则留空，直接取属性原文。
      </p>
    </div>
  );
}

function SelectorHelp({ open, onClose }: { open: boolean; onClose: () => void }) {
  if (!open) return null;
  return (
    <div className="help-backdrop" onClick={onClose}>
      <aside
        className="help-drawer selector-help"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="help-drawer-head">
          <strong>选择器与正则速查</strong>
          <button type="button" className="ghost" onClick={onClose}>
            关闭
          </button>
        </div>
        <div className="help-content">
          <RegexPresetList />
        <h5>1. 基本写法</h5>
        <ul>
          <li>
            <code>div.item</code>：标签名 + class
          </li>
          <li>
            <code>#next</code>：id 为 next 的元素
          </li>
          <li>
            <code>a.movie-box</code>：a 标签且 class 含 movie-box
          </li>
          <li>
            <code>.list .item</code>：后代（任意层级）；<code>.list &gt; .item</code>：仅直接子级
          </li>
        </ul>

        <h5>2. 同一个父级下有两个相同标签（重点）</h5>
        <pre>{`<div class="info">
  <p>識別碼: AAA-001</p>
  <p>發行日期: 2026-12-01</p>
</div>`}</pre>
        <ul>
          <li>
            <code>div.info &gt; p:nth-of-type(1)</code> → 第 1 个 p（識別碼）
          </li>
          <li>
            <code>div.info &gt; p:nth-of-type(2)</code> → 第 2 个 p（發行日期）
          </li>
          <li>
            <code>div.info &gt; p:last-of-type</code> → 最后一个 p
          </li>
          <li>
            <code>div.info &gt; p:nth-of-type(n+2)</code> → 第 2 个及之后的所有 p
          </li>
          <li>
            <code>div.info &gt; *:nth-child(2)</code> → 第 2 个子元素（不区分标签名）
          </li>
        </ul>
        <p className="help-warn">
          注意：<code>nth-of-type</code> 只数“相同标签名”的兄弟节点；
          <code>nth-child</code> 数“所有子元素”。如果两个 p 中间夹了 span/div，
          用 nth-of-type 更稳；如果两个目标标签名不同，用 nth-child 或给目标加 class。
        </p>

        <h5>3. 按钮或多个同名 class</h5>
        <ul>
          <li>
            <code>button.btn:nth-of-type(2)</code>、<code>span.badge:nth-of-type(2)</code>
          </li>
          <li>
            加上父级限定更稳：<code>.photo-info span:nth-of-type(2)</code>
          </li>
        </ul>

        <h5>4. 属性选择与过滤</h5>
        <ul>
          <li>
            <code>a[href^="magnet:"]</code>：href 以 magnet: 开头
          </li>
          <li>
            <code>a[href*="/genre/"]</code>：href 包含 /genre/
          </li>
          <li>
            <code>img[data-src]</code>：带有 data-src 属性
          </li>
          <li>
            <code>a:not(.ad)</code>：排除 class 为 ad 的链接
          </li>
        </ul>

        <h5>5. 取文字还是属性</h5>
        <ul>
          <li>
            属性下拉：<code>text</code> 取文本；<code>href</code>/<code>src</code>/<code>title</code>
            取属性；相对链接会自动补全为绝对地址
          </li>
          <li>
            图片懒加载时可直接在选择器属性栏填 <code>data-src</code> 或 <code>data-original</code>
          </li>
          <li>
            剧照/封面模糊通常不是下载超时，而是选到了缩略图：优先选 <code>a</code> 的{" "}
            <code>href</code>（原图地址），或属性选 <code>srcset</code> 自动取最大尺寸
          </li>
        </ul>

        <h5>6. 剧照为什么保存下来是模糊的</h5>
        <ul>
          <li>
            页面上的 <code>&lt;img src&gt;</code> 经常只是预览图，真正的原图在{" "}
            <code>a[href]</code>、<code>data-src</code>、<code>data-original</code> 或{" "}
            <code>srcset</code> 里
          </li>
          <li>
            推荐：选择器选 <code>a</code>，属性选 <code>href</code>；如果图片直接在{" "}
            <code>img</code> 上，属性选 <code>srcset</code> 或 <code>src</code>
            （程序会自动优先取 data-src/srcset 中最大的图）
          </li>
          <li>
            大图写在 <code>onmouseover</code> / <code>onclick</code> 属性里时：属性框直接输入属性名（如{" "}
            <code>onmouseover</code>），正则填 <code>showtrail\(\s*['"]([^'"]+)['"]</code> 即可取出其中的地址
          </li>
          <li>下载是完整读取的，超时会报错而不是保存半张图，所以模糊基本都来自缩略图地址</li>
        </ul>

        <h5>7. 正则清洗</h5>
        <ul>
          <li>默认取第 1 个括号捕获组，分组序号可调整；不写括号时取整个匹配</li>
          <li>
            例：文本 <code>識別碼: AAA-001</code>，正则 <code>[:：]\s*(\S+)</code> → <code>AAA-001</code>
          </li>
          <li>
            日期：<code>\d&#123;4&#125;-\d&#123;2&#125;-\d&#123;2&#125;</code>；时长：
            <code>\d+\s*分鐘</code>
          </li>
          <li>演员、标签这类多值字段请勾选“多条”，匹配到的所有结果会收集并去重</li>
        </ul>

        <h5>8. 实战示例：从「發行日期」p 里取年份</h5>
        <pre>{`<p><span class="header">發行日期:</span> 2026-12-18</p>`}</pre>
        <ul>
          <li>
            选择器：<code>.col-md-3.info &gt; p:nth-of-type(2)</code>（第 2 个 p，按实际位置调序号）
          </li>
          <li>
            属性：<code>text</code> → 得到 <code>發行日期: 2026-12-18</code>
          </li>
          <li>
            正则取年份：<code>(\d&#123;4&#125;)</code>，分组 <code>1</code> → <code>2026</code>
          </li>
          <li>
            完整日期：<code>\d&#123;4&#125;-\d&#123;2&#125;-\d&#123;2&#125;</code>
            （不写括号取整体，直接填这个即可只保留日期）
          </li>
          <li>
            只取月：<code>\d&#123;4&#125;-(\d&#123;2&#125;)-\d&#123;2&#125;</code>，分组 1 → <code>12</code>
          </li>
          <li>
            更稳的年份写法（避免匹配到时长里的数字）：<code>(\d&#123;4&#125;)-\d&#123;2&#125;-\d&#123;2&#125;</code>
          </li>
        </ul>
        <p className="help-warn">
          选择器支持按文字内容定位：<code>p:-soup-contains("發行日期")</code>{" "}
          会选中包含该文字的 p，比数序号稳得多。只有页面结构非常固定时才用{" "}
          <code>nth-of-type</code> 序号。
        </p>

        <h5>9. 实战示例：信息块（识别码 / 日期 / 时长 / 片商 / 类别 / 演员）</h5>
        <pre>{`<div class="col-md-3 info">
  <p><span class="header">識別碼:</span> <span>SAMPLE-108</span></p>
  <p><span class="header">發行日期:</span> 2026-08-15</p>
  <p><span class="header">長度:</span> 120分鐘</p>
  <p><span class="header">製作商:</span> <a href="/studio/b2">星光映像</a></p>
  <p class="header">類別:</p>
  <p><span class="genre"><a href="/genre/g1">劇情</a></span>
     <span class="genre"><a href="/genre/g2">喜劇</a></span></p>
  <ul><div id="star_vf4" class="star-box">
    <div class="star-name"><a href="/star/s01">林夏希</a></div>
  </div></ul>
</div>`}</pre>
        <ul>
          <li>
            番号：<code>div.col-md-3.info &gt; p:-soup-contains("識別碼") span:last-of-type</code>
            ，属性 <code>text</code> → <code>SAMPLE-108</code>
          </li>
          <li>
            发行日期：<code>div.col-md-3.info &gt; p:-soup-contains("發行日期")</code>
            ，属性 <code>text</code>，正则 <code>\d&#123;4&#125;-\d&#123;2&#125;-\d&#123;2&#125;</code> →{" "}
            <code>2026-08-15</code>
          </li>
          <li>
            时长：<code>div.col-md-3.info &gt; p:-soup-contains("長度")</code>
            ，正则 <code>\d+</code> → <code>120</code>（要带单位就用 <code>\d+\s*分鐘</code>）
          </li>
          <li>
            导演 / 制作商 / 发行商 / 系列：在对应 p 后面接 <code> a</code>，
            如 <code>div.col-md-3.info &gt; p:-soup-contains("製作商") a</code>，属性 <code>text</code> →{" "}
            <code>星光映像</code>
          </li>
          <li>
            类别（多值）：<code>div.col-md-3.info &gt; p:-soup-contains("類別") + p span.genre a</code>
            ，勾选“多条” → <code>劇情 / 喜劇 / …</code>。
            <code>+ p</code> 表示紧挨着的下一个同级 p，避免把包含“類別”的标题 p 也算进去
          </li>
          <li>
            演员（多值）：<code>div.col-md-3.info div[id^="star_"] .star-name a</code>
            ，勾选“多条” → <code>林夏希</code>。
            用 <code>[id^="star_"]</code> 是因为 id 会随影片变化（star_vf4…），
            也可以简写成 <code>div.star-box .star-name a</code>
          </li>
          <li>
            演员兜底（页面底部还有一列同名链接）：<code>div.col-md-3.info &gt; p:-soup-contains("演員") + p a</code>
          </li>
        </ul>
        <p className="help-warn">
          别用 <code>p:nth-of-type(8)</code> 这类硬编码序号：本结构里“類別”标题本身也是一个{" "}
          <code>p</code>，序号一改就错位；按文字定位（<code>:-soup-contains</code>）最稳。
          取值时注意 <code>span.header</code> 只是标签，值在它后面，所以取{" "}
          <code>span:last-of-type</code> 或整段 p 的 <code>text</code> 再配正则。
        </p>

        <h5>10. 调试建议</h5>
        <ul>
          <li>先点“抓取 HTML”，在预览里搜索标题/番号附近的标签结构，再写选择器</li>
          <li>列表字段只在“当前条目”内查找；详情字段在整页查找</li>
          <li>测试为空时，先缩短选择器（先只写 class，确认命中后再补层级和序号）</li>
        </ul>
        </div>
      </aside>
    </div>
  );
}

export function CustomSourceWizard({ onToast, onSaved, editing }: Props) {
  const [name, setName] = useState(editing?.name || "");
  const [definition, setDefinition] = useState<CustomDefinition>(() => {
    const base: CustomDefinition = editing
      ? JSON.parse(JSON.stringify(editing.definition))
      : defaultDefinition();
    // 老规则里没有剧照配置，补一份默认值，避免界面读到 undefined
    if (!base.detail.gallery) {
      base.detail.gallery = { ...DEFAULT_GALLERY };
    }
    return base;
  });
  const [step, setStep] = useState(0);
  const [helpOpen, setHelpOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [listResult, setListResult] = useState<CustomTestResult | null>(null);
  const [detailResult, setDetailResult] = useState<CustomTestResult | null>(null);
  const [htmlPreview, setHtmlPreview] = useState("");
  // 抓到的 HTML 旁边渲染一份，方便直接用浏览器审查元素调选择器
  const [htmlPreviewUrl, setHtmlPreviewUrl] = useState("");
  const [htmlPreviewMode, setHtmlPreviewMode] = useState<"render" | "source">("render");
  const [detectedVars, setDetectedVars] = useState<Array<{ name: string; value: string }>>([]);
  const [magnetTest, setMagnetTest] = useState<MagnetRequestTestResult | null>(null);
  const [detailUrl, setDetailUrl] = useState("");
  // 规则自检结果：保存/测试时提示“这个规则大概率跑不出数据”的地方
  const [lintIssues, setLintIssues] = useState<CustomLintItem[]>([]);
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

  /** 修改详情页的点击规则列表（按索引修改 / 增删）。 */
  const patchClicks = (updater: (steps: ClickStep[]) => ClickStep[]) => {
    patch((draft) => {
      draft.detail.clicks = updater([...(draft.detail.clicks || [])]);
    });
  };

  /** 列表页已配置的字段（详情页留空时会自动沿用列表值）。 */
  const listConfiguredKeys = new Set(
    Object.entries(definition.list.fields || {})
      .filter(([, rule]) => Boolean(rule?.selector?.trim()))
      .map(([key]) => key)
  );

  /** 详情里和列表完全重复的字段：选择器与属性都一致，删掉也不会丢数据。 */
  const duplicateDetailKeys = Object.keys(definition.detail.fields || {}).filter((key) => {
    const listRule = definition.list.fields[key];
    const detailRule = definition.detail.fields[key];
    if (!listRule?.selector?.trim() || !detailRule?.selector?.trim()) return false;
    return (
      listRule.selector.trim() === detailRule.selector.trim() &&
      (listRule.attr || "text") === (detailRule.attr || "text")
    );
  });

  const listUrl = () => {
    const cfg = definition.list;
    if (cfg.firstPageUrl) return cfg.firstPageUrl;
    // 预览必须跟真实采集的第一页一致，否则会误以为采集跳过了第一页
    return cfg.urlTemplate.replace("{page}", "1").replace("{baseUrl}", definition.baseUrl);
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
      setHtmlPreviewUrl(url);
      onToast(`${res.message}，右侧可以直接审查渲染后的结构`);
    } catch (e) {
      onToast(e instanceof Error ? e.message : "抓取失败");
    } finally {
      setBusy(false);
    }
  };

  /** 规则自检：静态检查选择器/分页/详情模板/磁力规则，返回问题列表。 */
  const runLint = async (definitionToCheck: CustomDefinition) => {
    try {
      const res = await lintCustomSource(definitionToCheck);
      setLintIssues(res.items);
      return res.items;
    } catch {
      // 自检失败不阻塞测试与保存
      return [];
    }
  };

  const handleTestList = async () => {
    setBusy(true);
    try {
      // 先做静态自检，规则明显不对时不必等请求回来才发现
      await runLint(definition);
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

  const currentDefinition = (): CustomDefinition => {
    const vars = parseMagnetVars(varsText);
    if (!vars) return definition;
    return {
      ...definition,
      detail: {
        ...definition.detail,
        magnets: { ...definition.detail.magnets, vars },
      },
    };
  };

  const handleTestDetail = async () => {
    setBusy(true);
    try {
      const targetDetailUrl =
        detailUrl || (listResult?.items?.[0]?.detailUrl as string | undefined) || "";
      const listItem = (listResult?.items?.[0] as Record<string, unknown>) || {};
      const res = await testCustomDetail(currentDefinition(), targetDetailUrl, listItem);
      setDetailResult(res);
      // 测试返回的是点击规则执行完的最终 DOM，直接渲染出来对照选择器
      if (res.html) {
        setHtmlPreview(res.html);
        setHtmlPreviewUrl(targetDetailUrl);
      }
      onToast(res.message);
    } catch (e) {
      onToast(e instanceof Error ? e.message : "测试失败");
    } finally {
      setBusy(false);
    }
  };

  const handleScanDetailParams = async () => {
    const target =
      detailUrl.trim() || ((listResult?.items?.[0]?.detailUrl as string | undefined) || "");
    if (!target) {
      onToast("请先在“详情页规则”里填写详情 URL，或先测试列表规则");
      return;
    }
    setBusy(true);
    try {
      const res = await fetchCustomHtml(target, definition);
      if (!res.ok) {
        onToast(res.message);
        return;
      }
      setHtmlPreview(res.html);
      setHtmlPreviewUrl(target);
      const found = scanDetailParams(res.html);
      setDetectedVars(found);
      onToast(
        found.length
          ? `在详情 HTML 中识别到 ${found.length} 个参数，可点“按接口参数生成变量”`
          : "未识别到 var/const 形式的参数，请在 HTML 里手动搜索 gid、img 等关键字"
      );
    } catch (e) {
      onToast(e instanceof Error ? e.message : "抓取失败");
    } finally {
      setBusy(false);
    }
  };

  const handleGenerateVars = () => {
    const template = definition.detail.magnets.request.urlTemplate;
    const names = Array.from(
      new Set(Array.from(template.matchAll(/\{([A-Za-z_][\w-]*)\}/g)).map((m) => m[1]))
    );
    const custom = names.filter((n) => !BUILTIN_MAGNET_VARS.has(n));
    if (custom.length === 0) {
      onToast("接口地址模板里没有需要定义的自定义 {参数}");
      return;
    }
    const existing = parseMagnetVars(varsText) || definition.detail.magnets.vars || [];
    const byName = new Map(existing.map((v) => [v.name, v]));
    for (const name of custom) {
      if (byName.has(name)) continue;
      if (name === "floor") {
        byName.set(name, { name, source: "random", min: 1, max: 1000 });
        continue;
      }
      if (name === "page") {
        byName.set(name, { name, source: "fixed", value: 1 });
        continue;
      }
      byName.set(name, {
        name,
        source: "detail-html",
        regex: `${escapeRegExp(name)}\\s*=\\s*['"]?([^'";\\s]+)`,
      });
    }
    setVarsText(JSON.stringify(Array.from(byName.values()), null, 2));
    onToast(`已按接口地址生成 ${custom.length} 个参数变量，请测试磁力规则`);
  };

  const handleTestMagnetApi = async () => {
    const target =
      detailUrl.trim() || ((listResult?.items?.[0]?.detailUrl as string | undefined) || "");
    if (!target) {
      onToast("请先在“详情页规则”里填写详情 URL，或先测试列表规则");
      return;
    }
    setBusy(true);
    try {
      const listItem = (listResult?.items?.[0] as Record<string, unknown>) || {};
      const res = await testCustomMagnet(currentDefinition(), target, listItem);
      setMagnetTest(res);
      onToast(res.message);
    } catch (e) {
      onToast(e instanceof Error ? e.message : "接口测试失败");
    } finally {
      setBusy(false);
    }
  };

  const formatRawResponse = (res: MagnetRequestTestResult): string => {
    const isJson = res.mode === "json" || (res.contentType || "").toLowerCase().includes("json");
    if (isJson) {
      try {
        return JSON.stringify(JSON.parse(res.raw), null, 2);
      } catch {
        return res.raw;
      }
    }
    return res.raw;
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
      const issues = await runLint(finalDef);
      const errors = issues.filter((item) => item.level === "error");
      if (editing) {
        await updateCustomSource(editing.id, { name: name.trim(), definition: finalDef });
      } else {
        await createCustomSource({ name: name.trim(), enabled: true, definition: finalDef });
      }
      onToast(
        (editing ? "采集源已更新" : "采集源已创建，可在影片库“立即采集入库”时选择它") +
          (errors.length > 0 ? `；另有 ${errors.length} 条规则错误需要修正` : "")
      );
      onSaved();
    } catch (e) {
      onToast(e instanceof Error ? e.message : "保存失败");
    } finally {
      setBusy(false);
    }
  };

  /** 详情字段规则的一行：列表字段与剧照字段共用同一套编辑器。 */
  const renderDetailRuleRow = (key: string, label: string, multiple?: boolean) => {
    const rule = definition.detail.fields[key] || { ...EMPTY_RULE, multiple: Boolean(multiple) };
    return (
      <div className="rule-row" key={key}>
        <label style={{ fontSize: 12, color: "var(--muted)" }}>
          {label}
          {listConfiguredKeys.has(key) && (
            <span style={{ marginLeft: 4, color: "var(--accent, #4c9aff)" }}>（列表页已配，可留空）</span>
          )}
        </label>
        <input
          placeholder="CSS 选择器，如 .col-md-3.info p"
          title="在整页查找；同级第 2 个相同标签用 :nth-of-type(2)"
          value={rule.selector}
          onChange={(e) => updateDetailField(key, "selector", e.target.value)}
        />
        <input
          list="cs-attr-options"
          placeholder="属性名，如 src / data-src / onmouseover"
          value={rule.attr || ""}
          onChange={(e) => updateDetailField(key, "attr", e.target.value)}
        />
        <input
          placeholder={"如 \\d{4}-\\d{2}-\\d{2}"}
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
        <label
          title="属性值是 base64 编码时勾选，提取后自动解码"
          style={{ fontSize: 11, color: "var(--muted)", display: "flex", gap: 4, alignItems: "center" }}
        >
          <input
            type="checkbox"
            style={{ width: "auto" }}
            checked={rule.decode === "base64"}
            onChange={(e) => updateDetailField(key, "decode", e.target.checked ? "base64" : "")}
          />
          B64
        </label>
      </div>
    );
  };

  // 老规则没有剧照配置时按默认值渲染，避免读 undefined
  const gallery: GalleryConfig = definition.detail.gallery || DEFAULT_GALLERY;

  const stepPills = [
    "1. 网络与频率",
    "2. 基本信息",
    "3. 列表字段",
    "4. 详情字段与磁力",
  ];

  const stepHints = ["代理 / 渲染 / 限速", "站点地址与分页", "详情链接与封面", "字段与磁力"];

  const stepDescriptions = [
    "先配置代理、FlareSolverr、Cookie 与请求间隔。后面的列表和详情测试都会直接使用这里的设置，便于排查规则问题。",
    "填写站点地址和列表页地址，抓取列表 HTML，确认条目选择器能选中每一部影片。",
    "在每一条影片内部提取详情链接、标题、封面等字段，然后点“测试列表规则”。",
    "在详情页提取番号、日期、时长、片商、演员、标签、封面和剧照（可多张），再配置磁力链接来源，并分别测试。页面由 JS 动态生成时可回到第 1 步开启浏览器渲染。",
  ];

  const goPrev = () => setStep((s) => Math.max(0, s - 1));
  const goNext = () => setStep((s) => Math.min(stepPills.length - 1, s + 1));

  return (
    <div className="cs-wizard">
      <aside className="cs-wizard-rail">
        <div className="cs-wizard-rail-head">
          <span className="cs-wizard-kicker">{editing ? "编辑采集源" : "新建采集源"}</span>
          <strong>{name.trim() || "未命名采集源"}</strong>
        </div>
        <ol className="cs-wizard-steps">
          {stepPills.map((label, idx) => (
            <li key={label}>
              <button
                type="button"
                className={`cs-wizard-step ${step === idx ? "active" : ""} ${idx < step ? "done" : ""}`}
                onClick={() => setStep(idx)}
              >
                <span className="cs-wizard-step-index">{idx < step ? "✓" : idx + 1}</span>
                <span className="cs-wizard-step-text">
                  <strong>{label.replace(/^\d+\.\s*/, "")}</strong>
                  <small>{stepHints[idx]}</small>
                </span>
              </button>
            </li>
          ))}
        </ol>
        <button type="button" className="cs-wizard-help" onClick={() => setHelpOpen(true)}>
          选择器 / 正则速查
        </button>
      </aside>

      <section className="cs-wizard-main">
        <header className="cs-wizard-head">
          <span className="cs-wizard-kicker">
            第 {step + 1} / {stepPills.length} 步
          </span>
          <h3>{stepPills[step].replace(/^\d+\.\s*/, "")}</h3>
          <p>{stepDescriptions[step]}</p>
        </header>

        <div className="cs-wizard-titlebar">
          <label htmlFor="cs-source-name">采集源名称</label>
          <input
            id="cs-source-name"
            value={name}
            placeholder="例如：某站无码区"
            onChange={(e) => setName(e.target.value)}
          />
        </div>

        <SelectorHelp open={helpOpen} onClose={() => setHelpOpen(false)} />

        <div className="cs-wizard-body">

      {step === 1 && (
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
              <label>列表分页模板（{"{page}"} 会替换为页码；也可直接粘贴带 page=1 的第一页地址）</label>
              <input
                value={definition.list.urlTemplate}
                placeholder="https://www.example.com/list/page/{page} 或 https://xxx.com/list?page=1"
                onChange={(e) => patch((d) => (d.list.urlTemplate = e.target.value))}
              />
            </div>
            <div className="field">
              <label>列表条目选择器（每部影片的外层容器）</label>
              <input
                value={definition.list.itemSelector}
                placeholder="div.item 或 .movie-card"
                title="CSS 选择器；同级有两个相同标签时用 :nth-of-type(2) 选第 2 个，详见上方说明"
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
          <div className="panel-card" style={{ marginTop: 16 }}>
            <div className="panel-head">
              <h3>文本清洗（可选）</h3>
            </div>
            <p className="muted" style={{ marginTop: 0 }}>
              去掉站点在标题、片商等字段里植入的广告前后缀。普通替换直接填原文（如{" "}
              <code>MyAv番号查询--</code>）；勾选「正则」可写 <code>^MyAv番号查询--</code>
              这类表达式。URL 字段不会被处理。
            </p>
            {(definition.cleanup || []).map((rule, idx) => (
              <div
                key={idx}
                style={{ display: "flex", gap: 6, marginBottom: 6, flexWrap: "wrap", alignItems: "center" }}
              >
                <input
                  placeholder="要匹配的文字或正则"
                  value={rule.pattern}
                  style={{ flex: "2 1 200px" }}
                  onChange={(e) =>
                    patch((d) => {
                      if (!d.cleanup) d.cleanup = [];
                      d.cleanup[idx].pattern = e.target.value;
                    })
                  }
                />
                <input
                  placeholder="替换为（留空=删除）"
                  value={rule.replacement}
                  style={{ flex: "1 1 140px" }}
                  onChange={(e) =>
                    patch((d) => {
                      if (!d.cleanup) d.cleanup = [];
                      d.cleanup[idx].replacement = e.target.value;
                    })
                  }
                />
                <label style={{ fontSize: 12, display: "flex", gap: 4, alignItems: "center" }}>
                  <input
                    type="checkbox"
                    style={{ width: "auto" }}
                    checked={rule.regex}
                    onChange={(e) =>
                      patch((d) => {
                        if (!d.cleanup) d.cleanup = [];
                        d.cleanup[idx].regex = e.target.checked;
                      })
                    }
                  />
                  正则
                </label>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() =>
                    patch((d) => {
                      if (d.cleanup) d.cleanup.splice(idx, 1);
                    })
                  }
                >
                  删除
                </button>
              </div>
            ))}
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() =>
                patch((d) => {
                  if (!d.cleanup) d.cleanup = [];
                  d.cleanup.push({ pattern: "", replacement: "", regex: false });
                })
              }
            >
              添加清洗规则
            </button>
          </div>
          <div className="panel-card" style={{ marginTop: 16 }}>
            <div className="panel-head">
              <h3>番号归一化（可选）</h3>
            </div>
            <p className="muted" style={{ marginTop: 0 }}>
              入库前先按下面的规则改写番号，再统一转成大写。用于把同一部作品的多种写法收敛成一个，
              例如 <code>fc2-ppv-5015048</code> 和 <code>fc2-5015048</code> 是同一部，
              配一条正则就能统一成 <code>FC2-5015048</code>，判重和展示都不会再出现两种。
            </p>
            {(definition.codeNormalize || []).map((rule, idx) => (
              <div
                key={idx}
                style={{ display: "flex", gap: 6, marginBottom: 6, flexWrap: "wrap", alignItems: "center" }}
              >
                <input
                  placeholder="要匹配的文字或正则"
                  value={rule.pattern}
                  style={{ flex: "2 1 200px" }}
                  onChange={(e) =>
                    patch((d) => {
                      if (!d.codeNormalize) d.codeNormalize = [];
                      d.codeNormalize[idx].pattern = e.target.value;
                    })
                  }
                />
                <input
                  placeholder="替换为（留空=删除）"
                  value={rule.replacement}
                  style={{ flex: "1 1 140px" }}
                  onChange={(e) =>
                    patch((d) => {
                      if (!d.codeNormalize) d.codeNormalize = [];
                      d.codeNormalize[idx].replacement = e.target.value;
                    })
                  }
                />
                <label style={{ fontSize: 12, display: "flex", gap: 4, alignItems: "center" }}>
                  <input
                    type="checkbox"
                    style={{ width: "auto" }}
                    checked={rule.regex}
                    onChange={(e) =>
                      patch((d) => {
                        if (!d.codeNormalize) d.codeNormalize = [];
                        d.codeNormalize[idx].regex = e.target.checked;
                      })
                    }
                  />
                  正则
                </label>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() =>
                    patch((d) => {
                      if (d.codeNormalize) d.codeNormalize.splice(idx, 1);
                    })
                  }
                >
                  删除
                </button>
              </div>
            ))}
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() =>
                  patch((d) => {
                    if (!d.codeNormalize) d.codeNormalize = [];
                    d.codeNormalize.push({ pattern: "", replacement: "", regex: false });
                  })
                }
              >
                添加归一化规则
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() =>
                  patch((d) => {
                    if (!d.codeNormalize) d.codeNormalize = [];
                    d.codeNormalize.push({
                      pattern: "\\bFC2[-_ ]?PPV[-_ ]?(\\d+)\\b",
                      replacement: "FC2-$1",
                      regex: true,
                    });
                  })
                }
              >
                + FC2 模板（去掉 PPV）
              </button>
            </div>
          </div>
          {htmlPreview && (
            <div className="preview-box" style={{ marginTop: 10 }}>
              {htmlPreview.slice(0, 6000)}
            </div>
          )}
        </>
      )}

      {step === 2 && (
        <>
          <p className="cs-hint">
            在列表条目内用 CSS 选择器提取字段。属性可选：text（文本）/ href（链接）/ src（图片）/
            title（提示文字）。相对链接会自动按列表页地址补全。
          </p>
          <div className="rule-legend">
            <span>字段</span>
            <span>CSS 选择器</span>
            <span>属性</span>
            <span>正则（可选）</span>
            <span>分组</span>
            <span>B64</span>
          </div>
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
                  title="在当前条目内查找；同级第 2 个相同标签用 :nth-of-type(2)"
                  value={rule.selector}
                  onChange={(e) => updateListField(key, "selector", e.target.value)}
                />
                <input
                  list="cs-attr-options"
                  placeholder="属性名，如 src / data-src / onmouseover"
                  value={rule.attr || ""}
                  onChange={(e) => updateListField(key, "attr", e.target.value)}
                />
                <input
                  placeholder={"如 \\d{4}-\\d{2}-\\d{2}"}
                  value={rule.regex || ""}
                  onChange={(e) => updateListField(key, "regex", e.target.value)}
                />
                <input
                  type="number"
                  min={0}
                  value={rule.group ?? 1}
                  onChange={(e) => updateListField(key, "group", Number(e.target.value) || 0)}
                />
                <label
                  title="属性值是 base64 编码时勾选，提取后自动解码"
                  style={{ fontSize: 11, color: "var(--muted)", display: "flex", gap: 4, alignItems: "center" }}
                >
                  <input
                    type="checkbox"
                    style={{ width: "auto" }}
                    checked={rule.decode === "base64"}
                    onChange={(e) => updateListField(key, "decode", e.target.checked ? "base64" : "")}
                  />
                  B64
                </label>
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

      {step === 3 && (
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
          <p className="muted" style={{ margin: "10px 0 4px", lineHeight: 1.6 }}>
            详情页只填列表页拿不到的字段即可。番号、发行日期、封面等如果列表页已经采集到，
            这里留空会自动沿用列表结果，不必重复配置。
          </p>
          {duplicateDetailKeys.length > 0 && (
            <div className="ok-banner" style={{ marginBottom: 8 }}>
              检测到 {duplicateDetailKeys.length} 个详情字段与列表页完全重复（{duplicateDetailKeys.join("、")}）。
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                style={{ marginLeft: 8 }}
                onClick={() =>
                  patch((d) => {
                    for (const key of duplicateDetailKeys) {
                      delete d.detail.fields[key];
                    }
                  })
                }
              >
                一键清理重复字段
              </button>
            </div>
          )}
          <div className="click-rules">
            <div className="click-rules-head">
              <strong>渲染后自动点击</strong>
              <span>
                打开详情页后按顺序执行这些点击，全部执行完才取最终 DOM，
                再用它跑下面的字段规则（与剧照无关，剧照也用这份 DOM）。
              </span>
            </div>
            {(definition.detail.clicks || []).length === 0 && (
              <p className="gallery-config-hint" style={{ margin: "0 0 6px" }}>
                不需要点击就留空。要点「查看剧照」「展开简介」之类才出现内容时，在这里加规则；
                需要连点几次（先展开再切标签）就加多条。
              </p>
            )}
            {(definition.detail.clicks || []).map((step, idx) => (
              <div className="click-step" key={idx}>
                <span className="click-step-index">{idx + 1}</span>
                <input
                  placeholder="按钮选择器，如 a.btn-gallery"
                  value={step.selector}
                  onChange={(e) =>
                    patchClicks((steps) => {
                      steps[idx] = { ...steps[idx], selector: e.target.value };
                      return steps;
                    })
                  }
                />
                <label className="click-step-num">
                  等待
                  <input
                    type="number"
                    min={200}
                    max={20000}
                    step={100}
                    value={step.waitMs}
                    onChange={(e) =>
                      patchClicks((steps) => {
                        steps[idx] = { ...steps[idx], waitMs: Number(e.target.value) || 800 };
                        return steps;
                      })
                    }
                  />
                  ms
                </label>
                <label className="click-step-num">
                  休眠
                  <input
                    type="number"
                    min={0}
                    max={20000}
                    step={100}
                    value={step.sleepMs}
                    onChange={(e) =>
                      patchClicks((steps) => {
                        steps[idx] = { ...steps[idx], sleepMs: Number(e.target.value) || 0 };
                        return steps;
                      })
                    }
                  />
                  ms
                </label>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => patchClicks((steps) => steps.filter((_, i) => i !== idx))}
                >
                  删除
                </button>
              </div>
            ))}
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              style={{ marginTop: 6 }}
              onClick={() =>
                patchClicks((steps) => [...steps, { selector: "", waitMs: 800, sleepMs: 0 }])
              }
            >
              + 添加点击规则
            </button>
          </div>
          <div className="click-rules">
            <div className="click-rules-head">
              <strong>JS 预处理（可选）</strong>
              <span>
                浏览器渲染（含上面的点击）完成后先执行这段 JS 改写 DOM，
                执行完再取最终 HTML 跑下面的字段与磁力规则。
                直接写语句即可，支持 await；需要 Playwright 渲染，脚本报错会直接提示原因。
                点击可能不存在的元素时必须写 <code>querySelector(...)?.click()</code>，不要直接调用 <code>.click()</code>。
              </span>
            </div>
            <textarea
              className="js-preprocess-input"
              rows={6}
              spellCheck={false}
              placeholder={
                "// 例：删掉干扰节点、把内容重新挂到选择器能命中的结构里\n" +
                "await new Promise((r) => setTimeout(r, 800));\n" +
                "document.querySelector('.show-more')?.click();\n" +
                "document.querySelectorAll('.ad, .popup').forEach((el) => el.remove());"
              }
              value={definition.detail.script || ""}
              onChange={(e) => patch((d) => (d.detail.script = e.target.value))}
            />
            <p className="gallery-config-hint" style={{ margin: "6px 0 0" }}>
              执行顺序：打开详情页 → 等待渲染 → 点击规则 → JS 预处理 → 取最终 DOM → 字段/磁力规则。
            </p>
          </div>
          <div className="rule-legend">
            <span>字段</span>
            <span>CSS 选择器</span>
            <span>属性</span>
            <span>正则（可选）</span>
            <span>多条</span>
            <span>B64</span>
          </div>
          {DETAIL_FIELD_LABELS.filter(({ key }) => key !== "galleryUrls").map(({ key, label, multiple }) =>
            renderDetailRuleRow(key, label, multiple)
          )}
          <div style={{ display: "flex", gap: 8, marginTop: 10, flexWrap: "wrap", alignItems: "center" }}>
            <button type="button" className="btn btn-primary btn-sm" disabled={busy} onClick={handleTestDetail}>
              测试详情规则
            </button>
            <span className="muted" style={{ fontSize: 12 }}>
              一次跑完：渲染 → 点击 → 取最终 DOM → 各字段选择器
            </span>
          </div>
          <div className="detail-test-output">
          {detailResult && (
            <div>
              <div className={detailResult.ok ? "ok-banner" : "error-banner"} style={{ marginBottom: 8 }}>
                {detailResult.message}
                {detailResult.missingFields && detailResult.missingFields.length > 0
                  ? `（未命中字段：${detailResult.missingFields.join("、")}）`
                  : ""}
              </div>
              {(() => {
                const fields = (detailResult.fields || {}) as Record<string, unknown>;
                const cover = typeof fields.coverUrl === "string" ? fields.coverUrl : "";
                const gallery = Array.isArray(fields.galleryUrls)
                  ? (fields.galleryUrls as string[])
                  : [];
                const rest = Object.entries(fields).filter(
                  ([key]) => key !== "coverUrl" && key !== "galleryUrls"
                );
                return (
                  <>
                    {cover && (
                      <div className="field-media">
                        <span className="field-media-label">封面</span>
                        <a href={cover} target="_blank" rel="noreferrer" title={cover}>
                          <img src={cover} alt="封面" referrerPolicy="no-referrer" />
                        </a>
                      </div>
                    )}
                    {gallery.length > 0 && (
                      <div style={{ marginBottom: 10 }}>
                        <span className="field-media-label">剧照（{gallery.length} 张，全部列出）</span>
                        <div className="gallery-thumbs" style={{ maxHeight: 420 }}>
                          {gallery.map((url, i) => (
                            <a key={`${url}-${i}`} href={url} target="_blank" rel="noreferrer" title={url}>
                              <img src={url} alt={`剧照 ${i + 1}`} loading="lazy" referrerPolicy="no-referrer" />
                            </a>
                          ))}
                        </div>
                      </div>
                    )}
                    <div className="field-result-list">
                      {rest.map(([key, value]) => (
                        <div className="field-result-row" key={key}>
                          <span className="field-result-key">{key}</span>
                          <span className="field-result-value">
                            {Array.isArray(value) ? value.join(" / ") : String(value ?? "")}
                          </span>
                        </div>
                      ))}
                    </div>
                  </>
                );
              })()}
            </div>
          )}
          {htmlPreview && (
            <div className="html-preview">
              <div className="html-preview-head">
                <strong>抓取到的 HTML</strong>
                <div className="html-preview-tabs">
                  <button
                    type="button"
                    className={`scrape-log-filter-btn ${htmlPreviewMode === "render" ? "active" : ""}`}
                    onClick={() => setHtmlPreviewMode("render")}
                  >
                    渲染预览
                  </button>
                  <button
                    type="button"
                    className={`scrape-log-filter-btn ${htmlPreviewMode === "source" ? "active" : ""}`}
                    onClick={() => setHtmlPreviewMode("source")}
                  >
                    源码
                  </button>
                </div>
              </div>
              {htmlPreviewMode === "render" ? (
                <iframe
                  className="html-preview-frame"
                  title="抓取 HTML 渲染预览"
                  sandbox="allow-same-origin"
                  srcDoc={buildPreviewDoc(htmlPreview, htmlPreviewUrl)}
                />
              ) : (
                <div className="preview-box" style={{ maxHeight: 420, overflow: "auto" }}>
                  {htmlPreview.slice(0, 20000)}
                </div>
              )}
              <p className="gallery-config-hint">
                渲染预览不执行脚本，只用来在浏览器里审查静态结构（F12 选中元素即可复制选择器）。
              </p>
            </div>
          )}
          </div>
        </>
      )}

      {step === 3 && (
        <>
          <hr style={{ border: "none", borderTop: "1px dashed var(--border)", margin: "18px 0" }} />
          <h4 style={{ margin: "0 0 10px" }}>磁力链接从哪里获取</h4>
          <div className="magnet-help">
            <h5>磁力获取方式怎么选？</h5>
            <ul>
              <li>
                <b>详情页 HTML</b>：磁力链接直接写在详情页里，用选择器从当前页面抓。
              </li>
              <li>
                <b>AJAX HTML 片段</b>：详情页加载后再请求一个接口，接口返回一段 HTML
                表格（常见；需要填接口地址和参数）。
              </li>
              <li>
                <b>JSON 数据</b>：接口直接返回 JSON，用字段路径取磁力（如{" "}
                <code>data.list[0].magnet</code>）。
              </li>
              <li>
                <b>磁力被编码或藏在属性里</b>：选择器选到元素后，把「取值属性」改成{" "}
                <code>onclick</code> / <code>data-*</code>，用「正则截取」取出值；若值是 base64
                编码的，勾选「Base64 解码」即可还原成磁力链接。
              </li>
            </ul>

            <h5>接口地址里的参数从哪里来？</h5>
            <p>
              接口地址里用花括号写参数，例如{" "}
              <code>.../ajax.php?gid={"{"}gid{"}"}&amp;uc={"{"}uc{"}"}&amp;floor={"{"}floor{"}"}</code>
              ，然后在“接口参数变量”里为每个参数指定来源：
            </p>
            <table className="magnet-vars-table">
              <thead>
                <tr>
                  <th>source</th>
                  <th>含义</th>
                  <th>示例</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>
                    <code>detail-html</code>
                  </td>
                  <td>用正则从详情 HTML 里截取</td>
                  <td>
                    name=gid，regex=<code>gid\s*=\s*(\d+)</code>
                  </td>
                </tr>
                <tr>
                  <td>
                    <code>detail-field</code>
                  </td>
                  <td>引用已配置的详情字段</td>
                  <td>field=coverUrl</td>
                </tr>
                <tr>
                  <td>
                    <code>list-field</code>
                  </td>
                  <td>引用列表条目的字段</td>
                  <td>field=code</td>
                </tr>
                <tr>
                  <td>
                    <code>fixed</code>
                  </td>
                  <td>固定值</td>
                  <td>value=1</td>
                </tr>
                <tr>
                  <td>
                    <code>random</code>
                  </td>
                  <td>随机整数</td>
                  <td>min=1, max=1000</td>
                </tr>
                <tr>
                  <td>
                    <code>now</code>
                  </td>
                  <td>当前日期/时间</td>
                  <td>value=%Y-%m-%d</td>
                </tr>
              </tbody>
            </table>

            <p>
              内置变量可直接在地址里使用，不用定义：
              <code>{"{detailUrl}"}</code> 详情页地址、<code>{"{externalId}"}</code> 标识、
              <code>{"{code}"}</code> 番号、<code>{"{title}"}</code> 标题、
              <code>{"{baseUrl}"}</code> 站点根地址。
            </p>
            <p className="help-warn">
              怎么知道接口有哪些参数？打开详情页源码，搜索接口名或参数名（如 gid、img、uc），
              它们通常写在 <code>var gid = 12561856971;</code>、<code>data-id="..."</code>{" "}
              或某个链接的 href 里。
            </p>

            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", margin: "8px 0" }}>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={busy}
                onClick={handleScanDetailParams}
              >
                抓取详情页并扫描参数
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={handleGenerateVars}
              >
                按接口地址生成变量
              </button>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={busy}
                onClick={handleTestMagnetApi}
              >
                测试接口并查看原始返回
              </button>
            </div>

            {detectedVars.length > 0 && (
              <div className="detected-vars">
                <span style={{ fontSize: 12, color: "var(--muted)" }}>在详情 HTML 中发现：</span>
                {detectedVars.map((item) => (
                  <span className="param-chip" key={item.name} title={item.value}>
                    {item.name} = {item.value.length > 32 ? `${item.value.slice(0, 32)}…` : item.value}
                  </span>
                ))}
              </div>
            )}
            {htmlPreview && (
              <details style={{ marginTop: 8 }}>
                <summary style={{ cursor: "pointer", fontSize: 12, color: "var(--primary)" }}>
                  查看最近抓取的 HTML（便于搜索参数）
                </summary>
                <div className="preview-box" style={{ marginTop: 6 }}>
                  {htmlPreview.slice(0, 20000)}
                </div>
              </details>
            )}

            {magnetTest && (
              <div className={`api-test ${magnetTest.ok ? "api-test-ok" : "api-test-err"}`}>
                <div className="api-test-head">
                  <span className={magnetTest.ok ? "api-badge-ok" : "api-badge-err"}>
                    {magnetTest.ok ? "已命中" : "未命中"}
                  </span>
                  <span>HTTP {magnetTest.statusCode || "-"}</span>
                  <span>{magnetTest.contentType || "未知类型"}</span>
                  <span>磁力 {magnetTest.magnetCount} 条</span>
                </div>
                <p className="api-test-msg">{magnetTest.message}</p>
                {magnetTest.sentUrl && (
                  <p className="api-test-url">
                    请求地址：<code>{magnetTest.sentUrl}</code>
                  </p>
                )}
                {Object.keys(magnetTest.variables || {}).length > 0 && (
                  <div className="detected-vars">
                    <span style={{ fontSize: 12, color: "var(--muted)" }}>参数取值：</span>
                    {Object.entries(magnetTest.variables).map(([key, value]) => (
                      <span className="param-chip" key={key} title={value}>
                        {key} = {value.length > 40 ? `${value.slice(0, 40)}…` : value}
                      </span>
                    ))}
                  </div>
                )}
                {magnetTest.magnets.length > 0 && (
                  <ul className="api-test-magnets">
                    {magnetTest.magnets.slice(0, 5).map((mag, idx) => (
                      <li key={idx}>
                        <span>{String(mag.name || mag.uri || "").slice(0, 70)}</span>
                        {mag.sizeText ? <em>{String(mag.sizeText)}</em> : null}
                      </li>
                    ))}
                  </ul>
                )}
                <details open>
                  <summary style={{ cursor: "pointer", fontSize: 12, color: "var(--primary)" }}>
                    接口原始返回（
                    {magnetTest.rawTruncated ? "已截断，仅显示前 20000 字符" : "完整"}
                    ）
                  </summary>
                  <pre className="api-raw">{formatRawResponse(magnetTest) || "（空）"}</pre>
                </details>
              </div>
            )}
          </div>

          <div className="gallery-config">
            <div className="gallery-config-head">
              <strong>详情剧照</strong>
              <span>
                剧照的选择器/属性就在上面那条「剧照规则」里配（留空会用内置默认选择器）；
                点了按钮才出现的用「渲染后自动点击」，独立接口返回的用「剧照接口」。
                剧照用的就是详情页「测试详情规则」跑出来的最终 DOM，不用单独测。
              </span>
            </div>
            <div className="rule-legend">
              <span>剧照规则</span>
              <span>CSS 选择器</span>
              <span>属性</span>
              <span>正则（可选）</span>
              <span>多条</span>
              <span>B64</span>
            </div>
            {renderDetailRuleRow("galleryUrls", "详情剧照（多张）", true)}
            <p className="gallery-config-hint" style={{ margin: "2px 0 10px" }}>
              这条规则同时用于详情页和剧照接口返回的 HTML；选择器留空时用内置默认
              （类似 <code>#sample-waterfall a</code>、<code>.sample-box a</code> 的缩略图容器），属性默认取 <code>href</code>。
            </p>
            <div className="form-grid">
              <div className="field">
                <label>剧照获取方式</label>
                <select
                  value={gallery.mode}
                  onChange={(e) =>
                    patch((d) => {
                      d.detail.gallery = {
                        ...(d.detail.gallery || { ...DEFAULT_GALLERY }),
                        mode: e.target.value as GalleryConfig["mode"],
                      };
                    })
                  }
                >
                  <option value="auto">自动兜底（推荐，依次试下面三种）</option>
                  <option value="html">只从详情页 HTML 取（页面里本来就有剧照地址）</option>
                  <option value="ajax-html">剧照接口返回 HTML 片段</option>
                  <option value="json">剧照接口返回 JSON</option>
                </select>
                <p className="gallery-config-hint" style={{ margin: "6px 0 0" }}>
                  {GALLERY_MODE_HINTS[gallery.mode]}
                </p>
              </div>
              <div className="field">
                <label>script 兜底正则（留空用内置默认）</label>
                <input
                  value={gallery.scriptRegex}
                  placeholder="留空即可，自动找形如 /p/1.jpg 的地址"
                  onChange={(e) =>
                    patch((d) => {
                      d.detail.gallery = {
                        ...(d.detail.gallery || { ...DEFAULT_GALLERY }),
                        scriptRegex: e.target.value,
                      };
                    })
                  }
                />
              </div>
              {gallery.mode !== "html" && (
                <div className="field">
                  <label>剧照接口地址模板</label>
                  <input
                    value={gallery.request.urlTemplate}
                    placeholder="https://www.example.com/ajax.php?act=gallery&id={externalId}"
                    onChange={(e) =>
                      patch((d) => {
                        const current = d.detail.gallery || { ...DEFAULT_GALLERY };
                        d.detail.gallery = {
                          ...current,
                          request: { ...current.request, urlTemplate: e.target.value },
                        };
                      })
                    }
                  />
                </div>
              )}
              {gallery.mode === "json" && (
                <>
                  <div className="field">
                    <label>图片数组路径</label>
                    <input
                      value={gallery.itemsPath}
                      placeholder="data.photos"
                      onChange={(e) =>
                        patch((d) => {
                          d.detail.gallery = {
                            ...(d.detail.gallery || { ...DEFAULT_GALLERY }),
                            itemsPath: e.target.value,
                          };
                        })
                      }
                    />
                  </div>
                  <div className="field">
                    <label>单张图片字段</label>
                    <input
                      value={gallery.imagePath}
                      placeholder="url"
                      onChange={(e) =>
                        patch((d) => {
                          d.detail.gallery = {
                            ...(d.detail.gallery || { ...DEFAULT_GALLERY }),
                            imagePath: e.target.value,
                          };
                        })
                      }
                    />
                  </div>
                </>
              )}
            </div>
            <p className="gallery-config-hint">
              接口地址里的 {`{变量}`} 会自动复用下方「磁力参数变量」（如 gid、uc），
              也可以用 {`{externalId}`}、{`{code}`}、{`{detailUrl}`} 这些内置占位符。
              填了「渲染后自动点击」时，详情页会强制走 Playwright 渲染（点完再取 DOM），
              FlareSolverr 不支持点击，所以服务端需要装好 Playwright。
            </p>
          </div>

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
                  <label>取值属性（默认 href）</label>
                  <input
                    placeholder="href / onclick / data-clipboard-text"
                    value={definition.detail.magnets.magnetAttr ?? "href"}
                    onChange={(e) => patch((d) => (d.detail.magnets.magnetAttr = e.target.value))}
                  />
                </div>
                <div className="field">
                  <label>正则截取（可选）</label>
                  <input
                    placeholder="copyToClipboard\\('([^']+)'\\)"
                    value={definition.detail.magnets.magnetRegex ?? ""}
                    onChange={(e) => patch((d) => (d.detail.magnets.magnetRegex = e.target.value))}
                  />
                </div>
                <label style={{ display: "flex", gap: 8, alignItems: "center", color: "var(--text)" }}>
                  <input
                    type="checkbox"
                    style={{ width: "auto" }}
                    checked={definition.detail.magnets.magnetDecode === "base64"}
                    onChange={(e) =>
                      patch((d) => (d.detail.magnets.magnetDecode = e.target.checked ? "base64" : ""))
                    }
                  />
                  提取后再做 Base64 解码（如 onclick="copyToClipboard('...')" 里的编码值）
                </label>
                <div className="field">
                  <label>附加磁力规则（可选，与上面的规则一起按顺序尝试）</label>
                  {(definition.detail.magnets.rules || []).map((rule, idx) => (
                    <div
                      key={idx}
                      style={{ display: "flex", gap: 6, marginBottom: 6, flexWrap: "wrap", alignItems: "center" }}
                    >
                      <input
                        placeholder="选择器，如 button.SkuButton"
                        value={rule.selector}
                        style={{ flex: "2 1 170px" }}
                        onChange={(e) =>
                          patch((d) => {
                            d.detail.magnets.rules![idx].selector = e.target.value;
                          })
                        }
                      />
                      <input
                        placeholder="属性"
                        value={rule.attr}
                        style={{ flex: "1 1 80px" }}
                        onChange={(e) =>
                          patch((d) => {
                            d.detail.magnets.rules![idx].attr = e.target.value;
                          })
                        }
                      />
                      <input
                        placeholder="正则（可选）"
                        value={rule.regex}
                        style={{ flex: "2 1 150px" }}
                        onChange={(e) =>
                          patch((d) => {
                            d.detail.magnets.rules![idx].regex = e.target.value;
                          })
                        }
                      />
                      <label style={{ fontSize: 12, display: "flex", gap: 4, alignItems: "center" }}>
                        <input
                          type="checkbox"
                          style={{ width: "auto" }}
                          checked={rule.decode === "base64"}
                          onChange={(e) =>
                            patch((d) => {
                              d.detail.magnets.rules![idx].decode = e.target.checked ? "base64" : "";
                            })
                          }
                        />
                        B64
                      </label>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() =>
                          patch((d) => {
                            d.detail.magnets.rules!.splice(idx, 1);
                          })
                        }
                      >
                        删除
                      </button>
                    </div>
                  ))}
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() =>
                      patch((d) => {
                        if (!d.detail.magnets.rules) d.detail.magnets.rules = [];
                        d.detail.magnets.rules.push({
                          selector: "",
                          attr: "href",
                          regex: "",
                          decode: "",
                        });
                      })
                    }
                  >
                    添加规则
                  </button>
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
        </>
      )}

      <datalist id="cs-attr-options">
        <option value="text" />
        <option value="href" />
        <option value="src" />
        <option value="srcset" />
        <option value="data-src" />
        <option value="data-original" />
        <option value="title" />
        <option value="onmouseover" />
        <option value="onclick" />
      </datalist>

      {step === 0 && (
        <>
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
              <div className="field" style={{ marginTop: 4 }}>
                <label>封面 / 剧照下载通道</label>
                <select
                  value={definition.network.mediaProxyMode || "auto"}
                  onChange={(e) =>
                    patch(
                      (d) =>
                        (d.network.mediaProxyMode = e.target.value as "auto" | "direct" | "proxy")
                    )
                  }
                >
                  <option value="auto">跟随站点（站点走代理则图片先用代理，否则先直连）</option>
                  <option value="direct">始终直连（图床在国内、可直连时选它）</option>
                  <option value="proxy">始终走代理（图床被墙、直连超时时选它）</option>
                </select>
                <p className="muted" style={{ margin: "6px 0 0", fontSize: 12, lineHeight: 1.6 }}>
                  按上面的设置先尝试首选通道，连不上会自动换另一条通道再试一次，所以不必担心选错；
                  最终仍失败时，日志会写明每个通道的耗时与错误类型，例如
                  「图片下载失败 channel=直连 elapsed=8.0s error=ConnectTimeout」，
                  并附带本机解析到的 IP，可据此判断是代理没通还是 DNS 被污染。
                </p>
              </div>
              <label style={{ display: "flex", gap: 8, alignItems: "center", color: "var(--text)" }}>
                <input
                  type="checkbox"
                  style={{ width: "auto" }}
                  checked={definition.network.useFlareSolverr}
                  onChange={(e) => patch((d) => (d.network.useFlareSolverr = e.target.checked))}
                />
                命中 Cloudflare 时使用 FlareSolverr 过墙
              </label>
              <label style={{ display: "flex", gap: 8, alignItems: "center", color: "var(--text)" }}>
                <input
                  type="checkbox"
                  style={{ width: "auto" }}
                  checked={definition.network.forceRender === true}
                  onChange={(e) => patch((d) => (d.network.forceRender = e.target.checked))}
                />
                始终用浏览器渲染页面（JS 动态输出 / SPA 站点）
              </label>
              <div className="field" style={{ marginTop: 4 }}>
                <label>渲染引擎</label>
                <select
                  value={definition.network.renderEngine || "auto"}
                  onChange={(e) =>
                    patch(
                      (d) =>
                        (d.network.renderEngine = e.target.value as
                          | "auto"
                          | "flaresolverr"
                          | "playwright")
                    )
                  }
                >
                  <option value="auto">自动（Playwright 优先，失败退回 FlareSolverr）</option>
                  <option value="playwright">Playwright（服务端进程内 Chromium）</option>
                  <option value="flaresolverr">FlareSolverr（外部求解服务）</option>
                </select>
              </div>
              <p style={{ fontSize: 12, color: "var(--muted)", margin: 0 }}>
                自动模式会两种引擎都尝试，日志里会标明实际使用的那一种。FlareSolverr 需在
                「设置 → 网络」填写求解地址；Playwright 需在服务端执行
                {" "}
                <code>pip install playwright &amp;&amp; playwright install chromium</code>。
              </p>
            </div>
            <div className="field">
              <label>Cookie 覆盖（通常留空，由「设置 → 网络 → 站点 Cookie 管理器」自动匹配）</label>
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

        </div>

        {lintIssues.length > 0 && (
          <div className="cs-lint">
            <div className="cs-lint-head">
              <strong>规则自检发现 {lintIssues.length} 处需要确认</strong>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setLintIssues([])}
              >
                忽略
              </button>
            </div>
            <ul className="cs-lint-list">
              {lintIssues.map((item, idx) => (
                <li key={`${item.field}-${idx}`} className={`cs-lint-item ${item.level}`}>
                  <span className="cs-lint-level">{item.level === "error" ? "错误" : "提醒"}</span>
                  <div>
                    <code>{item.field}</code>
                    <p>{item.message}</p>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        )}

        <footer className="cs-wizard-footer">
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={step === 0}
            onClick={goPrev}
          >
            上一步
          </button>
          <div className="cs-wizard-footer-actions">
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              disabled={step === stepPills.length - 1}
              onClick={goNext}
            >
              下一步
            </button>
            <button type="button" className="btn btn-primary" disabled={busy} onClick={handleSave}>
              {editing ? "保存修改" : "保存并启用"}
            </button>
          </div>
        </footer>
      </section>
    </div>
  );
}
