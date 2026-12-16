"""Self-tests for the blind replay harness (not for the system under test).

Run from the repository root with the backend environment active:

    python -m pytest research/blind/tests -q
"""

from __future__ import annotations

import asyncio
import dataclasses
import inspect
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import harness  # noqa: E402,F401  (puts backend on sys.path)
import app.services.records as records_module  # noqa: E402
import app.timeutil as timeutil  # noqa: E402
from harness.cases import CaseError, Expectation, Stimulus, Step, load, load_dir, split, write_manifest  # noqa: E402
from harness.clock import ORIGINAL, FixedClock  # noqa: E402
from harness.meter import Meter, Metering  # noqa: E402
from harness.replay import ModelConfig, Observation, Trace, _tick_times, build_settings, replay  # noqa: E402
from harness.score import score  # noqa: E402

TZ = ZoneInfo("Asia/Shanghai")
SELFTEST = HERE / "selftest"
BLIND = HERE / "cases" / "blind"


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=TZ)


# -- separation of stimulus and expectations --------------------------------
def test_stimulus_carries_no_expectations():
    case = load(SELFTEST / "S01-weekday-plan.yaml")
    stimulus, expect = split(case)
    assert {f.name for f in dataclasses.fields(Stimulus)} == {"case_id", "steps"}
    step_fields = {f.name for f in dataclasses.fields(Step)}
    assert not step_fields & {"expect", "present", "absent", "why", "tags", "sources"}
    assert "before" in expect and isinstance(expect["before"], Expectation)
    params = inspect.signature(replay).parameters
    assert list(params) == ["stimulus", "model", "workdir"]


def test_blind_set_is_frozen_and_valid():
    cases = load_dir(BLIND)
    assert len(cases) >= 20
    assert all(case.expect for case in cases)


def test_manifest_detects_tampering(tmp_path):
    for path in SELFTEST.glob("*.yaml"):
        shutil.copy(path, tmp_path / path.name)
    write_manifest(tmp_path)
    load_dir(tmp_path)
    target = tmp_path / "S01-weekday-plan.yaml"
    target.write_text(target.read_text(encoding="utf-8").replace("报名材料", "报名资料"), encoding="utf-8")
    with pytest.raises(CaseError, match="frozen cases changed"):
        load_dir(tmp_path)


@pytest.mark.parametrize(
    "body, message",
    [
        ("steps: [{at: '2027-01-02 09:00', op: check, key: c}, {at: '2027-01-01 09:00', op: check, key: d}]", "chronological"),
        ("steps: [{at: '2027-01-01 09:00', op: edit, key: r9, text: x}]", "unknown record"),
        ("steps: [{at: '2027-01-01 09:00', op: check, key: c}]\nexpect: {c: {absent: [{match: x, kind: nope}]}}", "kind"),
        ("steps: [{at: '2027-01-01 09:00', op: downtime, until: '2027-01-01 12:00'}, "
         "{at: '2027-01-01 10:00', op: check, key: c}]\nexpect: {c: {absent: [{match: x, kind: stale}]}}", "inside downtime"),
    ],
)
def test_invalid_cases_are_rejected(tmp_path, body, message):
    path = tmp_path / "bad.yaml"
    path.write_text("id: X\n" + body + "\n", encoding="utf-8")
    with pytest.raises(CaseError, match=message):
        load(path)


# -- clock and scheduler ticks ---------------------------------------------
def test_clock_patches_and_restores():
    moment = at("2027-03-01 09:00")
    with FixedClock(moment) as clock:
        assert records_module.now_utc() == moment
        assert timeutil.today_local().isoformat() == "2027-03-01"
        clock.set(moment + timedelta(days=1))
        assert records_module.now_utc() == moment + timedelta(days=1)
        with pytest.raises(ValueError):
            clock.set(moment)
    assert records_module.now_utc is ORIGINAL
    assert timeutil.now_utc is ORIGINAL


def test_ticks_fire_daily_plan_and_skip_downtime():
    ticks = _tick_times(at("2027-03-01 21:00"), at("2027-03-03 09:45"), [])
    assert ticks == [at("2027-03-02 06:00"), at("2027-03-03 06:00"), at("2027-03-03 09:30")]
    down = [(at("2027-03-02 23:00"), at("2027-03-03 08:40"))]
    ticks = _tick_times(at("2027-03-01 21:00"), at("2027-03-03 09:45"), down)
    assert ticks == [at("2027-03-02 06:00"), at("2027-03-03 08:40"), at("2027-03-03 09:30")]


# -- model metering --------------------------------------------------------
def test_meter_refuses_when_down_or_capped():
    import app.services.classifier as classifier_module

    meter = Meter(max_calls=0)

    async def attempt():
        async with classifier_module.httpx.AsyncClient() as client:
            await client.post("http://127.0.0.1:9/v1/chat/completions", json={})

    with Metering(meter):
        with pytest.raises(httpx.ConnectError, match="cap"):
            asyncio.run(attempt())
        meter.max_calls, meter.down = 5, True
        with pytest.raises(httpx.ConnectError, match="outage"):
            asyncio.run(attempt())
    assert meter.calls == 0 and meter.refused == 2
    assert classifier_module.httpx is httpx


def test_settings_ignore_user_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("LUMORA_CLASSIFIER_MIN_CONFIDENCE", "0.01")
    monkeypatch.setenv("LUMORA_PLANNER_LOOKBACK_DAYS", "99")
    settings = build_settings(tmp_path, ModelConfig())
    assert settings.classifier_min_confidence == 0.6
    assert settings.planner_lookback_days == 7
    assert not settings.classifier_enabled and settings.planner_enabled


# -- scoring ---------------------------------------------------------------
def _trace(items):
    trace = Trace(case_id="T", mode="rules", records={"r1": "rec_1", "r2": "rec_2"})
    trace.observations.append(Observation(check="c", at="2027-01-01T07:00", items=items, latency_ms=1))
    return trace


def _item(id_, title, status="pending", sources=("rec_1",)):
    return {"id": id_, "title": title, "status": status, "source_ids": list(sources)}


@pytest.mark.parametrize(
    "items, present, absent, outcomes",
    [
        ([_item("a", "交水电费")], [{"match": "水电费", "sources": ["r1"]}], [], ["hit"]),
        ([], [{"match": "水电费"}], [], ["missed"]),
        ([_item("a", "交水电费", "done")], [{"match": "水电费"}], [], ["false_done"]),
        ([_item("a", "交水电费")], [{"match": "水电费", "status": "done"}], [], ["missed_completion"]),
        ([_item("a", "交水电费"), _item("b", "水电费")], [{"match": "水电费"}], [], ["duplicate"]),
        ([_item("a", "交水电费")], [{"match": "水电费", "sources": ["r2"]}], [], ["evidence_gap"]),
        ([_item("a", "取快递，买猫粮")], [{"match": "快递"}, {"match": "猫粮"}], [], ["hit", "merged"]),
        ([_item("a", "改版日志")], [], [{"match": "改版", "kind": "premature"}], ["premature"]),
        ([_item("a", "改版日志", "done")], [], [{"match": "改版", "kind": "revived", "status": "pending"}], ["ok"]),
    ],
)
def test_score_outcomes(items, present, absent, outcomes):
    result = score(_trace(items), {"c": Expectation(present=tuple(present), absent=tuple(absent))})
    assert [o.outcome for o in result] == outcomes


# -- end to end ------------------------------------------------------------
def test_selftest_cases_pass_end_to_end(tmp_path):
    for case in load_dir(SELFTEST, verify=False):
        trace = replay(case.stimulus, ModelConfig(), tmp_path)
        assert trace.errors == []
        assert trace.usage["model_calls"] == 0
        failed = [o for o in score(trace, case.expect) if not o.passed]
        assert failed == [], failed
