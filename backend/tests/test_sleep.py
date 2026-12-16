"""Sleep check-ins (docs/SLEEP.md): idempotency, dedupe, night_date, validation, revisions."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.timeutil import iso, now_utc

UTC = timezone.utc


def at(**delta) -> str:
    return iso(now_utc() - timedelta(**delta))


def start(client, key: str | None = None, **body):
    headers = {"Idempotency-Key": key} if key else {}
    return client.post("/api/v1/sleep/start", json=body, headers=headers)


def end(client, key: str | None = None, **body):
    headers = {"Idempotency-Key": key} if key else {}
    return client.post("/api/v1/sleep/end", json=body, headers=headers)


def test_start_replay_and_end(client):
    first = start(client, "k-start-1", at=at(hours=8))
    assert first.status_code == 201
    session = first.json()
    assert session["status"] == "sleeping"
    assert session["id"].startswith("slp_")
    assert session["sleep_source"] == "offline"
    assert session["replayed"] is False

    replay = start(client, "k-start-1", at=at(hours=8))
    assert replay.status_code == 200
    assert replay.json()["id"] == session["id"]
    assert replay.json()["replayed"] is True

    current = client.get("/api/v1/sleep/current").json()
    assert current["session"]["id"] == session["id"]
    assert current["stale"] is False

    woke = end(client, "k-end-1")
    assert woke.status_code == 200
    done = woke.json()
    assert done["status"] == "completed"
    assert done["wake_source"] == "tap"
    assert 479 <= done["duration_min"] <= 480
    assert done["revision"] == 2

    again = end(client, "k-end-1")
    assert again.json()["replayed"] is True and again.json()["id"] == session["id"]
    assert client.get("/api/v1/sleep/current").json() == {"session": None, "stale": False}


def test_different_keys_within_ten_minutes_are_deduped(client):
    first = start(client, "a1", at=at(hours=1)).json()
    second = start(client, "a2", at=at(minutes=55))
    assert second.status_code == 200
    assert second.json()["id"] == first["id"] and second.json()["deduped"] is True

    assert end(client, "b1").status_code == 200
    repeat = end(client, "b2")
    assert repeat.status_code == 200
    assert repeat.json()["deduped"] is True
    assert len(client.get("/api/v1/sleep/sessions").json()) == 1


def test_night_date_rules(ctx):
    service = ctx.sleep
    # Shanghai is UTC+8.
    assert service.night_date(datetime(2026, 12, 15, 15, 40, tzinfo=UTC)) == "2026-12-15"  # 23:40
    assert service.night_date(datetime(2026, 12, 15, 17, 30, tzinfo=UTC)) == "2026-12-15"  # 01:30
    assert service.night_date(datetime(2026, 12, 16, 5, 30, tzinfo=UTC)) == "2026-12-16"   # 13:30 nap


def test_time_validation(client):
    future = start(client, at=iso(now_utc() + timedelta(minutes=30)))
    assert future.status_code == 422 and future.json()["error"] == "future_time"
    old = start(client, at=at(days=8))
    assert old.status_code == 422 and old.json()["error"] == "too_old"
    naive = start(client, at=(now_utc() - timedelta(hours=1)).replace(tzinfo=None).isoformat())
    assert naive.status_code == 201


def test_open_session_conflict_and_close_previous(client):
    old = start(client, "o1", at=at(hours=30)).json()
    conflict = start(client, "o2")
    assert conflict.status_code == 409
    assert conflict.json()["error"] == "sleep_open"
    assert conflict.json()["current"]["id"] == old["id"]

    fresh = start(client, "o3", close_previous="incomplete")
    assert fresh.status_code == 201
    sessions = {item["id"]: item for item in client.get("/api/v1/sleep/sessions").json()}
    assert sessions[old["id"]]["status"] == "incomplete"
    assert sessions[old["id"]]["duration_min"] is None
    assert sessions[fresh.json()["id"]]["status"] == "sleeping"


def test_end_without_open_session(client):
    missing = end(client, "n1")
    assert missing.status_code == 409 and missing.json()["error"] == "no_open_session"


def test_stale_current(client):
    start(client, at=at(hours=17))
    assert client.get("/api/v1/sleep/current").json()["stale"] is True


def test_manual_create_overlap_and_range(client):
    made = client.post(
        "/api/v1/sleep/sessions",
        json={"sleep_at": at(days=2, hours=1), "wake_at": at(days=1, hours=17)},
        headers={"Idempotency-Key": "m1"},
    )
    assert made.status_code == 201
    assert made.json()["sleep_source"] == "manual" and made.json()["duration_min"] == 480

    overlap = client.post(
        "/api/v1/sleep/sessions",
        json={"sleep_at": at(days=1, hours=20), "wake_at": at(days=1, hours=12)},
    )
    assert overlap.status_code == 422
    assert overlap.json()["error"] == "overlap"
    assert overlap.json()["current"]["id"] == made.json()["id"]

    backwards = client.post("/api/v1/sleep/sessions", json={"sleep_at": at(hours=2), "wake_at": at(hours=3)})
    assert backwards.json()["error"] == "invalid_range"
    too_long = client.post("/api/v1/sleep/sessions", json={"sleep_at": at(hours=23), "wake_at": at(hours=1)})
    assert too_long.json()["error"] == "invalid_range"

    # Starting a sleep inside a completed night also overlaps.
    inside = start(client, at=at(days=1, hours=20))
    assert inside.status_code == 422 and inside.json()["error"] == "overlap"


def test_patch_revision_and_snapshot(client, ctx):
    made = client.post(
        "/api/v1/sleep/sessions", json={"sleep_at": at(hours=10), "wake_at": at(hours=3)}
    ).json()
    stale = client.patch(f"/api/v1/sleep/sessions/{made['id']}", json={"wake_at": at(hours=2), "revision": 9})
    assert stale.status_code == 409
    assert stale.json()["error"] == "revision_conflict"
    assert stale.json()["current"]["revision"] == 1

    ok = client.patch(f"/api/v1/sleep/sessions/{made['id']}", json={"wake_at": at(hours=2), "revision": 1})
    assert ok.status_code == 200
    assert ok.json()["revision"] == 2 and ok.json()["duration_min"] == 480
    snapshot = ctx.db.query_one(
        "SELECT * FROM doc_revisions WHERE doc_type = 'sleep' AND doc_id = ?", (made["id"],)
    )
    assert snapshot is not None and snapshot["revision"] == 1

    gave_up = client.patch(f"/api/v1/sleep/sessions/{made['id']}", json={"status": "incomplete", "revision": 2})
    assert gave_up.json()["status"] == "incomplete" and gave_up.json()["wake_at"] is None


def test_soft_delete(client, ctx):
    made = client.post(
        "/api/v1/sleep/sessions", json={"sleep_at": at(hours=10), "wake_at": at(hours=3)}
    ).json()
    assert client.delete(f"/api/v1/sleep/sessions/{made['id']}").status_code == 204
    assert client.get(f"/api/v1/sleep/sessions/{made['id']}").status_code == 404
    assert client.get("/api/v1/sleep/sessions").json() == []
    row = ctx.db.query_one("SELECT deleted_at FROM sleep_sessions WHERE id = ?", (made["id"],))
    assert row["deleted_at"]
    # Deleted sessions no longer block new ones.
    assert client.post(
        "/api/v1/sleep/sessions", json={"sleep_at": at(hours=10), "wake_at": at(hours=3)}
    ).status_code == 201


def test_list_range_and_order(client):
    for days in (3, 2, 1):
        client.post(
            "/api/v1/sleep/sessions",
            json={"sleep_at": at(days=days, hours=2), "wake_at": at(days=days, hours=-5)},
        )
    items = client.get("/api/v1/sleep/sessions").json()
    nights = [item["night_date"] for item in items]
    assert nights == sorted(nights, reverse=True) and len(nights) == 3
    only = client.get("/api/v1/sleep/sessions", params={"from": nights[0], "to": nights[0]}).json()
    assert [item["night_date"] for item in only] == [nights[0]]
    assert client.get("/api/v1/sleep/sessions", params={"from": "12/01"}).status_code == 422


def test_idempotency_key_not_shared_across_actions(client):
    start(client, "same-key", at=at(hours=8))
    reused = end(client, "same-key")
    assert reused.status_code == 422 and reused.json()["error"] == "idempotency_key_reused"


def test_read_token_cannot_check_in(client):
    from tests.conftest import READ_TOKEN

    denied = client.post("/api/v1/sleep/start", json={}, headers={"Authorization": f"Bearer {READ_TOKEN}"})
    assert denied.status_code in (401, 403)
    allowed = client.get("/api/v1/sleep/current", headers={"Authorization": f"Bearer {READ_TOKEN}"})
    assert allowed.status_code == 200


def test_sleep_stays_out_of_records_and_reminders(client, ctx):
    before_reminders = client.get(
        "/api/v1/reminders", params={"status": "pending", "today": "true", "include_done": "true"}
    ).json()
    start(client, at=at(hours=8))
    end(client)
    assert client.get("/api/v1/records").json() == []
    assert ctx.db.scalar("SELECT COUNT(*) FROM records") == 0
    assert list(ctx.store.root.rglob("*.md")) == [] or all(
        "sleep" not in path.name for path in ctx.store.root.rglob("*.md")
    )
    after_reminders = client.get(
        "/api/v1/reminders", params={"status": "pending", "today": "true", "include_done": "true"}
    ).json()
    assert after_reminders == before_reminders


def test_meta_and_schema_version(client, ctx):
    assert client.get("/api/v1/meta").json()["features"] == {"sleep": True}
    assert ctx.db.scalar("SELECT value FROM schema_meta WHERE key = 'version'") == "8"
