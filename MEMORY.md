# AVSpider 项目记忆与开发上下文

> 最后更新：2026-12-06

## 1. 用户偏好与环境约定
- **交互语言**：所有问题、说明与文档均使用中文。
- **本机环境（Windows）**：
  - Python 虚拟环境：`server/.venv/`（Python 3.13.13），Miniconda 位于 `C:\Users\kid\miniconda3`。
  - Node.js：`v24.9.0`（用于构建 `web/` 前端）。
  - 本地代理：`http://127.0.0.1:7890`。
  - **禁止在本机安装 Docker**；容器镜像通过 `Dockerfile` / `docker-compose.yml` 在 NAS 构建，或通过 GitHub Actions 云端构建。
  - 本机无 macOS / Xcode 与 Android SDK，移动端代码在本地维护，通过 GitHub Actions 云端编译。

## 2. 技术选型与最新功能实现
- **统一后端（Core Server）**：`server/`（Python FastAPI + SQLite）
  - 鉴权：PBKDF2-HMAC-SHA256 密码哈希 + HMAC-SHA256 Token + `sessions` 表吊销校验。
  - 敏感配置隔离：代理凭证、CF Cookie、下载器密码、`X-API-Key` 在响应客户端时自动脱敏（`server/app/security.py`）。
  - 网络连通性测试：`POST /api/settings/network/test-proxy` 与 `POST /api/settings/network/test-flaresolverr`。
  - 影片结构化字段：`code`（番号）、`release_date`（日期）、`duration`（时长）、`studio`（片商）、`rating` / `rating_score`（评分）、`actors`（演员）、`viewed_at`（已查看标识，打开详情自动标记，支持 `viewed=viewed|unviewed` 筛选）；列表与详情保留原始链接 `detailUrl`，不再展示本地 HTML 快照。
  - 磁力推荐标识：`MovieDetailOut.magnets` 自动计算并标记 `isRecommended: true`（对应“一键推送最优磁力”选中的磁力，按 `size_bytes DESC, id ASC`）。
  - 每日定时自动采集：`server/app/services/scheduler_service.py` 按设定时间每天自动采集，默认跳过已入库影片（`skipExisting=true`）。
- **内置插件体系**：
  - 采集插件（`server/plugins/scrapers/`）：
    - `javdb`：默认采集 `/tags/uncensored?c10=1` 前 `5` 页，解析 `<nav class="panel movie-panel-info">`（番号/日期/时长/片商/评分/类别/演员）及 `#magnets-content .item` 全部磁力链接，支持跳过已入库影片。
    - `site_example`、`generic_html`。
  - 下载插件（`server/plugins/downloaders/`）：
    - `xunlei_nas`：默认启用，对接 `POST /api/v1/downloads`（`X-API-Key` + `{"source": "..."}`），推送前查询 `GET /api/v1/downloads` 做 InfoHash 查重。
    - `mock_downloader`、`qbittorrent`、`aria2`。
  - 表单化配置：所有主要插件 `manifest.json` 均提供 `configSchema`，Web 控制台直接渲染可视化表单。
- **电脑浏览器端**：`web/`（React + TypeScript + Vite，构建产物在 `web/dist/`）+ 油猴脚本 `web/userscript/avspider-helper.user.js`。
- **移动端原生工程**：
  - iOS：`clients/ios/`（SwiftUI 深色影库风格重构，卡片展示番号/片名/评分/演员/磁力数量/已看标识，支持卡片直接选链下载；详情页支持 Hero 封面、番号点击复制、`FlowLayout` 演员与类别标签、原网页跳转及默认最优磁力高亮）。
  - Android：`clients/android/`（Kotlin + Jetpack Compose，同步更新元数据展示、已看筛选、原始网页跳转及最优磁力标识）。

## 3. 仓库、凭证与 Git 推送规则
- **GitHub 远程仓库**：`git@github.com:yaobin-kid/xx-spider.git`（主分支 `main`）。
- **SSH 推送方式**：本机需走 443 端口与本地代理隧道：
  ```powershell
  $env:GIT_SSH_COMMAND = 'ssh -p 443 -o HostName=ssh.github.com -o ProxyCommand="/mingw64/bin/connect.exe -H 127.0.0.1:7890 %h %p"'
  git push origin main
  ```
- **敏感凭证存放**：个人 JavDB Cookie（`AVSPIDER_JAVDB_COOKIE`）、代理（`AVSPIDER_PROXY_URL`）、迅雷 API（`AVSPIDER_XL_ENDPOINT` / `AVSPIDER_XL_API_KEY`）仅保存在被 `.gitignore` 忽略的本地 `.env` 文件中。

## 4. 常用本地命令
- **运行全部测试**：`.\server\.venv\Scripts\pytest.exe -v server\tests\`
- **启动服务端**：`.\server\.venv\Scripts\uvicorn.exe server.app.main:app --host 0.0.0.0 --port 8000`
- **构建 Web 前端**：`cd web; npm run build`
