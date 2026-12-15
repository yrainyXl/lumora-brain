"""Operational CLI: backup, verify, restore, reindex, seed, status.

Usage (inside the container):
    python -m app.cli status
    python -m app.cli backup [--label manual]
    python -m app.cli verify-backup --archive /data/backups/xxx.tar.gz
    python -m app.cli restore --archive ... --target /data/restore-test
    python -m app.cli reindex
    python -m app.cli seed-goals
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import get_settings
from .context import build_context
from .services.consistency import reindex, verify_consistency
from .timeutil import now_utc


def _ctx():
    settings = get_settings()
    return build_context(settings)


def cmd_status(_args) -> int:
    ctx = _ctx()
    counts = {
        "records": int(ctx.db.scalar("SELECT count(*) FROM records WHERE deleted_at IS NULL") or 0),
        "goals": int(ctx.db.scalar("SELECT count(*) FROM goals") or 0),
        "pending_reminders": ctx.reminders.unresolved_count(),
        "reviews": int(ctx.db.scalar("SELECT count(*) FROM reviews") or 0),
        "ai_suggestions": int(ctx.db.scalar("SELECT count(*) FROM ai_suggestions") or 0),
        "devices": int(ctx.db.scalar("SELECT count(*) FROM devices WHERE revoked_at IS NULL") or 0),
    }
    print(
        json.dumps(
            {
                "time": now_utc().isoformat(),
                "data_dir": str(ctx.settings.data_dir),
                "db": str(ctx.settings.db_path),
                "brain_dir": str(ctx.settings.brain_dir),
                "fts": ctx.search.fts_enabled,
                "ai_enabled": ctx.engine.enabled(),
                "apns_enabled": ctx.settings.apns_enabled,
                "counts": counts,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def cmd_backup(args) -> int:
    ctx = _ctx()
    manifest = ctx.backup.create(label=args.label)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


def cmd_list_backups(_args) -> int:
    ctx = _ctx()
    print(json.dumps(ctx.backup.list(), ensure_ascii=False, indent=2))
    return 0


def cmd_verify_backup(args) -> int:
    ctx = _ctx()
    archive = Path(args.archive)
    expected = None
    sidecar = archive.with_name(archive.name.replace(".tar.gz", ".manifest.json"))
    if sidecar.exists():
        expected = json.loads(sidecar.read_text(encoding="utf-8")).get("archive_sha256")
    result = ctx.backup.verify(archive, expected)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if (result["sha256_ok"] and result["has_db"] and result["has_brain"]) else 1


def cmd_restore(args) -> int:
    ctx = _ctx()
    target = Path(args.target)
    result = ctx.backup.restore(Path(args.archive), target)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("sqlite_integrity") == "ok" and result.get("brain_dir_ok") else 1


def cmd_reindex(_args) -> int:
    ctx = _ctx()
    print(json.dumps(reindex(ctx), ensure_ascii=False, indent=2))
    return 0


def cmd_verify(_args) -> int:
    ctx = _ctx()
    report = verify_consistency(ctx)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def cmd_ensure_practice(_args) -> int:
    """Ensure today's morning plan library (fixed items + next actions + AI tasks)."""
    ctx = _ctx()
    import asyncio

    print(json.dumps(asyncio.run(ctx.planner.ensure_daily_plan()), ensure_ascii=False, indent=2))
    return 0


def cmd_supersede_legacy(_args) -> int:
    ctx = _ctx()
    print(json.dumps(ctx.planner.supersede_legacy(), ensure_ascii=False, indent=2))
    return 0


def cmd_refresh_plan(args) -> int:
    """Targeted, dry-run-first refresh of plan extraction and generated tasks.

    Never reads or prints user content. Default is dry-run; pass --apply to
    invalidate one record's extraction cache, ignore its pending plan tasks and
    reopen any completion evidence tied to that record.
    """
    ctx = _ctx()
    record_id = args.record_id
    if ctx.db.query_one("SELECT 1 FROM records WHERE id = ?", (record_id,)) is None:
        print(json.dumps({"error": "record_not_found"}, ensure_ascii=False))
        return 2
    extraction = ctx.db.scalar(
        "SELECT count(*) FROM plan_extractions WHERE record_id = ?", (record_id,)
    )
    pending = len(
        [
            row for row in ctx.db.query(
                "SELECT id, source_ids FROM reminders WHERE status = 'pending' "
                "AND meta LIKE '%plan_task%'"
            )
            if record_id in (row.get("source_ids") or "")
        ]
    )
    completions = ctx.db.scalar(
        "SELECT count(*) FROM task_completions WHERE record_id = ?", (record_id,)
    )
    result = {
        "record_id": record_id,
        "dry_run": not args.apply,
        "extraction_cache_rows": extraction,
        "pending_generated_tasks": pending,
        "completion_evidence_rows": completions,
    }
    if args.apply:
        ctx.planner.invalidate_plan_record(record_id)
        ctx.planner.recompute_record(record_id)
        result["applied"] = True
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_seed_goals(_args) -> int:
    from .schemas import GoalCreate

    ctx = _ctx()
    seeds = [
        {
            "type": "short",
            "title": "缩短行动延迟",
            "background": "观察想法转化为行动的过程，逐步改善行动延迟。",
            "next_action": "记录一次“想法出现到开始行动”的间隔。",
            "review_cycle_days": 7,
        },
        {
            "type": "project",
            "title": "建设并实践个人第二大脑",
            "background": "验证记录、主动提醒、目标跟进和复盘能否形成稳定的反馈闭环。",
            "next_action": "连续使用七天，每天至少一条真实记录。",
            "review_cycle_days": 7,
        },
        {
            "type": "long",
            "title": "建立长期稳定的内在秩序",
            "background": "通过记录、思考、实践和反馈，逐渐建立适合自己的长期成长方式。",
            "next_action": "",
            "review_cycle_days": 30,
        },
    ]
    created = []
    for seed in seeds:
        existing = ctx.db.query_one("SELECT id FROM goals WHERE title = ?", (seed["title"],))
        if existing:
            continue
        goal, _ = ctx.goals.create(GoalCreate(**seed), actor="seed")
        created.append(goal["id"])
    print(json.dumps({"created": created, "skipped": len(seeds) - len(created)}, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lumora", description="Lumora Brain operations")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="show counts and configuration state")
    backup = sub.add_parser("backup", help="create a checksummed backup archive")
    backup.add_argument("--label", default=None)
    sub.add_parser("list-backups", help="list available backups")
    verify = sub.add_parser("verify-backup", help="verify archive checksum and contents")
    verify.add_argument("--archive", required=True)
    restore = sub.add_parser("restore", help="restore an archive into an empty directory")
    restore.add_argument("--archive", required=True)
    restore.add_argument("--target", required=True)
    sub.add_parser("reindex", help="rebuild FTS index and markdown mirror")
    sub.add_parser("verify", help="check SQLite <-> Markdown consistency and FTS row count")
    sub.add_parser("ensure-practice", help="ensure today's morning plan library")
    sub.add_parser("supersede-legacy", help="hide legacy evening practice reminders without deleting")
    refresh = sub.add_parser(
        "refresh-plan", help="dry-run/refresh one record's plan cache and generated tasks"
    )
    refresh.add_argument("--record-id", required=True)
    refresh.add_argument("--apply", action="store_true")
    sub.add_parser("seed-goals", help="insert the three initial goals once")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = {
        "status": cmd_status,
        "backup": cmd_backup,
        "list-backups": cmd_list_backups,
        "verify-backup": cmd_verify_backup,
        "restore": cmd_restore,
        "reindex": cmd_reindex,
        "verify": cmd_verify,
        "ensure-practice": cmd_ensure_practice,
        "supersede-legacy": cmd_supersede_legacy,
        "refresh-plan": cmd_refresh_plan,
        "seed-goals": cmd_seed_goals,
    }[args.command]
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())
