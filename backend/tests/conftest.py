"""Shared pytest fixtures: isolated data dir, fake LLM provider, authenticated client."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.proactive.provider import LLMResult

READ_TOKEN = "read-token-for-tests"
WRITE_TOKEN = "write-token-for-tests"


class FakeProvider:
    name = "fake"
    model = "fake-model-1"

    def __init__(self):
        self.responses: list[str] = []
        self.calls: list[tuple[str, str]] = []

    def queue(self, payload) -> None:
        self.responses.append(json.dumps(payload, ensure_ascii=False))

    async def complete(self, system: str, user: str, *, json_mode: bool = True) -> LLMResult:
        self.calls.append((system, user))
        text = self.responses.pop(0) if self.responses else '{"suggestions": []}'
        return LLMResult(text=text, model=self.model, prompt_tokens=120, completion_tokens=60)


class FailingProvider:
    name = "failing"
    model = "failing-model"

    async def complete(self, system: str, user: str, *, json_mode: bool = True) -> LLMResult:
        from app.proactive.provider import ProviderError

        raise ProviderError("provider timeout", "timeout")


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        read_token=READ_TOKEN,
        write_token=WRITE_TOKEN,
        scheduler_enabled=False,
        timezone="Asia/Shanghai",
        ai_enabled=True,
        ai_api_key="test-key",
        ai_model="fake-model-1",
        ai_base_url="http://127.0.0.1:9",
        ai_daily_call_limit=10,
        ai_daily_token_budget=100_000,
        ai_timeout_seconds=5,
        backup_dir=str(tmp_path / "data" / "backups"),
    )


@pytest.fixture()
def provider() -> FakeProvider:
    return FakeProvider()


@pytest.fixture()
def app(settings: Settings, provider: FakeProvider):
    return create_app(settings, provider=provider)


@pytest.fixture()
def client(app):
    with TestClient(app) as test_client:
        test_client.headers.update({"Authorization": f"Bearer {WRITE_TOKEN}"})
        yield test_client


@pytest.fixture()
def read_client(app):
    with TestClient(app) as test_client:
        test_client.headers.update({"Authorization": f"Bearer {READ_TOKEN}"})
        yield test_client


@pytest.fixture()
def ctx(app):
    return app.state.ctx
