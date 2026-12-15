"""Authentication, health and meta endpoints."""

from __future__ import annotations

from tests.conftest import READ_TOKEN, WRITE_TOKEN


def test_health_is_public(client):
    response = client.get("/healthz", headers={"Authorization": ""})
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_readyz_checks_storage(client):
    response = client.get("/readyz", headers={"Authorization": ""})
    assert response.status_code == 200
    body = response.json()
    assert body["checks"]["db"] is True
    assert body["checks"]["brain_dir"] is True


def test_api_requires_token(client):
    response = client.get("/api/v1/records", headers={"Authorization": ""})
    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Bearer")


def test_read_token_cannot_write(client):
    read = {"Authorization": f"Bearer {READ_TOKEN}"}
    response = client.post("/api/v1/records", json={"content": "hello"}, headers=read)
    assert response.status_code == 403
    allowed = client.get("/api/v1/records", headers=read)
    assert allowed.status_code == 200


def test_whoami_reports_scope(client):
    write = client.get("/api/v1/auth/whoami").json()
    assert write["label"] == "write"
    assert set(write["scopes"]) == {"read", "write"}
    read = client.get(
        "/api/v1/auth/whoami", headers={"Authorization": f"Bearer {READ_TOKEN}"}
    ).json()
    assert read["label"] == "read"


def test_meta_hides_secrets(client):
    body = client.get("/api/v1/meta").json()
    assert body["name"] == "Lumora Brain"
    assert body["mcp"]["read_write"] == "/mcp"
    assert "api_key" not in str(body).lower()
    assert WRITE_TOKEN not in str(body)


def test_invalid_token_rejected(client):
    response = client.get(
        "/api/v1/records", headers={"Authorization": "Bearer not-a-real-token"}
    )
    assert response.status_code == 401
