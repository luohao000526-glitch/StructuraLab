"""Opt-in, local-only diagnostics. Never include paths, environment strings or query contents."""
import platform
import sqlite3
from threading import Lock

from fastapi import HTTPException
from .inventory import project_audit
from .registry import alignment_status, mafft_status
from .store import now


def add_health_routes(api, store, build_id, worker):
    checking = Lock()

    @api.get("/api/local/status")
    def local_status():
        with store.connect() as db:
            schema = db.execute("PRAGMA user_version").fetchone()[0]
        return {"schema": "structuralab/diagnostics/v1", "build": build_id,
                "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                "data_schema": schema, "worker": worker.status,
                "optional_tools": {"mafft": bool(mafft_status()["available"]),
                                   "usalign": bool(alignment_status()["available"])},
                "checked_at": now()}

    @api.post("/api/projects/{project_id}/integrity")
    def integrity(project_id: str):
        if not checking.acquire(blocking=False):
            raise HTTPException(409, "已有项目校验正在运行，完成后请重试。")
        try:
            started = now()
            report = project_audit(store, project_id)
            if report is None:
                raise HTTPException(404, "项目不存在。")
            return {**report, "started_at": started, "finished_at": now()}
        except sqlite3.DatabaseError:
            raise HTTPException(503, "无法读取项目索引，请停止应用并核对备份。") from None
        finally:
            checking.release()

