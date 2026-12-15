"""APNs delivery: JWT (ES256), generic lock-screen payload, no sensitive detail."""

from __future__ import annotations

import json
import logging
import time
from typing import TYPE_CHECKING, Any

import httpx
import jwt

from ..timeutil import iso, now_utc

if TYPE_CHECKING:  # pragma: no cover
    from ..context import AppContext

log = logging.getLogger("lumora.push")

APNS_HOSTS = {
    "production": "https://api.push.apple.com",
    "sandbox": "https://api.sandbox.push.apple.com",
}


class APNsClient:
    def __init__(self, settings):
        self.settings = settings
        self._token: str | None = None
        self._token_issued: float = 0.0
        self._key: str | None = None

    @property
    def enabled(self) -> bool:
        s = self.settings
        return bool(s.apns_enabled and s.apns_key_path and s.apns_key_id and s.apns_team_id and s.apns_bundle_id)

    def _load_key(self) -> str:
        if self._key is None:
            with open(self.settings.apns_key_path, "r", encoding="utf-8") as handle:
                self._key = handle.read()
        return self._key

    def _bearer(self) -> str:
        now = time.time()
        if self._token and (now - self._token_issued) < 2400:
            return self._token
        issued = int(now)
        token = jwt.encode(
            {"iss": self.settings.apns_team_id, "iat": issued},
            self._load_key(),
            algorithm="ES256",
            headers={"kid": self.settings.apns_key_id},
        )
        if isinstance(token, bytes):  # pragma: no cover - PyJWT < 2
            token = token.decode("utf-8")
        self._token = token
        self._token_issued = now
        return token

    @staticmethod
    def payload(reminder: dict[str, Any]) -> dict[str, Any]:
        # The visible text is intentionally generic so the lock screen never
        # leaks personal content.  The app fetches details after unlocking.
        return {
            "aps": {
                "alert": {"title": "Lumora", "body": "你有新的提醒，打开查看详情"},
                "sound": "default",
                "thread-id": "lumora-reminders",
                "mutable-content": 0,
            },
            "reminder_id": reminder["id"],
            "kind": reminder.get("kind", "manual"),
        }

    async def send(
        self, device_token: str, reminder: dict[str, Any], environment: str
    ) -> tuple[bool, int, str]:
        if not self.enabled:
            return False, 0, "apns_disabled"
        host = APNS_HOSTS.get(environment, APNS_HOSTS["production"])
        payload = self.payload(reminder)
        headers = {
            "authorization": f"bearer {self._bearer()}",
            "apns-topic": self.settings.apns_bundle_id,
            "apns-push-type": "alert",
            "apns-priority": "10",
            "apns-expiration": "0",
        }
        try:
            async with httpx.AsyncClient(http2=True, timeout=15.0) as client:
                response = await client.post(
                    f"{host}/3/device/{device_token}",
                    headers=headers,
                    content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                )
            if response.status_code == 200:
                return True, 200, ""
            reason = ""
            try:
                reason = str(response.json().get("reason", ""))[:120]
            except Exception:  # pragma: no cover
                reason = response.text[:120]
            return False, response.status_code, reason
        except Exception as exc:  # pragma: no cover - network failures
            log.warning("apns send failed: %s", type(exc).__name__)
            return False, 0, type(exc).__name__


class PushService:
    def __init__(self, ctx: "AppContext"):
        self.ctx = ctx
        self.settings = ctx.settings
        self.db = ctx.db
        self.client = APNsClient(ctx.settings)

    async def notify(self, reminder: dict[str, Any], occurrence: str | None = None) -> str:
        state = await self._notify(reminder, occurrence)
        self.db.execute(
            "UPDATE reminders SET push_state = ?, notified_at = COALESCE(notified_at, ?), "
            "updated_at = ? WHERE id = ?",
            (state, iso(now_utc()), iso(now_utc()), reminder["id"]),
        )
        return state

    async def _notify(self, reminder: dict[str, Any], occurrence: str | None) -> str:
        if reminder.get("requires_confirmation"):
            return "awaiting_confirmation"
        if not self.client.enabled:
            return "disabled"
        devices = self.db.query(
            "SELECT * FROM devices WHERE revoked_at IS NULL ORDER BY created_at DESC LIMIT 5"
        )
        if not devices:
            return "no_device"
        if reminder.get("kind") == "ai" and not self._under_ai_push_cap():
            return "capped"

        occurrence = occurrence or reminder.get("due_at") or iso(now_utc())
        sent_any = False
        for device in devices:
            ok, status_code, error = await self.client.send(
                device["token"], reminder, device.get("environment", "production")
            )
            self.db.execute(
                "INSERT INTO push_log(reminder_id, occurrence, device_id, ok, status_code, error, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    reminder["id"],
                    occurrence,
                    device["id"],
                    1 if ok else 0,
                    status_code,
                    (error or "")[:200],
                    iso(now_utc()),
                ),
            )
            if ok:
                sent_any = True
            elif status_code == 410:
                self.db.execute(
                    "UPDATE devices SET revoked_at = ? WHERE id = ?",
                    (iso(now_utc()), device["id"]),
                )
        return "sent" if sent_any else "failed"

    def _under_ai_push_cap(self) -> bool:
        from ..timeutil import day_bounds_utc, today_local

        start, end = day_bounds_utc(today_local(self.settings.timezone), self.settings.timezone)
        count = self.db.scalar(
            "SELECT count(DISTINCT p.reminder_id) FROM push_log p "
            "JOIN reminders r ON r.id = p.reminder_id "
            "WHERE r.kind = 'ai' AND p.ok = 1 AND p.created_at >= ? AND p.created_at < ?",
            (iso(start), iso(end)),
        )
        return int(count or 0) < self.settings.ai_daily_push_cap
