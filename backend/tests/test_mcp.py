"""MCP: tool registry, real streamable-HTTP transport and token enforcement."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from app.main import create_app
from app.mcp_server import build_mcp_servers
from tests.conftest import READ_TOKEN, WRITE_TOKEN


def _structured(result):
    structured = getattr(result, "structuredContent", None) or getattr(
        result, "structured_content", None
    )
    if structured:
        return structured
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if text:
            try:
                return json.loads(text)
            except ValueError:
                return text
    return None


async def test_tool_registry_counts(ctx):
    full, readonly = build_mcp_servers(ctx)
    full_tools = {tool.name for tool in await full.list_tools()}
    read_tools = {tool.name for tool in await readonly.list_tools()}
    expected_read = {
        "search_memory",
        "get_document",
        "get_personal_context",
        "list_goals",
        "get_goal",
        "list_reminders",
        "list_today_reminders",
        "get_review_context",
    }
    assert expected_read <= read_tools
    assert "capture" not in read_tools
    assert full_tools == read_tools | {
        "capture",
        "create_goal",
        "append_goal_record",
        "create_reminder",
        "resolve_reminder",
        "save_review",
    }
    assert len(full_tools) == 14


async def test_today_reminder_tool(ctx):
    _, readonly = build_mcp_servers(ctx)
    result = _structured(await readonly.call_tool("list_today_reminders", {}))
    assert result["count"] == 0
    assert result["items"] == []


async def test_capture_and_search_share_service_layer(ctx):
    full, _ = build_mcp_servers(ctx)
    captured = _structured(
        await full.call_tool("capture", {"content": "通过 MCP 写入的记录，关于复盘节奏"})
    )
    record_id = captured["id"]
    hits = _structured(await full.call_tool("search_memory", {"query": "复盘节奏"}))
    assert any(item["id"] == record_id for item in hits["items"])
    document = _structured(await full.call_tool("get_document", {"record_id": record_id}))
    assert document["id"] == record_id
    rest = ctx.records.get(record_id)
    assert rest["content"].startswith("通过 MCP 写入")


# --------------------------------------------------------------------------
# live transport test
# --------------------------------------------------------------------------
def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _start(app) -> tuple[uvicorn.Server, threading.Thread, int]:
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", lifespan="on")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started, "uvicorn failed to start"
    return server, thread, port


def _stop(server, thread) -> None:
    server.should_exit = True
    thread.join(timeout=10)


async def test_streamable_http_with_auth(settings, provider):
    app = create_app(settings, provider=provider)
    server, thread, port = _start(app)
    url = f"http://127.0.0.1:{port}/mcp"
    try:
        async with create_mcp_http_client(
            headers={"Authorization": f"Bearer {WRITE_TOKEN}"}
        ) as http_client:
            async with streamable_http_client(url, http_client=http_client) as (read, write, *_):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = {tool.name for tool in (await session.list_tools()).tools}
                    assert len(tools) == 14
                    result = await session.call_tool("capture", {"content": "HTTP MCP 记录"})
                    payload = _structured(result)
                    assert payload["id"].startswith("rec_")

        # read-only mount exposes no write tools
        async with create_mcp_http_client(
            headers={"Authorization": f"Bearer {READ_TOKEN}"}
        ) as http_client:
            async with streamable_http_client(
                f"http://127.0.0.1:{port}/mcp-read", http_client=http_client
            ) as (read, write, *_):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = {tool.name for tool in (await session.list_tools()).tools}
                    assert "capture" not in tools
                    assert "search_memory" in tools

        # no token is rejected before reaching the MCP handler
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", follow_redirects=True
        ) as client:
            response = await client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            )
            assert response.status_code == 401

        # read token cannot use the write mount
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}",
            headers={"Authorization": f"Bearer {READ_TOKEN}"},
            follow_redirects=True,
        ) as client:
            response = await client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            )
            assert response.status_code == 401
    finally:
        _stop(server, thread)
