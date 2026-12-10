FROM node:22-alpine AS web-builder
WORKDIR /build/web
COPY web/package*.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AVSPIDER_DATA_DIR=/app/data

COPY server/requirements.txt ./server/requirements.txt
RUN pip install --no-cache-dir -r server/requirements.txt

# 内置 Playwright + Chromium，镜像开箱即可用于 JS 渲染（无需手动装系统依赖）
RUN playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

COPY server/ ./server/
COPY --from=web-builder /build/web/dist ./web/dist

VOLUME ["/app/data"]
EXPOSE 8000

CMD ["uvicorn", "server.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
