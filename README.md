# AVSpider — 跨平台私有影视聚合与一键下载系统（v2.0）

本项目依据 [需求文档.md](file:///E:/SourceCode/2026/nas/AVSpider/docs/需求文档.md) 实现，包含统一后端服务（Core Server）、插件化采集与下载体系、电脑浏览器 Web 控制台及油猴脚本、以及 Android / iOS 原生客户端工程。

## 目录结构

- `server/`：Python FastAPI + SQLite 核心服务端
  - `app/`：鉴权（PBKDF2 + 可吊销 Bearer Token）、代理与 Cloudflare 过墙通道（HTTP/HTTPS/SOCKS5 + FlareSolverr）、本地持久化（SQLite + 封面落盘 + 详情页 HTML 快照落盘）、下载防重调度
  - `plugins/scrapers/`：采集插件池（内置 `javdb`、`site_example` 与 `generic_html` 通用规则采集插件）
  - `plugins/downloaders/`：下载推送插件池（内置 `mock_downloader`、`qbittorrent`、`aria2`）
- `web/`：React + TypeScript + Vite 电脑浏览器端控制台，以及 [avspider-helper.user.js](file:///E:/SourceCode/2026/nas/AVSpider/web/userscript/avspider-helper.user.js) 外部网页推送脚本
- `clients/android/`：Android 原生工程（Kotlin + Jetpack Compose + EncryptedSharedPreferences / Keystore）
- `clients/ios/`：iOS 原生工程（SwiftUI + Keychain + WKWebView）
- `docs/`：
  - [需求文档.md](file:///E:/SourceCode/2026/nas/AVSpider/docs/需求文档.md)
  - [插件开发指南-采集插件.md](file:///E:/SourceCode/2026/nas/AVSpider/docs/插件开发指南-采集插件.md)
  - [插件对接指南-下载插件.md](file:///E:/SourceCode/2026/nas/AVSpider/docs/插件对接指南-下载插件.md)

## 本地快速启动

### 1. 启动 Core Server（含已构建的 Web 控制台）

```powershell
# 默认初始管理员：admin / admin123（可通过环境变量 AVSPIDER_ADMIN_USER / AVSPIDER_ADMIN_PASSWORD 覆盖）
.\server\.venv\Scripts\uvicorn.exe server.app.main:app --host 0.0.0.0 --port 8000
```

打开浏览器访问 `http://127.0.0.1:8000`，登录后即可点击“立即采集入库”体验“采集 -> 落盘 -> 浏览 -> 查看本地详情页快照 -> 一键推送下载 -> 防重回显”完整闭环。

### 2. Docker Compose 部署（NAS 推荐）

可先复制 `.env.example` 为 `.env` 并填写 `AVSPIDER_ADMIN_PASSWORD`、`AVSPIDER_PROXY_URL` 与 `AVSPIDER_JAVDB_COOKIE`（亦可在 Web 控制台“插件与网络配置”页面在线配置），然后执行：

```bash
docker compose up -d --build
```

或在宿主机单独构建镜像：

```bash
docker build -t avspider:latest .
```

此外仓库已包含 GitHub Actions 工作流（`.github/workflows/docker-image.yml`），推送至 `main`/`master` 或 `v*` 标签时会自动构建并推送镜像至 `ghcr.io`。

### 3. 移动端工程打开方式

- **Android**：使用 Android Studio 打开 `clients/android/` 目录，编译运行至真机或模拟器。
- **iOS**：
  - **云端编译（推荐）**：仓库已配置 `.github/workflows/ios-build.yml`，推送至 `main` 或在 GitHub Actions 手动触发 `Build iOS Unsigned IPA` 后，即可在 Artifacts 中下载未签名安装包 `AVSpider-ios-unsigned.ipa`（可用 AltStore / Sideloadly / 爱思助手签名安装，或使用 TrollStore 安装）。
  - **Mac 本地编译**：在 macOS 上进入 `clients/ios/` 运行 `xcodegen generate` 生成 `.xcodeproj` 后使用 Xcode 打开构建。
