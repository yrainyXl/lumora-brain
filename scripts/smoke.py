#!/usr/bin/env python3
"""Live smoke test against a running Lumora Brain instance (stdlib only).

Checks REST auth, idempotent capture, search, goals, reminders, markdown mirror,
AI status surface and the MCP streamable-HTTP handshake.  Never prints tokens.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

PASS = "PASS"
FAIL = "FAIL"
results: list[tuple[str, str, str]] = []


def record(name: str, ok: bool, detail: str = "") -> None:
    results.append((PASS if ok else FAIL, name, detail))
    print(f"[{PASS if ok else FAIL}] {name}" + (f" — {detail}" if detail else ""))


def load_env(path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    if not path.exists():
        return data
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key.strip()] = value.strip()
    return data


def request(
    base: str,
    method: str,
    path: str,
    token: str | None = None,
    payload: dict | None = None,
    headers: dict | None = None,
    timeout: float = 30,
) -> tuple[int, dict | str]:
    url = base.rstrip("/") + path
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json, text/event-stream")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
            try:
                return response.status, json.loads(raw)
            except ValueError:
                return response.status, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, raw
    except urllib.error.URLError as exc:
        return 0, str(exc)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8021")
    parser.add_argument("--env-file", default="deploy/.env")
    parser.add_argument("--data-dir", default="/opt/lumora/data")
    args = parser.parse_args()

    env = load_env(Path(args.env_file))
    write_token = env.get("LUMORA_WRITE_TOKEN", "")
    read_token = env.get("LUMORA_READ_TOKEN", "")
    if not write_token:
        print("missing LUMORA_WRITE_TOKEN in env file", file=sys.stderr)
        return 2

    base = args.base_url

    status, body = request(base, "GET", "/healthz")
    record("healthz reachable", status == 200 and isinstance(body, dict) and body.get("status") == "ok", f"HTTP {status}")

    status, body = request(base, "GET", "/readyz")
    record("readyz storage checks", status == 200 and body.get("checks", {}).get("db") is True, f"HTTP {status}")

    status, _ = request(base, "GET", "/api/v1/records")
    record("API rejects anonymous access", status == 401, f"HTTP {status}")

    status, _ = request(base, "GET", "/api/v1/records", token=read_token)
    record("read token can list records", status == 200, f"HTTP {status}")

    status, _ = request(
        base, "POST", "/api/v1/records", token=read_token, payload={"content": "should fail"}
    )
    record("read token cannot write", status == 403, f"HTTP {status}")

    marker = f"smoke-{uuid.uuid4().hex[:8]}"
    key = str(uuid.uuid4())
    payload = {"content": f"{marker} 冒烟测试记录：行动延迟观察", "tags": ["smoke"]}
    first_status, first = request(
        base, "POST", "/api/v1/records", token=write_token, payload=payload,
        headers={"Idempotency-Key": key},
    )
    second_status, second = request(
        base, "POST", "/api/v1/records", token=write_token, payload=payload,
        headers={"Idempotency-Key": key},
    )
    same = isinstance(first, dict) and isinstance(second, dict) and first.get("id") == second.get("id")
    record("capture via REST", first_status == 201 and bool(first.get("id")), f"HTTP {first_status}")
    record("idempotent retry returns same record", same)
    record_id = first.get("id", "")

    status, hits = request(base, "GET", f"/api/v1/records/search?q={urllib.parse.quote('行动延迟')}", token=read_token)
    found = status == 200 and any(hit["record"]["id"] == record_id for hit in hits.get("items", []))
    record("full text search finds the record", found, f"HTTP {status}")

    md = Path(args.data_dir) / "brain-data" / "records"
    md_files = list(md.rglob(f"{record_id}.md")) if record_id else []
    record("markdown mirror written", bool(md_files), str(md_files[0]) if md_files else "not found")

    status, goals = request(base, "GET", "/api/v1/goals", token=read_token)
    types = {item.get("type") for item in goals} if isinstance(goals, list) else set()
    record(
        "goals endpoint reachable",
        status == 200 and isinstance(goals, list),
        f"HTTP {status}, {len(goals) if isinstance(goals, list) else '?'} goals, types={sorted(types)}",
    )

    status, reminder = request(
        base,
        "POST",
        "/api/v1/reminders",
        token=write_token,
        payload={"title": f"冒烟提醒 {marker}", "due_at": "2026-01-01T00:00:00+08:00"},
    )
    record("create reminder", status == 201 and bool(reminder.get("id")), f"HTTP {status}")
    if isinstance(reminder, dict) and reminder.get("id"):
        done_status, done = request(
            base,
            "POST",
            f"/api/v1/reminders/{reminder['id']}/action",
            token=write_token,
            payload={"action": "done"},
        )
        record("resolve reminder", done_status == 200 and done.get("status") == "done", f"HTTP {done_status}")

    status, usage = request(base, "GET", "/api/v1/ai/usage", token=read_token)
    record(
        "AI usage endpoint reports honest state",
        status == 200 and isinstance(usage, dict) and "enabled" in usage,
        f"enabled={usage.get('enabled') if isinstance(usage, dict) else '?'}",
    )

    status, backup = request(base, "POST", "/api/v1/admin/backup", token=write_token)
    archive = Path(args.data_dir) / "backups" / str(backup.get("archive", "")) if isinstance(backup, dict) else None
    sha_ok = False
    if archive and archive.exists():
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        sha_ok = digest == backup.get("archive_sha256")
    record("backup created and checksum matches", status == 201 and sha_ok, f"HTTP {status}")

    # MCP handshake over streamable HTTP (JSON-RPC initialize).
    mcp_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "smoke", "version": "1.0"},
        },
    }
    status, mcp_body = request(
        base,
        "POST",
        "/mcp/",
        token=write_token,
        payload=mcp_payload,
        headers={"Accept": "application/json, text/event-stream"},
    )
    text = mcp_body if isinstance(mcp_body, str) else json.dumps(mcp_body)
    record("MCP initialize handshake", status in (200, 202) and "lumora-brain" in text, f"HTTP {status}")

    status, _ = request(base, "POST", "/mcp/", payload=mcp_payload)
    record("MCP rejects missing token", status == 401, f"HTTP {status}")

    # Remove the smoke record so the personal knowledge base stays clean.
    if record_id:
        cleanup_status, _ = request(
            base, "DELETE", f"/api/v1/records/{record_id}", token=write_token
        )
        record("smoke record removed", cleanup_status == 204, f"HTTP {cleanup_status}")

    failed = [item for item in results if item[0] == FAIL]
    print()
    print(f"{len(results) - len(failed)}/{len(results)} checks passed")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
