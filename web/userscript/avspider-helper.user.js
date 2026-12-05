// ==UserScript==
// @name         AVSpider 外部网页一键采集推送助手
// @namespace    https://github.com/avspider/userscript
// @version      2.0.0
// @description  在任意网页提取封面、片名、磁力链接与完整详情页HTML，一键推送至 AVSpider 私有服务端
// @match        *://*/*
// @grant        GM_xmlhttpRequest
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_registerMenuCommand
// ==/UserScript==

(function () {
  "use strict";

  const getCfg = () => ({
    serverUrl: GM_getValue("avspider_server_url", "http://127.0.0.1:8000").replace(/\/+$/, ""),
    token: GM_getValue("avspider_token", ""),
  });

  GM_registerMenuCommand("配置 AVSpider 服务端与 Token", () => {
    const cur = getCfg();
    const url = prompt("请输入 AVSpider 服务端地址 (例如 http://192.168.1.10:8000):", cur.serverUrl);
    if (url !== null) GM_setValue("avspider_server_url", url.trim());
    const token = prompt("请输入 Bearer Token (登录后从控制台复制或通过 API 获取):", cur.token);
    if (token !== null) GM_setValue("avspider_token", token.trim());
  });

  function extractPagePayload(pushDownload) {
    const magnets = [];
    const seen = new Set();
    document.querySelectorAll('a[href^="magnet:"]').forEach((a) => {
      const uri = (a.getAttribute("href") || "").trim();
      if (uri && !seen.has(uri)) {
        seen.add(uri);
        magnets.push({ uri, name: (a.textContent || "").trim(), sizeText: "", sizeBytes: 0 });
      }
    });

    const ogImage = document.querySelector('meta[property="og:image"]')?.getAttribute("content") || "";
    const firstImg = document.querySelector("img")?.getAttribute("src") || "";
    const coverUrl = ogImage || (firstImg ? new URL(firstImg, location.href).href : "");
    const title = (
      document.querySelector('meta[property="og:title"]')?.getAttribute("content") ||
      document.title ||
      location.href
    ).trim();

    return {
      sourceId: "browser_ingest",
      externalId: btoa(unescape(encodeURIComponent(location.pathname))).replace(/[^A-Za-z0-9]/g, "").slice(0, 32) || String(Date.now()),
      title,
      detailUrl: location.href,
      detailHtml: "<!DOCTYPE html>\n" + document.documentElement.outerHTML,
      coverUrl,
      coverReferer: location.href,
      tags: ["浏览器推送"],
      magnets,
      pushDownload,
    };
  }

  function pushToServer(pushDownload) {
    const { serverUrl, token } = getCfg();
    if (!token) {
      alert("请先在油猴菜单中配置 AVSpider 服务端地址与 Token");
      return;
    }
    const payload = extractPagePayload(pushDownload);
    GM_xmlhttpRequest({
      method: "POST",
      url: `${serverUrl}/api/movies/ingest`,
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      data: JSON.stringify(payload),
      onload: (res) => {
        if (res.status >= 200 && res.status < 300) {
          alert(`推送成功！电影 ID: ${JSON.parse(res.responseText).movieId}`);
        } else {
          alert(`推送失败 (${res.status}): ${res.responseText}`);
        }
      },
      onerror: () => alert("无法连接 AVSpider 服务端"),
    });
  }

  GM_registerMenuCommand("采集当前页面并保存至 AVSpider", () => pushToServer(false));
  GM_registerMenuCommand("采集当前页面并一键推送下载", () => pushToServer(true));
})();
