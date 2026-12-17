"""Read-only artifact inventory shared by project audits and stopped-workspace backups.

Paths come from hard-coded buckets plus opaque UUIDs, never from user filenames.
Only referenced, committed content is in scope. Scratch space is deliberately absent.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import stat
import sqlite3
from uuid import UUID

BUCKETS = ("originals", "results", "view_artifacts")
QUERIES = (
    ("originals", "SELECT f.id,f.size,f.sha256,f.name,f.version FROM files f", "f"),
    ("results", "SELECT r.id,r.size,r.sha256,r.name,NULL FROM results r JOIN tasks t ON r.task_id=t.id", "t"),
    ("view_artifacts", "SELECT a.id,a.size,a.sha256,a.name,NULL FROM view_export_artifacts a JOIN view_exports v ON a.view_export_id=v.id", "v"),
)


@dataclass(frozen=True)
class Artifact:
    bucket: str
    identifier: str
    size: int
    digest: str
    name: str
    version: int | None

    @property
    def key(self):
        if (self.bucket not in BUCKETS or not isinstance(self.identifier, str)
                or not re.fullmatch(r"[0-9a-f-]{36}", self.identifier)
                or str(UUID(self.identifier)) != self.identifier):
            raise ValueError("Invalid artifact identity")
        return self.bucket + "/" + self.identifier

    def validate(self):
        if (type(self.size) is not int or self.size < 0 or not isinstance(self.digest, str)
                or not re.fullmatch(r"[0-9a-f]{64}", self.digest)):
            raise ValueError("Invalid artifact metadata")
        return self.key


def linked(path: Path) -> bool:
    return path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT != 0


def artifact_path(root: Path, item: Artifact):
    path = root / item.validate()
    if linked(path.parent) or linked(path) or not path.is_file():
        raise ValueError("Unexpected artifact path")
    return path


def inventory(db: sqlite3.Connection, project_id: str | None = None):
    # The caller begins a single transaction; end it before hashing a live project's immutable files.
    for bucket, query, table in QUERIES:
        args = ()
        if project_id is not None:
            query += " WHERE " + table + ".project_id=?"
            args = (project_id,)
        for row in db.execute(query + " ORDER BY 1", args):
            yield Artifact(bucket, *tuple(row))


def project_audit(store, project_id: str):
    with store.connect() as db:
        db.execute("BEGIN")
        if not db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
            return None
        artifacts = list(inventory(db, project_id))
    counts = {name: {"checked": 0, "matched": 0, "bytes_verified": 0} for name in BUCKETS}
    issues = []
    for item in artifacts:
        group = counts[item.bucket]
        group["checked"] += 1
        try:
            path = artifact_path(store.root, item)
            if path.stat().st_size != item.size:
                reason = "size"
            else:
                with path.open("rb") as f:
                    reason = None if hashlib.file_digest(f, "sha256").hexdigest() == item.digest else "sha256"
        except FileNotFoundError:
            reason = "missing"
        except (ValueError, OSError):
            reason = "unreadable"
        if reason is None:
            group["matched"] += 1
            group["bytes_verified"] += item.size
        elif len(issues) < 10:
            issues.append({"bucket": item.bucket, "name": item.name[:200], "version": item.version, "reason": reason})
    total = len(artifacts)
    matched = sum(x["matched"] for x in counts.values())
    return {"algorithm": "sha256", "checked": total, "matched": matched, "failed": total - matched,
            "groups": counts, "issues": issues, "truncated": total - matched > len(issues)}

