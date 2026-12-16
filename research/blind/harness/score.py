"""Score observations against expectations, after the replay has finished.

Outcome categories (one per expectation entry):

* ``hit``               present item found with the right status and sources
* ``missed``            expected pending reminder absent (漏提醒)
* ``missed_completion`` expected done, still pending (漏勾)
* ``false_done``        expected pending, already done (错勾)
* ``duplicate``         more than one item matches one expectation (重复提醒)
* ``merged``            the only matching item already satisfied another expectation
                        of the same checkpoint: separate actions were merged into one
* ``evidence_gap``      right item, but a required source record is not cited (证据覆盖)
* ``premature`` / ``revived`` / ``false_task`` / ``stale`` / ...  an ``absent``
  entry matched; the case names which failure it represents (提前、失效决策复活…)
* ``ok``                an ``absent`` entry correctly did not match
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass
from typing import Any

from .cases import Expectation
from .replay import Trace

PASS = {"hit", "ok"}


@dataclass
class Outcome:
    case_id: str
    check: str
    at: str
    side: str  # present | absent
    match: str
    outcome: str
    detail: str
    why: str

    @property
    def passed(self) -> bool:
        return self.outcome in PASS


def _matches(pattern: str, items: list[dict[str, Any]], status: str = "any") -> list[dict[str, Any]]:
    regex = re.compile(pattern)
    return [
        item for item in items
        if regex.search(item.get("title") or "") and (status == "any" or item.get("status") == status)
    ]


def _brief(items: list[dict[str, Any]]) -> str:
    return "; ".join(f"[{i.get('status')}] {i.get('title')}" for i in items) or "(none)"


def score(trace: Trace, expect: dict[str, Expectation]) -> list[Outcome]:
    by_check = {obs.check: obs for obs in trace.observations}
    reverse_records = {rid: key for key, rid in trace.records.items()}
    outcomes: list[Outcome] = []
    for check, expectation in expect.items():
        obs = by_check.get(check)
        items = obs.items if obs else []
        at = obs.at if obs else ""
        error = (obs.error if obs else "no observation") or ""
        claimed: set[str] = set()  # one reminder satisfies at most one expectation
        for item in expectation.present:
            pattern = item["match"]
            want = item.get("status", "pending")
            found = _matches(pattern, items)
            same = [i for i in found if i.get("status") == want]
            free = [i for i in same if i.get("id") not in claimed]
            if error:
                result, detail = "missed", error
            elif not found:
                result, detail = ("missed_completion" if want == "done" else "missed"), _brief(items)
            elif not same:
                result = "false_done" if want == "pending" else "missed_completion"
                detail = _brief(found)
            elif not free:
                result, detail = "merged", _brief(same)
            elif len(free) > 1:
                result, detail = "duplicate", _brief(free)
            else:
                claimed.add(free[0].get("id"))
                cited = {reverse_records.get(sid, sid) for sid in free[0].get("source_ids") or []}
                need = set(item.get("sources") or [])
                if need - cited:
                    result = "evidence_gap"
                    detail = f"cites {sorted(cited)}, needs {sorted(need)}"
                else:
                    result, detail = "hit", _brief(free)
            outcomes.append(Outcome(trace.case_id, check, at, "present", pattern, result, detail, expectation.why))
        for item in expectation.absent:
            pattern = item["match"]
            found = _matches(pattern, items, item.get("status", "any"))
            result = item["kind"] if found else "ok"
            outcomes.append(
                Outcome(trace.case_id, check, at, "absent", pattern, result, _brief(found), expectation.why)
            )
    return outcomes


def summarize(outcomes: list[Outcome], cases: dict[str, tuple[str, ...]]) -> dict[str, Any]:
    by_case: dict[str, list[Outcome]] = {}
    for outcome in outcomes:
        by_case.setdefault(outcome.case_id, []).append(outcome)
    failures = Counter(o.outcome for o in outcomes if not o.passed)
    tags: dict[str, list[int]] = {}
    for case_id, items in by_case.items():
        passed = all(o.passed for o in items)
        for tag in cases.get(case_id, ()):
            bucket = tags.setdefault(tag, [0, 0])
            bucket[0] += int(passed)
            bucket[1] += 1
    return {
        "cases": len(by_case),
        "cases_passed": sum(all(o.passed for o in items) for items in by_case.values()),
        "expectations": len(outcomes),
        "expectations_passed": sum(o.passed for o in outcomes),
        "checkpoints": len({(o.case_id, o.check) for o in outcomes}),
        "checkpoints_passed": sum(
            all(o.passed for o in outcomes if (o.case_id, o.check) == key)
            for key in {(o.case_id, o.check) for o in outcomes}
        ),
        "failures": dict(sorted(failures.items())),
        "by_tag": {tag: f"{p}/{n}" for tag, (p, n) in sorted(tags.items())},
    }


def as_rows(outcomes: list[Outcome]) -> list[dict[str, Any]]:
    return [asdict(o) | {"passed": o.passed} for o in outcomes]
