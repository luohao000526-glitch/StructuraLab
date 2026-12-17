from __future__ import annotations

import os
import anyio
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.concurrency import run_in_threadpool

from .store import Store, now
from .workspace_lock import workspace_lock
from .local_health import add_health_routes
from .validation import ValidationError, safe_filename, validate_upload
from .limits import RequestSizeLimitMiddleware, path_byte_limit
from .task_api import add_routes
from .tasks import TaskWorker
from .analysis import IntegrityError, verified_bytes
from . import registry
from .view_api import add_view_routes
from .lab_records import register_lab_records
from .file_workbench import register_file_workbench
from .view_validation import MAX_VIEW_REQUEST_BYTES
from .file_storage import publish_file
from .ingest import add_import_routes, MAX_CONCURRENT_DOWNLOADS
from .distance_api import add_distance_routes
from .task_summaries import add_task_summary_routes

ROOT = Path(__file__).resolve().parents[2]
VERSION = registry.APP_VERSION
ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000", "http://localhost:8000", "http://127.0.0.1:8000"]


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=2000)

    @field_validator("name")
    @classmethod
    def trim_name(cls, value):
        if not value.strip():
            raise ValueError("项目名称不能为空")
        return value.strip()


class ProjectPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)

    @field_validator("name")
    @classmethod
    def trim_name(cls, value):
        if value is not None and not value.strip():
            raise ValueError("项目名称不能为空")
        return value.strip() if value else value


def create_app(data_dir: str | Path | None = None, max_upload_bytes: int | None = None, start_worker: bool = True, import_transport=None, *, browser_origins=None, build_id: str | None = None, desktop: bool = False) -> FastAPI:
    allowed_origins = ORIGINS if browser_origins is None else browser_origins
    store = Store(Path(data_dir or os.environ.get("STRUCTURALAB_DATA_DIR") or ROOT / "data"))
    limit = max_upload_bytes if max_upload_bytes is not None else int(os.environ.get("STRUCTURALAB_MAX_UPLOAD_MB", "25")) * 1024 * 1024
    if limit <= 0:
        raise ValueError("Upload limit must be positive")
    worker = TaskWorker(store)

    @asynccontextmanager
    async def lifespan(_app):
        with workspace_lock(store.root) if start_worker else nullcontext():
            store.initialize()
            api.state.pdb_import_limiter = anyio.CapacityLimiter(MAX_CONCURRENT_DOWNLOADS)
            if start_worker:
                worker.start()
            try:
                yield
            finally:
                if start_worker:
                    await run_in_threadpool(worker.stop)

    api = FastAPI(title="StructuraLab API", version=VERSION, lifespan=lifespan,
                  description="本地项目与文件管理。文件格式校验不代表结构科学验证。",
                  docs_url=None if desktop else "/docs", redoc_url=None if desktop else "/redoc")
    api.state.store = store
    api.state.worker = worker
    api.state.max_upload_bytes = limit
    api.state.pdb_import_transport = import_transport
    # Includes a bounded multipart envelope; file bytes are checked separately.
    route_byte_limits = {"/api/view-exports": MAX_VIEW_REQUEST_BYTES}
    api.add_middleware(RequestSizeLimitMiddleware, max_bytes=limit + 256 * 1024, route_limits=route_byte_limits)
    api.add_middleware(CORSMiddleware, allow_origins=allowed_origins, allow_methods=["GET", "POST", "PATCH"], allow_headers=["Content-Type"])
    api.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]", "testserver", "api"])

    @api.middleware("http")
    async def browser_boundary(request, call_next):
        origin = request.headers.get("origin")
        if origin is not None and origin not in allowed_origins:
            return JSONResponse({"detail": "仅允许本机 StructuraLab 页面访问。"}, status_code=403)
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "不允许跨站请求。"}, status_code=403)
        declared_length = request.headers.get("content-length")
        if declared_length:
            try:
                request_limit = path_byte_limit(request.url.path,limit + 256*1024,route_byte_limits)
                if int(declared_length) > request_limit:
                    return JSONResponse({"detail": "上传请求超过大小限制。"}, status_code=413)
            except ValueError:
                return JSONResponse({"detail": "Content-Length 无效。"}, status_code=400)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        if desktop:
            response.headers["Content-Security-Policy"] = "frame-ancestors 'none'; object-src 'none'; base-uri 'self'; form-action 'self'; connect-src 'self'"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "no-referrer"
        path = request.url.path
        immutable = (response.status_code == 200 and path.startswith("/_next/static/chunks/")
                     and path.endswith((".js", ".css")) and build_id is not None)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable" if immutable else "no-store"
        return response

    def get_project(project_id: str):
        with store.connect() as connection:
            row = connection.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "项目不存在。")
        return dict(row)

    def get_file(file_id: str):
        rows = store.file_records(file_id=file_id)
        if not rows:
            raise HTTPException(404, "文件不存在。")
        return rows[0]

    @api.get("/api/health")
    def health():
        with store.connect() as connection:
            connection.execute("SELECT 1").fetchone()
        return {"status": "ok", "app": "StructuraLab", "version": VERSION, "build_id": build_id, "storage": "sqlite", "phase": "1-7", "max_upload_bytes": limit, "worker": worker.status, "worker_error": worker.last_error}

    @api.get("/api/projects")
    def projects():
        with store.connect() as connection:
            return [dict(row) for row in connection.execute("SELECT * FROM projects ORDER BY created_at DESC")]

    @api.post("/api/projects", status_code=201)
    def create_project(payload: ProjectCreate):
        result = {"id": str(uuid4()), **payload.model_dump(), "created_at": now()}
        with store.connect() as connection:
            connection.execute("INSERT INTO projects(id,name,description,created_at) VALUES (:id,:name,:description,:created_at)", result)
        return result

    @api.patch("/api/projects/{project_id}")
    def update_project(project_id: str, payload: ProjectPatch):
        changes = payload.model_dump(exclude_unset=True)
        if not changes or any(value is None for value in changes.values()):
            raise HTTPException(422, "请提供有效的项目名称或描述。")
        # Omitted fields retain their value at write time, even with concurrent patch requests.
        with store.connect() as connection:
            cursor = connection.execute(
                "UPDATE projects SET name=COALESCE(?,name), description=COALESCE(?,description) WHERE id=?",
                (changes.get("name"), changes.get("description"), project_id),
            )
            if not cursor.rowcount:
                raise HTTPException(404, "项目不存在。")
            return dict(connection.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone())

    @api.get("/api/files")
    def files(project_id: str | None = None):
        if project_id is not None:
            get_project(project_id)
        return store.file_records(project_id)

    @api.post("/api/files", status_code=201)
    async def upload(file: Annotated[UploadFile, File()], project_id: Annotated[str, Form()],
                     source_type: Annotated[Literal["experimental", "predicted", "unknown"], Form()] = "unknown"):
        get_project(project_id)
        try:
            name = safe_filename(file.filename)
            content = await file.read(limit + 1)
            if len(content) > limit:
                raise HTTPException(413, f"文件超过 {limit // 1024 // 1024} MiB 大小限制。")
            fmt, validation = await run_in_threadpool(validate_upload, name, content)
        except ValidationError as exc:
            raise HTTPException(422, str(exc)) from exc
        finally:
            await file.close()
        record, _ = await run_in_threadpool(publish_file, store, project_id=project_id, name=name,
            content=content, fmt=fmt, validation=validation, source_type=source_type)
        return record

    @api.get("/api/files/{file_id}")
    def file_metadata(file_id: str):
        return get_file(file_id)

    @api.get("/api/files/{file_id}/download")
    def download(file_id: str):
        record = get_file(file_id)
        try:
            content = verified_bytes(store, record)
        except IntegrityError as exc:
            raise HTTPException(409, str(exc)) from exc
        return Response(content, media_type="application/octet-stream",
                        headers={"X-Content-SHA256": record["sha256"],
                                 "Content-Disposition": f"attachment; filename*=UTF-8''{quote(record['name'])}"})

    @api.get("/api/files/{file_id}/preview")
    def preview(file_id: str):
        record = get_file(file_id)
        preview_limit = 16384
        try:
            content = verified_bytes(store, record, prefix=preview_limit)
        except IntegrityError as exc:
            raise HTTPException(409, str(exc)) from exc
        # A truncated multibyte character is dropped only from the preview, never from the original.
        return {"text": content.decode("utf-8-sig", errors="ignore"), "truncated": record["size"] > preview_limit, "encoding": "utf-8"}

    @api.get("/api/stats")
    def stats(project_id: str | None = None):
        if project_id is not None:
            get_project(project_id)
        with store.connect() as connection:
            where, parameters = (" WHERE project_id=?", (project_id,)) if project_id else ("", ())
            total = connection.execute("SELECT COUNT(*) AS n,COALESCE(SUM(size),0) AS bytes FROM files" + where, parameters).fetchone()
            formats = {"pdb": 0, "cif": 0, "fasta": 0}
            for row in connection.execute("SELECT format,COUNT(*) AS n FROM files" + where + " GROUP BY format", parameters):
                formats[row["format"]] = row["n"]
            project_count = connection.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
        return {"project_count": project_count, "file_count": total["n"], "total_bytes": total["bytes"], "formats": formats}

    @api.get("/api/capabilities")
    def capabilities():
        alignment = registry.alignment_status()
        msa = registry.mafft_status()
        preparation = registry.preparation_status()
        return [
            {"id": "projects", "name": "项目工作区", "status": "available", "description": "创建、切换和编辑本地项目。"},
            {"id": "files", "name": "本地文件管理", "status": "available", "description": "PDB、mmCIF、FASTA 上传、格式校验、预览与下载。"},
            {"id": "structure-parser", "name": "结构解析引擎", "status": "available", "description": "解析链、残基、原子、模型、配体和结构来源元信息。"},
            {"id": "molstar", "name": "Mol* 三维可视化", "status": "available", "description": "本地结构渲染、链与残基选择。"},
            {"id": "tasks", "name": "任务执行框架", "status": "available", "description": "注册工具、持久化任务、运行日志、独立结果及来源记录。"},
            {"id": "alignment", "name": "US-align 双结构比对", "status": "available" if alignment["available"] else "planned", "description": "蛋白质单链 Cα 刚体比对、双向 TM-score、RMSD 和可复现叠合。" if alignment["available"] else alignment.get("reason") or "US-align 本地运行环境不可用。", "available": alignment["available"], "unavailable_reason": None if alignment["available"] else alignment.get("reason")},
            {"id": "msa", "name": "MAFFT 多序列比对", "status": "available" if msa["available"] else "planned", "description": "明确蛋白质、DNA 或 RNA 类型；单线程请求 FFT-NS-2 并记录实际策略，保留原始字符并提供双向位置映射。" if msa["available"] else msa.get("reason") or "MAFFT 本地运行环境不可用。", "available": msa["available"], "unavailable_reason": None if msa["available"] else msa.get("reason")},
            {"id": "analysis", "name": "专业科学分析", "status": "planned", "description": "结构质量评估、统计图表及文献服务尚未接入。"},
            {"id": "figures", "name": "科学绘图工作室", "status": "available", "description": "保存浏览器渲染的结构 PNG、视图状态与来源记录；在项目历史中下载并恢复相机和选择。"},
            {"id": "preparation", "name": "保留源坐标的结构准备", "status": "available" if preparation["available"] else "planned", "description": "显式模型、链、组分和替代构象选择；保留源坐标并保存新 mmCIF 与逐原子修改清单。" if preparation["available"] else preparation.get("reason") or "结构准备引擎不可用。", "available": preparation["available"], "unavailable_reason": None if preparation["available"] else preparation.get("reason")},
        ]

    add_health_routes(api, store, build_id, worker)
    add_routes(api, store, worker, get_file, get_project)
    add_task_summary_routes(api, store, get_project)
    add_import_routes(api, store, get_project)
    add_distance_routes(api, store, get_file, get_project)
    add_view_routes(api, store, get_project)
    register_file_workbench(api, store, get_project)
    register_lab_records(api, store, get_project)
    return api


app = create_app()
