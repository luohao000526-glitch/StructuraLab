"""Read-only atom directory from verified original-file bytes."""
from fastapi import HTTPException
from .analysis import IntegrityError, verified_bytes
from . import registry


def add_distance_routes(api, store, get_file, get_project):
    @api.get("/api/files/{file_id}/atom-options")
    def atom_options(file_id: str, project_id: str | None = None):
        record = get_file(file_id)
        if project_id is not None:
            get_project(project_id)
            if record["project_id"] != project_id:
                raise HTTPException(404, "此项目中没有该原始文件。")
        if record["format"] not in {"pdb", "cif"}:
            raise HTTPException(422, "两原子测距仅接受原始 PDB 或 mmCIF。")
        status = registry.distance_status()
        if not status["available"]:
            raise HTTPException(503, status.get("reason") or "测距引擎不可用。")
        try:
            from engines.geometry.distance import inspect_structure
            options = inspect_structure(verified_bytes(store, record), record["format"])
            if options["input"]["sha256"] != record["sha256"] or options["input"]["format"] != record["format"]:
                raise ValueError("原子目录与原始文件来源记录不一致。")
            return {**options, "file_id": record["id"], "project_id": record["project_id"],
                    "input": {**options["input"], "file_id": record["id"]}}
        except IntegrityError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
