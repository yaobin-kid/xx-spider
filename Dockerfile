FROM node:22-alpine AS web-builder
WORKDIR /build/web
COPY web/package*.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# 固定 Debian 12（bookworm）：Playwright 长期支持、依赖包名稳定
FROM python:3.13-slim-bookworm
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AVSPIDER_DATA_DIR=/app/data \
    TZ=Asia/Shanghai

COPY server/requirements.txt ./server/requirements.txt
RUN pip install --no-cache-dir -r server/requirements.txt

# 1) Playwright 的 node 驱动自身依赖 libatomic1；slim 镜像没有，
#    不先装的话连 `playwright install --with-deps` 都无法启动（exit 127）
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 tzdata

# 2) Chromium 本体 + 全部系统依赖（libnss3、libasound2、libgbm1、字体等）
RUN playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*


# 3) 构建期冒烟测试：镜像里 Chromium 起不来就直接失败，避免发布坏镜像
RUN python -c "from playwright.sync_api import sync_playwright; pw = sync_playwright().start(); browser = pw.chromium.launch(args=['--no-sandbox', '--disable-dev-shm-usage']); page = browser.new_page(); page.set_content('<h1>ok</h1>'); assert 'ok' in page.content(); browser.close(); pw.stop(); print('playwright chromium ok')"

COPY server/ ./server/
COPY --from=web-builder /build/web/dist ./web/dist

VOLUME ["/app/data"]
EXPOSE 8000

CMD ["uvicorn", "server.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
