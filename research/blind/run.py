"""Replay frozen cases against the backend and score them.

    python research/blind/run.py                      # blind set, no model
    python research/blind/run.py --cases research/blind/selftest --no-verify
    python research/blind/run.py --mode live --max-calls 200   # needs LAB_* env

Writes trace.jsonl, outcomes.csv, summary.json and summary.md into --output
(default artifacts/blind/<mode>-<timestamp>, which git ignores).  Expectations
are loaded only after every replay has finished.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import tempfile
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from harness import ROOT  # noqa: E402  (sets up backend import path)
from harness.cases import load_dir  # noqa: E402
from harness.replay import ModelConfig, replay  # noqa: E402
from harness.score import as_rows, score, summarize  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cases", type=Path, default=HERE / "cases" / "blind")
    parser.add_argument("--mode", choices=("rules", "live"), default="rules")
    parser.add_argument("--max-calls", type=int, default=0, help="hard cap on model calls per case (live)")
    parser.add_argument("--only", nargs="*", help="case ids to run")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--no-verify", action="store_true", help="skip the frozen-manifest check")
    args = parser.parse_args(argv)

    cases = load_dir(args.cases, verify=not args.no_verify)
    if args.only:
        cases = [case for case in cases if case.id in set(args.only)]
    model = ModelConfig.from_env(args.mode, args.max_calls)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    output = args.output or ROOT / "artifacts" / "blind" / f"{args.mode}-{stamp}"
    output.mkdir(parents=True, exist_ok=True)

    # Phase 1: replay. Only stimuli cross this line.
    traces = []
    with tempfile.TemporaryDirectory(prefix="lumora-blind-") as workdir:
        for case in cases:
            started = time.perf_counter()
            trace = replay(case.stimulus, model, Path(workdir))
            trace.usage["wall_seconds"] = round(time.perf_counter() - started, 2)
            traces.append(trace)
            print(f"replayed {case.id}: {len(trace.observations)} checkpoints, {len(trace.errors)} errors", file=sys.stderr)

    # Phase 2: score.
    expectations = {case.id: case.expect for case in cases}
    outcomes = []
    for trace in traces:
        outcomes.extend(score(trace, expectations[trace.case_id]))
    summary = summarize(outcomes, {case.id: case.tags for case in cases})
    summary.update(
        mode=args.mode,
        case_dir=str(args.cases.resolve().relative_to(ROOT)) if args.cases.resolve().is_relative_to(ROOT) else str(args.cases),
        model_calls=sum(t.usage["model_calls"] for t in traces),
        prompt_tokens=sum(t.usage["prompt_tokens"] for t in traces),
        completion_tokens=sum(t.usage["completion_tokens"] for t in traces),
        harness_errors=sum(len(t.errors) for t in traces),
        median_today_ms=_median([o.latency_ms for t in traces for o in t.observations]),
    )

    with (output / "trace.jsonl").open("w", encoding="utf-8") as fh:
        for trace in traces:
            fh.write(json.dumps(asdict(trace), ensure_ascii=False) + "\n")
    rows = as_rows(outcomes)
    with (output / "outcomes.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (output / "summary.md").write_text(_markdown(summary, rows, cases, traces), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"written to {output}", file=sys.stderr)
    return 0


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else round((ordered[mid - 1] + ordered[mid]) / 2, 1)


def _markdown(summary, rows, cases, traces) -> str:
    titles = {case.id: case.title for case in cases}
    lines = [
        f"# Blind replay · {summary['mode']}",
        "",
        f"- cases {summary['cases_passed']}/{summary['cases']}, checkpoints "
        f"{summary['checkpoints_passed']}/{summary['checkpoints']}, expectations "
        f"{summary['expectations_passed']}/{summary['expectations']}",
        f"- failures: {summary['failures'] or 'none'}",
        f"- model calls {summary['model_calls']}, tokens {summary['prompt_tokens']}+{summary['completion_tokens']}, "
        f"harness errors {summary['harness_errors']}, median today view {summary['median_today_ms']} ms",
        "",
        "| tag | cases passed |",
        "|---|---|",
        *[f"| {tag} | {value} |" for tag, value in summary["by_tag"].items()],
        "",
        "## Failures",
        "",
        "| case | check | at | expectation | outcome | observed |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        if row["passed"]:
            continue
        lines.append(
            f"| {row['case_id']} {titles.get(row['case_id'], '')} | {row['check']} | {row['at'][:16]} | "
            f"{row['side']}: `{row['match']}` | {row['outcome']} | {row['detail'].replace('|', '/')} |"
        )
    errors = [(t.case_id, e) for t in traces for e in t.errors]
    if errors:
        lines += ["", "## Harness errors", ""] + [f"- {cid}: {err}" for cid, err in errors]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
