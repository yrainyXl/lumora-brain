"""Backup & restore: SQLite online backup + Markdown tree, checksummed archive."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import tarfile
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..timeutil import iso, now_utc

if TYPE_CHECKING:  # pragma: no cover
    from ..context import AppContext


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class BackupService:
    def __init__(self, ctx: "AppContext"):
        self.ctx = ctx
        self.settings = ctx.settings
        self.backup_dir = Path(self.settings.backup_dir)

    def create(self, label: str | None = None) -> dict[str, Any]:
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = now_utc().strftime("%Y%m%dT%H%M%SZ")
        name = f"lumora-brain-{stamp}" + (f"-{label}" if label else "")
        work = Path(tempfile.mkdtemp(prefix="lumora-backup-", dir=str(self.backup_dir)))
        try:
            db_copy = work / "lumora.sqlite3"
            self.ctx.db.backup_to(db_copy)
            brain_copy = work / "brain-data"
            if self.settings.brain_dir.exists():
                shutil.copytree(self.settings.brain_dir, brain_copy)
            integrity = self._sqlite_integrity(db_copy)
            manifest = {
                "created_at": iso(now_utc()),
                "label": label or "",
                "schema_version": 1,
                "db_sha256": _sha256(db_copy),
                "sqlite_integrity": integrity,
                "counts": self._counts(),
                "brain_files": self._count_files(brain_copy),
            }
            (work / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            archive = self.backup_dir / f"{name}.tar.gz"
            tmp_archive = self.backup_dir / f".{name}.tar.gz.tmp"
            with tarfile.open(tmp_archive, "w:gz") as tar:
                for item in sorted(work.iterdir()):
                    tar.add(item, arcname=item.name)
            tmp_archive.replace(archive)
            manifest.update(
                {
                    "archive": archive.name,
                    "archive_sha256": _sha256(archive),
                    "archive_bytes": archive.stat().st_size,
                }
            )
            sidecar = self.backup_dir / f"{name}.manifest.json"
            sidecar.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            self._prune()
            return manifest
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def list(self) -> list[dict[str, Any]]:
        items = []
        for manifest in sorted(self.backup_dir.glob("*.manifest.json"), reverse=True):
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            items.append(
                {
                    "archive": data.get("archive"),
                    "created_at": data.get("created_at"),
                    "bytes": data.get("archive_bytes"),
                    "sha256": data.get("archive_sha256"),
                    "counts": data.get("counts", {}),
                }
            )
        return items

    @staticmethod
    def verify(archive: Path, expected_sha256: str | None = None) -> dict[str, Any]:
        archive = Path(archive)
        digest = _sha256(archive)
        result: dict[str, Any] = {
            "archive": archive.name,
            "sha256": digest,
            "sha256_ok": expected_sha256 is None or digest == expected_sha256,
            "entries": 0,
            "has_db": False,
            "has_brain": False,
        }
        with tarfile.open(archive, "r:gz") as tar:
            names = tar.getnames()
        result["entries"] = len(names)
        result["has_db"] = any(name.endswith("lumora.sqlite3") for name in names)
        result["has_brain"] = any("brain-data" in name for name in names)
        return result

    def restore(self, archive: Path, target_dir: Path) -> dict[str, Any]:
        """Restore into an empty directory; never touches the live data directory."""
        target_dir = Path(target_dir).resolve()
        if target_dir.exists() and any(target_dir.iterdir()):
            raise ValueError("restore target must be empty")
        target_dir.mkdir(parents=True, exist_ok=True)
        with tarfile.open(Path(archive), "r:gz") as tar:
            for member in tar.getmembers():
                member_path = (target_dir / member.name).resolve()
                if not str(member_path).startswith(str(target_dir)):
                    raise ValueError("unsafe archive member path")
            tar.extractall(target_dir, filter="data")
        db_path = target_dir / "lumora.sqlite3"
        brain_path = target_dir / "brain-data"
        integrity = self._sqlite_integrity(db_path) if db_path.exists() else "missing"
        return {
            "target": str(target_dir),
            "sqlite_integrity": integrity,
            "brain_dir_ok": brain_path.exists(),
            "records": self._count_records(db_path) if db_path.exists() else 0,
        }

    # -- internals ---------------------------------------------------------
    @staticmethod
    def _sqlite_integrity(path: Path) -> str:
        if not path.exists():
            return "missing"
        conn = sqlite3.connect(path)
        try:
            row = conn.execute("PRAGMA integrity_check").fetchone()
            return str(row[0]) if row else "unknown"
        finally:
            conn.close()

    @staticmethod
    def _count_records(path: Path) -> int:
        try:
            conn = sqlite3.connect(path)
            try:
                return int(conn.execute("SELECT count(*) FROM records").fetchone()[0])
            finally:
                conn.close()
        except sqlite3.Error:
            return 0

    def _counts(self) -> dict[str, int]:
        db = self.ctx.db
        return {
            "records": int(db.scalar("SELECT count(*) FROM records WHERE deleted_at IS NULL") or 0),
            "goals": int(db.scalar("SELECT count(*) FROM goals") or 0),
            "reminders": int(db.scalar("SELECT count(*) FROM reminders") or 0),
            "reviews": int(db.scalar("SELECT count(*) FROM reviews") or 0),
            "ai_suggestions": int(db.scalar("SELECT count(*) FROM ai_suggestions") or 0),
        }

    @staticmethod
    def _count_files(path: Path) -> int:
        if not path.exists():
            return 0
        return sum(1 for item in path.rglob("*") if item.is_file())

    def _prune(self) -> None:
        archives = sorted(self.backup_dir.glob("lumora-brain-*.tar.gz"))
        keep = max(1, int(self.settings.backup_retention))
        for old in archives[:-keep]:
            try:
                old.unlink()
                sidecar = old.with_name(old.name.replace(".tar.gz", ".manifest.json"))
                if sidecar.exists():
                    sidecar.unlink()
            except OSError:  # pragma: no cover
                pass
