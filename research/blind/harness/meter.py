"""Model call metering, call caps and simulated outages.

The classifier and plan extractor each open ``httpx.AsyncClient`` and post to
an OpenAI-compatible ``/chat/completions``.  The harness swaps the ``httpx``
name in those two modules for a shim whose client counts calls, latency and
token usage, enforces a hard call cap and can simulate the provider being
down.  Prompts are never stored, only their sizes.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from types import SimpleNamespace

import httpx

import app.services.classifier as classifier_module
import app.services.planner as planner_module

TARGETS = (classifier_module, planner_module)


@dataclass
class Meter:
    max_calls: int = 0  # 0 = no model calls allowed at all
    down: bool = False
    calls: int = 0
    refused: int = 0
    failures: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    seconds: float = 0.0
    by_endpoint: dict[str, int] = field(default_factory=dict)

    def snapshot(self) -> dict[str, float | int]:
        return {
            "model_calls": self.calls,
            "model_refused": self.refused,
            "model_failures": self.failures,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "model_seconds": round(self.seconds, 3),
        }


def _client_class(meter: Meter, owner: str):
    class MeteredClient(httpx.AsyncClient):
        async def post(self, url, *args, **kwargs):  # type: ignore[override]
            if meter.down:
                meter.refused += 1
                raise httpx.ConnectError("simulated model outage")
            if meter.calls >= meter.max_calls:
                meter.refused += 1
                raise httpx.ConnectError("harness model call cap reached")
            meter.calls += 1
            meter.by_endpoint[owner] = meter.by_endpoint.get(owner, 0) + 1
            started = time.perf_counter()
            try:
                response = await super().post(url, *args, **kwargs)
            except httpx.HTTPError:
                meter.failures += 1
                raise
            finally:
                meter.seconds += time.perf_counter() - started
            if response.status_code != 200:
                meter.failures += 1
                return response
            try:
                usage = response.json().get("usage") or {}
                meter.prompt_tokens += int(usage.get("prompt_tokens") or 0)
                meter.completion_tokens += int(usage.get("completion_tokens") or 0)
            except (ValueError, AttributeError, TypeError):
                pass
            return response

    return MeteredClient


class Metering:
    """Context manager installing the shim into the model-calling modules."""

    def __init__(self, meter: Meter):
        self.meter = meter
        self._saved: list[tuple[object, object]] = []

    def __enter__(self) -> Meter:
        for module in TARGETS:
            shim = SimpleNamespace(
                AsyncClient=_client_class(self.meter, module.__name__.rsplit(".", 1)[-1]),
                TimeoutException=httpx.TimeoutException,
                HTTPError=httpx.HTTPError,
            )
            self._saved.append((module, module.httpx))
            module.httpx = shim  # type: ignore[attr-defined]
        return self.meter

    def __exit__(self, *exc) -> None:
        for module, original in self._saved:
            module.httpx = original  # type: ignore[attr-defined]
        self._saved.clear()
