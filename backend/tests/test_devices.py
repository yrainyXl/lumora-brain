"""APNs device registration and push-state behaviour (credentials not required)."""

from __future__ import annotations

from datetime import timedelta

from app.timeutil import iso, now_utc

HEX_TOKEN = "a" * 64


def test_register_and_revoke_device(client):
    response = client.post(
        "/api/v1/devices", json={"token": HEX_TOKEN, "environment": "sandbox"}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["id"].startswith("dev_")

    details = client.get("/api/v1/health/details").json()
    assert details["devices"] == 1

    again = client.post("/api/v1/devices", json={"token": HEX_TOKEN})
    assert again.json()["updated"] is True

    assert client.delete(f"/api/v1/devices/{HEX_TOKEN}").status_code == 204
    assert client.get("/api/v1/health/details").json()["devices"] == 0


def test_invalid_device_token_rejected(client):
    response = client.post("/api/v1/devices", json={"token": "not-hex"})
    assert response.status_code == 422


def test_push_disabled_is_recorded_not_fatal(client):
    client.post("/api/v1/devices", json={"token": HEX_TOKEN})
    reminder = client.post(
        "/api/v1/reminders",
        json={"title": "无 APNs 配置的提醒", "due_at": iso(now_utc() - timedelta(minutes=1))},
    ).json()
    refreshed = client.get(f"/api/v1/reminders/{reminder['id']}").json()
    assert refreshed["push_state"] in {"disabled", "no_device", "queued", "sent"}
    assert refreshed["status"] == "pending"
