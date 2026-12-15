"""Bearer token authentication with read/write scopes."""

from __future__ import annotations

import hmac
from dataclasses import dataclass

from fastapi import Header, HTTPException, Request, status

from .config import Settings


@dataclass(frozen=True)
class AuthInfo:
    label: str
    scopes: frozenset[str]


WRITE_SCOPE = "write"
READ_SCOPE = "read"


def _safe_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def resolve_token(token: str, settings: Settings) -> AuthInfo | None:
    if not token:
        return None
    if settings.write_token and _safe_equal(token, settings.write_token):
        return AuthInfo("write", frozenset({READ_SCOPE, WRITE_SCOPE}))
    if settings.read_token and _safe_equal(token, settings.read_token):
        return AuthInfo("read", frozenset({READ_SCOPE}))
    return None


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


def build_auth_dependency(required_scope: str):
    async def dependency(request: Request, authorization: str | None = Header(default=None)) -> AuthInfo:
        settings: Settings = request.app.state.settings
        token = _extract_bearer(authorization)
        info = resolve_token(token, settings) if token else None
        if info is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="authentication required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if required_scope not in info.scopes:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="insufficient scope",
            )
        request.state.auth = info
        return info

    return dependency


require_read = build_auth_dependency(READ_SCOPE)
require_write = build_auth_dependency(WRITE_SCOPE)
