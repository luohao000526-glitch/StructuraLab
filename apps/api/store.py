"""SQLite metadata and immutable, UUID-addressed original file storage."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

IMPORT_SOURCE_FIELDS = ("provider", "requested_id", "canonical_id", "entry_id", "url", "retrieved_at",
                        "sha256", "size", "etag", "last_modified")


def _file_record(row, source=None) -> dict:
    result = dict(row)
    result["validation"] = json.loads(result["validation"])
    if source is not None:
        result["import_source"] = dict(source)
    return result


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.originals = self.root / "originals"
        self.results = self.root / "results"
        self.view_artifacts = self.root / "view_artifacts"
        self.scratch = self.root / "scratch"
        self.database = self.root / "structuralab.sqlite3"

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.database, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self):
        self.originals.mkdir(parents=True, exist_ok=True)
        self.results.mkdir(parents=True, exist_ok=True)
        self.view_artifacts.mkdir(parents=True, exist_ok=True)
        self.scratch.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            if connection.execute("PRAGMA user_version").fetchone()[0] > 6:
                raise RuntimeError("This database was created by a newer StructuraLab version")
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS files (
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id), name TEXT NOT NULL,
                    format TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL, created_at TEXT NOT NULL,
                    version INTEGER NOT NULL, source_type TEXT NOT NULL, validation TEXT NOT NULL,
                    UNIQUE(project_id, name, version)
                );
                CREATE INDEX IF NOT EXISTS ix_files_project_created ON files(project_id, created_at);
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
                    file_id TEXT NOT NULL REFERENCES files(id), tool_id TEXT NOT NULL, tool_version TEXT NOT NULL,
                    input_sha256 TEXT NOT NULL, parameters TEXT NOT NULL, status TEXT NOT NULL,
                    created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT, error TEXT
                );
                CREATE TABLE IF NOT EXISTS task_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL REFERENCES tasks(id),
                    timestamp TEXT NOT NULL, level TEXT NOT NULL, message TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS results (
                    id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES tasks(id), name TEXT NOT NULL,
                    size INTEGER NOT NULL, sha256 TEXT NOT NULL, kind TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS task_inputs (
                    task_id TEXT NOT NULL REFERENCES tasks(id), role TEXT NOT NULL,
                    file_id TEXT NOT NULL REFERENCES files(id), sha256 TEXT NOT NULL,
                    PRIMARY KEY(task_id, role)
                );
                CREATE INDEX IF NOT EXISTS ix_tasks_queue ON tasks(status, created_at);
                CREATE INDEX IF NOT EXISTS ix_tasks_project ON tasks(project_id, created_at);
                CREATE INDEX IF NOT EXISTS ix_logs_task ON task_logs(task_id, id);
                CREATE INDEX IF NOT EXISTS ix_results_task ON results(task_id);
            """)
            connection.execute("BEGIN IMMEDIATE")
            result_columns = {row["name"] for row in connection.execute("PRAGMA table_info(results)")}
            if "media_type" not in result_columns:
                connection.execute("ALTER TABLE results ADD COLUMN media_type TEXT")
            connection.execute("""CREATE TABLE IF NOT EXISTS view_exports (
                id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
                title TEXT NOT NULL, created_at TEXT NOT NULL, capture_id TEXT NOT NULL,
                source_kind TEXT NOT NULL CHECK(source_kind IN ('original','prepared')),
                source_file_id TEXT NOT NULL REFERENCES files(id),
                source_result_id TEXT REFERENCES results(id), state TEXT NOT NULL,
                UNIQUE(project_id,capture_id),
                CHECK((source_kind='original' AND source_result_id IS NULL)
                   OR (source_kind='prepared' AND source_result_id IS NOT NULL))
            )""")
            connection.execute("""CREATE TABLE IF NOT EXISTS view_export_artifacts (
                id TEXT PRIMARY KEY, view_export_id TEXT NOT NULL REFERENCES view_exports(id),
                name TEXT NOT NULL CHECK(name IN ('view.png','view-state.json','provenance.json')),
                size INTEGER NOT NULL, sha256 TEXT NOT NULL, media_type TEXT NOT NULL,
                UNIQUE(view_export_id,name)
            )""")
            connection.execute("CREATE INDEX IF NOT EXISTS ix_views_project ON view_exports(project_id,created_at)")
            connection.execute("""CREATE TABLE IF NOT EXISTS file_import_sources (
                file_id TEXT PRIMARY KEY REFERENCES files(id),
                project_id TEXT NOT NULL REFERENCES projects(id), request_id TEXT NOT NULL,
                provider TEXT NOT NULL CHECK(provider='rcsb_pdb'), requested_id TEXT NOT NULL,
                canonical_id TEXT NOT NULL, entry_id TEXT NOT NULL, url TEXT NOT NULL,
                retrieved_at TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL,
                etag TEXT, last_modified TEXT, UNIQUE(project_id,request_id)
            )""")
            connection.execute("""CREATE TABLE IF NOT EXISTS task_reuses (
                task_id TEXT PRIMARY KEY REFERENCES tasks(id),
                source_task_id TEXT NOT NULL REFERENCES tasks(id),
                project_id TEXT NOT NULL REFERENCES projects(id), request_id TEXT NOT NULL,
                request_fingerprint TEXT NOT NULL, source_snapshot TEXT NOT NULL,
                created_at TEXT NOT NULL, UNIQUE(project_id,request_id)
            )""")
            connection.execute("""CREATE TABLE IF NOT EXISTS lab_records (
                id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
                kind TEXT NOT NULL CHECK(kind IN ('comparison','plate')),
                title TEXT NOT NULL, created_at TEXT NOT NULL, task_id TEXT REFERENCES tasks(id),
                descriptor TEXT NOT NULL CHECK(length(descriptor) <= 262144),
                descriptor_sha256 TEXT NOT NULL CHECK(length(descriptor_sha256) = 64),
                image_png BLOB,
                CHECK((kind='comparison' AND task_id IS NOT NULL AND typeof(image_png)='blob' AND length(image_png) BETWEEN 1 AND 8388608)
                  OR (kind='plate' AND task_id IS NULL AND image_png IS NULL))
            )""")
            connection.execute("CREATE INDEX IF NOT EXISTS ix_lab_project_kind ON lab_records(project_id,kind,created_at)")
            connection.execute("CREATE INDEX IF NOT EXISTS ix_tasks_inputs_file_sha ON task_inputs(file_id,sha256,task_id)")
            connection.execute("CREATE INDEX IF NOT EXISTS ix_views_source_file ON view_exports(project_id,source_file_id)")
            connection.execute("PRAGMA user_version=6")
            if not connection.execute("SELECT 1 FROM projects LIMIT 1").fetchone():
                connection.execute("INSERT INTO projects VALUES (?, ?, ?, ?)",
                                   (str(uuid4()), "My Research", "本地科研项目", now()))

    def file_record(self, row) -> dict:
        with self.connect() as connection:
            source = connection.execute(f"SELECT {','.join(IMPORT_SOURCE_FIELDS)} FROM file_import_sources WHERE file_id=?", (row["id"],)).fetchone()
        return _file_record(row, source)

    def file_records(self, project_id: str | None = None, *, file_id: str | None = None) -> list[dict]:
        # One statement provides a consistent snapshot of files and import
        # provenance without opening another SQLite connection for every row.
        fields = ",".join(f"s.{field} AS _import_{field}" for field in IMPORT_SOURCE_FIELDS)
        filters = {key: value for key, value in (("f.project_id", project_id), ("f.id", file_id)) if value is not None}
        where = " WHERE " + " AND ".join(field + "=?" for field in filters) if filters else ""
        parameters = tuple(filters.values())
        with self.connect() as connection:
            rows = connection.execute(f"SELECT f.*,{fields} FROM files f LEFT JOIN file_import_sources s ON s.file_id=f.id"
                                      + where + " ORDER BY f.created_at DESC", parameters)
            result = []
            for row in rows:
                metadata = dict(row)
                source = {field: metadata.pop(f"_import_{field}") for field in IMPORT_SOURCE_FIELDS}
                result.append(_file_record(metadata, source if source["provider"] is not None else None))
            return result

    def path(self, file_id: str) -> Path:
        # file_id comes exclusively from an existing DB record created with uuid4.
        path = (self.originals / file_id).resolve()
        if path.parent != self.originals.resolve():
            raise ValueError("Invalid storage key")
        return path

    def result_path(self, result_id: str) -> Path:
        path = (self.results / result_id).resolve()
        if path.parent != self.results.resolve():
            raise ValueError("Invalid result storage key")
        return path

    def view_artifact_path(self, artifact_id: str) -> Path:
        path = (self.view_artifacts / artifact_id).resolve()
        if path.parent != self.view_artifacts.resolve():
            raise ValueError("Invalid view artifact storage key")
        return path
