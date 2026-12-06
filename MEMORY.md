# AVSpider 项目记忆与开发上下文

> 最后更新：2026-12-06

## 1. 用户偏好与环境约定
- **交互语言**：所有问题、说明与文档均使用中文。
- **本机环境（Windows）**：
  - Python 虚拟环境：`server/.venv/`（Python 3.13.13），Miniconda 位于 `C:\Users\kid\miniconda3`。
  - Node.js：`v24.9.0`（用于构建 `web/` 前端）。
  - 本地代理：`http://127.0.0.1:7890`。
  - **禁止在本机安装 Docker**；容器镜像通过 `Dockerfile` / `docker-compose.yml` 在 NAS 构建，或通过 GitHub Actions 云端构建。
  - 本机无 macOS / Xcode 与 Android SDK，移动端工程代码在本地维护，iOS 安装包通过 GitHub Actions `macos-latest` 云端编译。

## 2. 技术选型与项目结构
- **统一后端（Core Server）**：`server/`（Python FastAPI + SQLite）
  - 鉴权：PBKDF2-HMAC-SHA256 密码哈希 + HMAC-SHA256 Token + `sessions` 表吊销校验（除 `/api/auth/login` 与 `/api/health` 外全接口强制 `401` 门禁）。
  - 敏感配置隔离：代理凭证、CF Cookie、下载器密码在响应客户端时自动脱敏（`server/app/security.py`），不下发真实密钥。
  - 本地存储：SQLite（`data/db/avspider.db`）、封面（`data/covers/{source_id}/{YYYY}/{MM}/`）、详情页 HTML 快照（`data/details/{source_id}/{YYYY}/{MM}/`）。
- **内置插件体系**：
  - 采集插件（`server/plugins/scrapers/`）：
    - `javdb`：默认启用，采集 `https://javdb.com/tags?c10=1`（按 `.movie-list .item` / `div.item` 解析列表，并发进入详情页抓取 `.panel-block .value a[href*='/tags']` 标签与 `#magnets-content .item` 全部磁力链接）。
    - `site_example`：内置示例/联调插件。
    - `generic_html`：可配置 CSS 选择器的通用 HTML 采集插件。
  - 下载插件（`server/plugins/downloaders/`）：
    - `mock_downloader`（默认启用，用于本地联调防重）、`qbittorrent`、`aria2`。
  - 插件开发文档：`docs/插件开发指南-采集插件.md`、`docs/插件对接指南-下载插件.md`。
- **电脑浏览器端**：`web/`（React + TypeScript + Vite，构建产物在 `web/dist/` 由 FastAPI 直接托管）+ 油猴脚本 `web/userscript/avspider-helper.user.js`。
- **移动端原生工程**：
  - Android：`clients/android/`（Kotlin + Jetpack Compose + EncryptedSharedPreferences / Keystore）。
  - iOS：`clients/ios/`（SwiftUI + Keychain + WKWebView + `project.yml` XcodeGen）。

## 3. 仓库、凭证与 Git 推送规则
- **GitHub 远程仓库**：`git@github.com:yaobin-kid/xx-spider.git`（主分支 `main`）。
- **SSH 推送方式**：本机 22 端口直连 GitHub 超时，推送需走 443 端口与本地 HTTP 代理隧道：
  ```powershell
  $env:GIT_SSH_COMMAND = 'ssh -p 443 -o HostName=ssh.github.com -o ProxyCommand="/mingw64/bin/connect.exe -H 127.0.0.1:7890 %h %p"'
  git push origin main
  ```
- **敏感凭证存放**：
  - 个人 JavDB Cookie（`AVSPIDER_JAVDB_COOKIE`）与代理地址（`AVSPIDER_PROXY_URL`）仅保存在被 `.gitignore` 忽略的本地 `.env` 文件中，**严禁提交到 GitHub**。
  - `.gitignore` 中使用 `/data/`（而非 `data/`），防止误忽略 `clients/android/.../data/` 包目录。
- **已提交关键节点**：
  - `c9d2404`：初始化核心服务端、JavDB 插件、Web 控制台与双端工程。
  - `e9e472c`：修正 `.gitignore` 中 `/data/` 锚定并补齐 Android `data/` 包文件。
  - `d019f27`：补充 iOS `UIKit` 导入并新增 GitHub Actions 云端 iOS 编译工作流。

## 4. GitHub Actions 工作流
- `.github/workflows/docker-image.yml`：推送至 `main`/`master`/`v*` 时自动构建并推送 Docker 镜像至 `ghcr.io`。
- `.github/workflows/ios-build.yml`：在 `macos-latest` 上使用 `xcodegen` + `xcodebuild` 编译未签名 `AVSpider-ios-unsigned.ipa` 并上传至 Actions Artifacts。

## 5. 常用本地命令
- **运行全部测试**：`.\server\.venv\Scripts\pytest.exe -v server\tests\`
- **启动服务端**：`.\server\.venv\Scripts\uvicorn.exe server.app.main:app --host 0.0.0.0 --port 8000`
- **构建 Web 前端**：`cd web; npm run build`
