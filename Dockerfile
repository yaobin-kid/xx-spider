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

# 可选：把 Chromium 打进镜像以启用内置 Playwright 渲染引擎
# 构建时加 --build-arg INSTALL_PLAYWRIGHT=true 即可（镜像会大约增加数百 MB）
ARG INSTALL_PLAYWRIGHT=false
RUN if [ "$INSTALL_PLAYWRIGHT" = "true" ]; then playwright install --with-deps chromium; fi

COPY server/ ./server/
COPY --from=web-builder /build/web/dist ./web/dist

VOLUME ["/app/data"]
EXPOSE 8000

CMD ["uvicorn", "server.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
