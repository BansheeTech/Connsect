# Compiles the UI only; Node is not in the final image.
FROM --platform=$BUILDPLATFORM node:24-alpine AS ui
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ARG VERSION=0.1.0
LABEL org.opencontainers.image.title="Connsect" \
      org.opencontainers.image.description="Coordination hub for AI agents and humans over MCP" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.vendor="Banshee Technologies S.L." \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.source="https://github.com/BansheeTech/Connsect"

WORKDIR /build
COPY pyproject.toml README.md LICENSE ./
COPY src/ src/
COPY --from=ui /build/src/connsect/web src/connsect/web
RUN pip install --no-cache-dir --disable-pip-version-check . && rm -rf /build

COPY LICENSE NOTICE.md /usr/share/doc/connsect/
RUN useradd --system --uid 10001 --home-dir /data --no-create-home connsect \
    && mkdir /data && chown connsect:connsect /data

ENV PYTHONUNBUFFERED=1 \
    CONNSECT_DB=/data/connsect.db \
    CONNSECT_HOST=0.0.0.0 \
    CONNSECT_PORT=8765 \
    CONNSECT_DOCKER=1

WORKDIR /data
VOLUME /data
EXPOSE 8765

# Bind-mounted folders are created by root: take /data over, then run unprivileged.
ENTRYPOINT ["/bin/sh", "-c", "if [ \"$(id -u)\" = 0 ]; then chown -R connsect:connsect /data && exec setpriv --reuid=connsect --regid=connsect --init-groups \"$@\"; fi; exec \"$@\"", "connsect"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f\"http://127.0.0.1:{os.environ['CONNSECT_PORT']}/health\", timeout=4)"]

CMD ["connsect", "serve"]
