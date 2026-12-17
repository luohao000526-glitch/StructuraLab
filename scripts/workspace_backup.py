"""Local, stopped-store backup. Never merge databases or overwrite an existing workspace.

Use only backups you created yourself. Hashes detect accidental corruption, not tampering.
The archive contains the full workspace, including research files, and is NOT encrypted.
"""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile
from uuid import uuid4
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
from apps.api.inventory import BUCKETS, artifact_path, inventory, linked
from apps.api.workspace_lock import workspace_lock
from scripts.manage import config

FORMAT = "structuralab/workspace-backup/v1"
DB = "structuralab.sqlite3"
META = "BACKUP.json"
MAX_BYTES = 128 * 1024**3
MAX_ENTRIES = 250_000
MAX_META = 4096
SCHEMA = 6
TABLES = {"projects", "files", "tasks", "task_logs", "results", "task_inputs",
          "view_exports", "view_export_artifacts", "file_import_sources", "task_reuses"}


@contextmanager
def readonly(path, *, immutable=False):
    if not path.is_file() or linked(path):
        raise ValueError("Missing or linked workspace database")
    uri = path.as_uri() + "?mode=ro" + ("&immutable=1" if immutable else "")
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        yield db


def inspect_db(path):
    with readonly(path, immutable=True) as db:
        schema = db.execute("PRAGMA user_version").fetchone()[0]
        if schema not in (5,SCHEMA):
            raise ValueError("Unsupported workspace schema")
        allowed_tables = TABLES | ({"lab_records"} if schema==SCHEMA else set())
        structure = list(db.execute("SELECT type,name FROM sqlite_master WHERE type IN ('trigger','view','table') AND name NOT LIKE 'sqlite_%'"))
        if set(structure) != {("table", name) for name in allowed_tables}:
            raise ValueError("Unexpected workspace database layout")
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",) or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Workspace database integrity check failed")
        if db.execute("SELECT 1 FROM tasks WHERE status IN ('queued','running','cancelling') LIMIT 1").fetchone():
            raise ValueError("Unfinished tasks. Let them finish or cancel them before backup.")
        if db.execute("SELECT 1 FROM view_exports v LEFT JOIN view_export_artifacts a ON a.view_export_id=v.id GROUP BY v.id HAVING COUNT(a.id)<>3 LIMIT 1").fetchone():
            raise ValueError("Saved view is incomplete")
        projects = db.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
        items = {}
        total = path.stat().st_size
        for item in inventory(db):
            name = item.validate()
            total += item.size
            if name in items or len(items) + 3 > MAX_ENTRIES or total > MAX_BYTES:
                raise ValueError("Invalid or oversized workspace inventory")
            items[name] = item
        return projects, items, total


def transfer(src, dst, size, expected=None):
    count = 0
    digest = hashlib.sha256()
    while chunk := src.read(min(size - count + 1, 1024 * 1024)):
        count += len(chunk)
        if count > size:
            raise ValueError("Unexpected file length")
        digest.update(chunk)
        if dst is not None:
            dst.write(chunk)
    if count != size or (expected is not None and digest.hexdigest() != expected):
        raise ValueError("File integrity check failed; no workspace was replaced")
    return digest.hexdigest()


def unpack(archive, stage, *, verify_only=False):
    """Never extract by archive filenames. Authenticate the inventory against the DB snapshot."""
    with zipfile.ZipFile(archive, "r") as z:
        entries = z.infolist()
        names = set(z.namelist())
        if (len(entries) > MAX_ENTRIES or len(names) != len(entries)
                or not {DB, META} <= names or z.getinfo(META).file_size > MAX_META
                or sum(i.file_size for i in entries) > MAX_BYTES + MAX_META
                or any(i.flag_bits & 1 or i.is_dir() or i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) for i in entries)):
            raise ValueError("Invalid archive inventory or size")
        header = json.loads(z.read(META).decode("utf-8"))
        if (not isinstance(header, dict) or header.get("format") != FORMAT
                or not re.fullmatch(r"[a-f0-9]{64}", str(header.get("database_sha256", "")))):
            raise ValueError("Unsupported backup manifest")
        required = sum(i.file_size for i in entries) if not verify_only else z.getinfo(DB).file_size
        if required + 4 * 1024**2 > shutil.disk_usage(stage).free:
            raise ValueError("Insufficient space for workspace")
        with z.open(DB) as source, (stage / DB).open("xb") as target:
            transfer(source, target, z.getinfo(DB).file_size, header["database_sha256"])
        projects, items, total = inspect_db(stage / DB)
        if names != {DB, META, *items} or header.get("artifacts") != len(items) or header.get("projects") != projects:
            raise ValueError("Archive inventory does not match the workspace database")
        for bucket in BUCKETS:
            (stage / bucket).mkdir()
        for key, item in items.items():
            if z.getinfo(key).file_size != item.size:
                raise ValueError("Artifact size mismatch")
            with z.open(key) as source:
                if verify_only:
                    transfer(source, None, item.size, item.digest)
                else:
                    with (stage / key).open("xb") as target:
                        transfer(source, target, item.size, item.digest)
        return {"projects": projects, "artifacts": len(items), "data_bytes": total}


def create(root, target):
    root = Path(root).resolve(strict=True)
    target = Path(target).absolute()
    if target.parent.resolve().is_relative_to(root) or os.path.lexists(target):
        raise ValueError("Choose a new archive outside the data folder")
    target.parent.mkdir(parents=True, exist_ok=True)
    with workspace_lock(root), tempfile.TemporaryDirectory(prefix=".slab-backup-", dir=target.parent) as temp:
        temp = Path(temp)
        snapshot = temp / DB
        with readonly(root / DB) as source, closing(sqlite3.connect(snapshot)) as db:
            source.backup(db)
            db.execute("PRAGMA journal_mode=DELETE")
        projects, items, total = inspect_db(snapshot)
        if (total > MAX_BYTES or MAX_ENTRIES < len(items) + 2
                or total + snapshot.stat().st_size + 4 * 1024**2 > shutil.disk_usage(temp).free):
            raise ValueError("Workspace exceeds backup limits or free space")
        pending = temp / "pending.zip"
        with zipfile.ZipFile(pending, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as z:
            with snapshot.open("rb") as src, z.open(DB, "w", force_zip64=True) as dst:
                db_hash = transfer(src, dst, snapshot.stat().st_size)
            for key, item in items.items():
                with artifact_path(root, item).open("rb") as src, z.open(key, "w", force_zip64=True) as dst:
                    transfer(src, dst, item.size, item.digest)
            z.writestr(META, json.dumps({"format": FORMAT, "database_sha256": db_hash,
                                        "projects": projects, "artifacts": len(items),
                                        "created_utc": datetime.now(timezone.utc).isoformat()}))
        check = temp / "check"
        check.mkdir()
        stats = unpack(pending, check, verify_only=True)
        # NT rename is atomic within this volume and refuses an existing filename.
        if os.name == "nt":
            pending.rename(target)
        else:
            os.link(pending, target)
        return stats


def restore(archive, target):
    archive = Path(archive).resolve(strict=True)
    target = Path(target).absolute()
    if os.path.lexists(target) or not target.parent.is_dir():
        raise ValueError("Restore requires a NEW data directory. An existing workspace is never overwritten.")
    with tempfile.TemporaryDirectory(prefix=".slab-restore-", dir=target.parent) as temp:
        stage = Path(temp) / "verified"
        stage.mkdir()
        stats = unpack(archive, stage)
        if os.path.lexists(target):
            raise ValueError("Another process created the destination; restore cancelled")
        stage.rename(target)
        return stats


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="action", required=True)
    sub.add_parser("backup").add_argument("--output", type=Path)
    restore_parser = sub.add_parser("restore")
    restore_parser.add_argument("archive", type=Path)
    restore_parser.add_argument("--destination", type=Path)
    sub.add_parser("verify").add_argument("archive", type=Path)
    args = ap.parse_args()
    data = Path(config()["STRUCTURALAB_DATA_DIR"])
    try:
        if args.action == "backup":
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            path = args.output or ROOT / "backups" / f"StructuraLab-{stamp}-{uuid4().hex[:6]}.slab.zip"
            stats = create(data, path)
            print("Backup verified. Private, not encrypted:", path)
        elif args.action == "restore":
            path = args.destination or data
            stats = restore(args.archive, path)
            print("Restored into a new data directory:", path)
        else:
            with tempfile.TemporaryDirectory(prefix="slab-verify-") as tmp:
                stats = unpack(args.archive, Path(tmp), verify_only=True)
        print(json.dumps(stats, sort_keys=True))
        return 0
    except (OSError, ValueError, RuntimeError, sqlite3.Error, zipfile.BadZipFile, EOFError) as e:
        print(f"Workspace operation stopped: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

