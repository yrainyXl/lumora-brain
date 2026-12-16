"""FastAPI application factory: REST API + MCP mounts + scheduler lifecycle."""

from __future__ import annotations

import logging
import os
import time
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from .api import router
from .auth import AuthInfo, WRITE_SCOPE, require_read, resolve_token
from .config import Settings, get_settings
from .context import build_context
from .mcp_server import build_mcp_apps
from .proactive.engine import AIDisabled, BudgetExceeded
from .proactive.provider import ProviderError
from .scheduler import Scheduler
from .services.base import Conflict, NotFound, ValidationError
from .services.sleep import SleepError
from .timeutil import iso, now_utc

APP_VERSION = "0.1.0"
log = logging.getLogger("lumora")

MAX_BODY_BYTES = 4 * 1024 * 1024


def configure_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    if root.handlers:
        root.setLevel(level.upper())
        return
    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


class MCPAuthMiddleware:
    """Bearer-token gate in front of the mounted MCP apps."""

    def __init__(self, app, settings: Settings, *, require_write: bool):
        self.app = app
        self.settings = settings
        self.require_write = require_write

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        from starlette.datastructures import Headers

        headers = Headers(scope=scope)
        authorization = headers.get("authorization")
        token = None
        if authorization:
            parts = authorization.split(None, 1)
            if len(parts) == 2 and parts[0].lower() == "bearer":
                token = parts[1].strip()
        info = resolve_token(token, self.settings) if token else None
        if info is None or (self.require_write and WRITE_SCOPE not in info.scopes):
            response = JSONResponse(
                {"error": "unauthorized", "message": "valid bearer token required"},
                status_code=401,
                headers={"WWW-Authenticate": 'Bearer realm="lumora-brain"'},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def create_app(settings: Settings | None = None, provider=None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    ctx = build_context(settings, provider=provider)
    mcp_full_app, mcp_read_app = build_mcp_apps(ctx)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with mcp_read_app.router.lifespan_context(mcp_read_app):
            async with mcp_full_app.router.lifespan_context(mcp_full_app):
                scheduler: Scheduler | None = None
                if settings.scheduler_enabled:
                    scheduler = Scheduler(ctx)
                    scheduler.start()
                app.state.scheduler = scheduler
                log.info(
                    "lumora-brain %s ready (ai=%s model=%s apns=%s scheduler=%s)",
                    APP_VERSION,
                    ctx.engine.enabled(),
                    settings.ai_model if ctx.engine.enabled() else "-",
                    settings.apns_enabled,
                    bool(scheduler),
                )
                try:
                    yield
                finally:
                    if scheduler is not None:
                        scheduler.shutdown()
                    ctx.close()

    app = FastAPI(
        title="Lumora Brain",
        version=APP_VERSION,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.ctx = ctx
    app.state.settings = settings

    @app.middleware("http")
    async def observability(request: Request, call_next):
        started = time.perf_counter()
        request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > MAX_BODY_BYTES:
            return JSONResponse({"error": "payload_too_large"}, status_code=413)
        try:
            response = await call_next(request)
        except Exception:  # pragma: no cover - unexpected errors
            log.exception("unhandled error on %s %s", request.method, request.url.path)
            raise
        duration_ms = (time.perf_counter() - started) * 1000
        response.headers["X-Request-ID"] = request_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        if request.url.path.startswith(("/api/", "/mcp")):
            response.headers.setdefault("Cache-Control", "no-store")
        log.info(
            "%s %s %s %s %.0fms",
            request_id,
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
        )
        return response

    @app.exception_handler(NotFound)
    async def not_found(_request: Request, exc: NotFound):
        return JSONResponse({"error": "not_found", "detail": str(exc)}, status_code=404)

    @app.exception_handler(ValidationError)
    async def invalid(_request: Request, exc: ValidationError):
        return JSONResponse({"error": "invalid_request", "detail": str(exc)}, status_code=422)

    @app.exception_handler(Conflict)
    async def conflict(_request: Request, exc: Conflict):
        return JSONResponse(
            {"error": "conflict", "detail": str(exc), "current": exc.current},
            status_code=409,
        )

    @app.exception_handler(AIDisabled)
    async def ai_disabled(_request: Request, exc: AIDisabled):
        return JSONResponse(
            {"error": "ai_disabled", "detail": "AI provider is not configured"}, status_code=409
        )

    @app.exception_handler(BudgetExceeded)
    async def budget(_request: Request, exc: BudgetExceeded):
        return JSONResponse(
            {"error": "ai_budget_exceeded", "detail": exc.reason}, status_code=429
        )

    @app.exception_handler(ProviderError)
    async def provider_error(_request: Request, exc: ProviderError):
        log.warning("AI provider error: %s", exc.code)
        return JSONResponse(
            {"error": "ai_provider_error", "detail": exc.code}, status_code=502
        )

    @app.exception_handler(SleepError)
    async def sleep_error(_request: Request, exc: SleepError):
        body: dict = {"error": exc.code, "detail": exc.detail}
        if exc.current is not None:
            body["current"] = exc.current
        return JSONResponse(body, status_code=exc.status_code)

    @app.exception_handler(KeyError)
    async def missing(_request: Request, exc: KeyError):
        return JSONResponse({"error": "not_found", "detail": str(exc)}, status_code=404)

    @app.get("/healthz", tags=["ops"])
    async def healthz() -> dict:
        return {"status": "ok", "version": APP_VERSION, "time": iso(now_utc())}

    @app.get("/readyz", tags=["ops"])
    async def readyz():
        checks = {
            "db": False,
            "brain_dir": False,
        }
        try:
            checks["db"] = bool(ctx.db.scalar("SELECT 1"))
        except Exception:  # pragma: no cover
            checks["db"] = False
        checks["brain_dir"] = settings.brain_dir.exists() and os.access(
            settings.brain_dir, os.W_OK
        )
        healthy = all(checks.values())
        return JSONResponse(
            {
                "status": "ok" if healthy else "degraded",
                "version": APP_VERSION,
                "checks": checks,
                "scheduler": bool(getattr(app.state, "scheduler", None)),
            },
            status_code=200 if healthy else 503,
        )

    @app.get("/api/v1/openapi.json", include_in_schema=False)
    async def openapi_schema(_auth: AuthInfo = Depends(require_read)):
        return JSONResponse(app.openapi())

    # Two distinct prefixes: /mcp (read+write) and /mcp-read (read only).
    # A nested prefix such as /mcp/read would be shadowed by the /mcp mount.
    app.mount("/mcp-read", MCPAuthMiddleware(mcp_read_app, settings, require_write=False))
    app.mount("/mcp", MCPAuthMiddleware(mcp_full_app, settings, require_write=True))
    app.include_router(router)
    return app


# Use the factory with uvicorn:  uvicorn app.main:create_app --factory
