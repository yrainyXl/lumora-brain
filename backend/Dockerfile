# syntax=docker/dockerfile:1
# Lumora Brain – single service image (REST API + MCP on one port).
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_INDEX_URL=http://mirrors.tencentyun.com/pypi/simple \
    PIP_TRUSTED_HOST=mirrors.tencentyun.com \
    TZ=Asia/Shanghai

WORKDIR /app

COPY requirements.txt requirements-dev.txt ./
RUN pip install -r requirements.txt

COPY app ./app
COPY tests ./tests
COPY pyproject.toml ./

# ---- dev/test stage -------------------------------------------------------
FROM base AS dev
RUN pip install -r requirements-dev.txt
CMD ["pytest", "-q"]

# ---- production stage -----------------------------------------------------
FROM base AS runtime

RUN useradd --uid 1000 --create-home --shell /usr/sbin/nologin lumora \
    && mkdir -p /data && chown -R 1000:1000 /data /app

USER 1000:1000

EXPOSE 8021

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8021/healthz', timeout=4).status == 200 else 1)"

CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8021", \
     "--proxy-headers", "--forwarded-allow-ips", "127.0.0.1", "--no-server-header"]
