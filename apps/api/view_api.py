"""Immutable browser-rendered views, independent from scientific task execution."""
from __future__ import annotations

import hashlib
from io import BytesIO
from threading import BoundedSemaphore
from zipfile import ZipFile, ZipInfo, ZIP_STORED
import json
import os
from typing import Annotated
from urllib.parse import quote
from uuid import uuid4

from fastapi import HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from .analysis import IntegrityError, bytes_snapshot, verified_bytes, verified_result_bytes
from .registry import APP_VERSION
from .store import now
from .view_validation import MAX_PNG_BYTES, MAX_STATE_BYTES, MOLSTAR_VERSION, ViewState, json_bytes, parse_state, validate_png

ARTIFACT_TYPES = {"view.png": "image/png", "view-state.json": "application/json", "provenance.json": "application/json"}


def validate_source(store, state: ViewState, project_id: str) -> dict:
    """Resolve trusted metadata and parse exactly the bytes whose SHA was checked."""
    source = state.source
    if source.project_id != project_id:
        raise HTTPException(404, "此项目中不存在指定来源。")
    with store.connect() as connection:
        row = connection.execute("SELECT * FROM files WHERE id=? AND project_id=?", (source.file_id, project_id)).fetchone()
        if row is None:
            raise HTTPException(404, "此项目中不存在指定来源。")
        original = dict(row)
        result = None
        if source.kind == "prepared":
            row = connection.execute("""SELECT results.*,tasks.project_id,tasks.file_id,tasks.tool_id,tasks.input_sha256
                FROM results JOIN tasks ON tasks.id=results.task_id
                WHERE results.id=? AND tasks.project_id=? AND tasks.status='completed'""",
                (source.result_id, project_id)).fetchone()
            if row is None:
                raise HTTPException(404, "此项目中不存在已完成的准备结果。")
            result = dict(row)
    if original["format"] not in {"pdb", "cif"}:
        raise HTTPException(422, "视图来源必须为 PDB 或 mmCIF 结构。")
    content = verified_bytes(store, original)
    if source.original_sha256 != original["sha256"]:
        raise HTTPException(422, "视图声明的原始 SHA 与来源记录不一致。")
    if result is None:
        expected_name, expected_format, expected_sha = original["name"], original["format"], original["sha256"]
    else:
        if (result["task_id"] != source.task_id or result["file_id"] != original["id"]
                or result["tool_id"] != "structure_prepare" or result["name"] != "prepared.cif"):
            raise HTTPException(422, "来源不是此原始文件的指定结构准备结果。")
        if result["input_sha256"] != original["sha256"]:
            raise IntegrityError("准备任务与原始文件的来源 SHA 不一致。")
        content = verified_result_bytes(store, result)
        expected_name, expected_format, expected_sha = result["name"], "cif", result["sha256"]
    if (source.name, source.format, source.sha256) != (expected_name, expected_format, expected_sha):
        raise HTTPException(422, "视图声明的文件名、格式或 SHA 与来源记录不一致。")
    from engines.structure.parser import parse_structure
    with bytes_snapshot(store, content, expected_format) as snapshot:
        report = parse_structure(snapshot, expected_format)
    model = next((item for item in report["models"] if item["index"] == state.model.index), None)
    if model is None or (model["model_id"], model["atom_count"]) != (state.model.id, state.model.atom_count):
        raise HTTPException(422, "视图模型 ID、索引或原子数量与来源不一致。")
    # These are UI hints only. Molstar indices are NOT parser atom identities.
    chain = residue = None
    if state.selection.chain_key is not None:
        chain = next((item for item in report["chains"] if item["key"] == state.selection.chain_key and item["model_id"] == model["model_id"]), None)
        if chain is None:
            raise HTTPException(422, "链提示不属于所选模型。")
    if state.selection.residue_key is not None:
        residue = next((item for item in report["residues"] if item["key"] == state.selection.residue_key and item["model_id"] == model["model_id"]), None)
        if residue is None or (chain is not None and residue["auth_asym_id"] != chain["auth_asym_id"]):
            raise HTTPException(422, "残基提示不属于所选模型或链。")
    return {**source.model_dump(), "original_name": original["name"], "original_format": original["format"],
            "original_size": original["size"], "original_version": original["version"],
            "source_type": original["source_type"] if result is None else "derived", "size": len(content)}


def verified_view_bytes(store, artifact: dict) -> bytes:
    bound = MAX_PNG_BYTES if artifact["name"] == "view.png" else MAX_STATE_BYTES + 65536
    if artifact["name"] not in ARTIFACT_TYPES or not 0 < artifact["size"] <= bound:
        raise IntegrityError("视图文件元数据无效。")
    try:
        with store.view_artifact_path(artifact["id"]).open("rb") as stream:
            content = stream.read(artifact["size"] + 1)
    except (OSError, ValueError) as exc:
        raise IntegrityError("视图文件缺失或不可读取。") from exc
    if len(content) != artifact["size"] or hashlib.sha256(content).hexdigest() != artifact["sha256"]:
        raise IntegrityError("视图文件 SHA-256 校验失败。")
    return content


def _write_artifact(path, content: bytes, created: list):
    with path.open("xb") as stream:
        created.append(path)
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())


def add_view_routes(api, store, get_project):
    active_archives = BoundedSemaphore(2)

    def record(view_id: str, project_id: str):
        with store.connect() as connection:
            connection.execute("BEGIN")
            row = connection.execute("SELECT * FROM view_exports WHERE id=? AND project_id=?", (view_id, project_id)).fetchone()
            if row is None:
                raise HTTPException(404, "此项目中不存在指定视图。")
            artifacts = [dict(item) for item in connection.execute("SELECT * FROM view_export_artifacts WHERE view_export_id=? ORDER BY name", (view_id,))]
        return dict(row), artifacts

    def response_record(row, artifacts, *, summary=False):
        try:
            state = json.loads(row["state"])
        except (ValueError, TypeError, RecursionError) as exc:
            raise IntegrityError("视图状态元数据损坏。") from exc
        response = {key: row[key] for key in ("id", "project_id", "title", "created_at", "source_kind", "source_file_id", "source_result_id", "capture_id")}
        response["artifacts"] = [{key: item[key] for key in ("name", "size", "sha256", "media_type")} for item in artifacts]
        if summary:
            try:
                response.update(source_name=state["source"]["name"], model_id=state["model"]["id"], width=state["image"]["width"], height=state["image"]["height"])
            except (KeyError, TypeError) as exc:
                raise IntegrityError("视图状态元数据损坏。") from exc
        else:
            response["state"] = state
        return response

    def verified_record(view_id, project_id, recheck=True):
        row, artifacts = record(view_id, project_id)
        if {item["name"] for item in artifacts} != set(ARTIFACT_TYPES):
            raise IntegrityError("视图文件集合不完整。")
        contents = {item["name"]: verified_view_bytes(store, item) for item in artifacts}
        if contents["view-state.json"] != row["state"].encode("utf-8"):
            raise IntegrityError("视图状态与其保存文件不一致。")
        if recheck:
            try:
                state = parse_state(row["state"])
            except ValueError as exc:
                raise IntegrityError("保存的视图状态无效。") from exc
            if (state.capture_id, state.source.kind, state.source.file_id, state.source.result_id) != (row["capture_id"], row["source_kind"], row["source_file_id"], row["source_result_id"]):
                raise IntegrityError("视图记录与状态来源不一致。")
            validate_source(store, state, project_id)
        return row, artifacts, contents

    def full_record(view_id, project_id, recheck=True):
        row, artifacts, _ = verified_record(view_id, project_id, recheck)
        return response_record(row, artifacts)

    def save(project_id, title, state_text, image):
        get_project(project_id)
        try:
            state = parse_state(state_text)
            validate_png(image, state.image)
            source = validate_source(store, state, project_id)
            encoded_state = json_bytes(state.model_dump())
            if len(encoded_state) > MAX_STATE_BYTES:
                raise HTTPException(413, "视图状态超过 2 MiB。")
            timestamp, view_id = now(), str(uuid4())
            contents = {"view.png": image, "view-state.json": encoded_state}
            metadata = [{"id": str(uuid4()), "name": name, "size": len(content), "sha256": hashlib.sha256(content).hexdigest(), "media_type": ARTIFACT_TYPES[name]} for name, content in contents.items()]
            provenance = {
                "schema_version": "1", "view_export_id": view_id, "project_id": project_id,
                "capture_id": state.capture_id, "created_at": timestamp, "client_created_at": state.created_at,
                "capture_origin": "client_molstar", "backend": "browser", "app_version": APP_VERSION,
                "molstar_version": MOLSTAR_VERSION,
                "validation_scope": ["source_integrity", "state_schema", "selection_bounds", "png_integrity"],
                "source": source, "model": state.model.model_dump(),
                "selection_index_semantics": state.selection.index_semantics,
                "artifacts": [{key: item[key] for key in ("name", "size", "sha256", "media_type")} for item in metadata],
                "limitations": ["PNG pixels are client-rendered; source, state and PNG integrity checks do not establish that the pixels depict the model.",
                                "Selection indices are bounded Molstar atomic-unit-order positions, not server-verified atom identities.",
                                "Restoration does not guarantee pixel-identical output across GPUs or rendering environments."]}
            contents["provenance.json"] = json_bytes(provenance)
            metadata.append({"id": str(uuid4()), "name": "provenance.json", "size": len(contents["provenance.json"]), "sha256": hashlib.sha256(contents["provenance.json"]).hexdigest(), "media_type": "application/json"})
            created = []
            existing = False
            try:
                with store.connect() as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    previous = connection.execute("SELECT * FROM view_exports WHERE project_id=? AND capture_id=?", (project_id, state.capture_id)).fetchone()
                    if previous is not None:
                        if previous["title"] != title or previous["state"] != encoded_state.decode("utf-8"):
                            raise HTTPException(409, "此 capture_id 已保存不同的标题、状态或图片。")
                        view_id, existing = previous["id"], True
                    else:
                        # Files stay private until the transaction publishes all three together.
                        for item in metadata:
                            _write_artifact(store.view_artifact_path(item["id"]), contents[item["name"]], created)
                        connection.execute("""INSERT INTO view_exports
                            (id,project_id,title,created_at,capture_id,source_kind,source_file_id,source_result_id,state)
                            VALUES (?,?,?,?,?,?,?,?,?)""", (view_id, project_id, title, timestamp, state.capture_id, state.source.kind, state.source.file_id, state.source.result_id, encoded_state.decode("utf-8")))
                        for item in metadata:
                            connection.execute("INSERT INTO view_export_artifacts (id,view_export_id,name,size,sha256,media_type) VALUES (?,?,?,?,?,?)",
                                (item["id"], view_id, item["name"], item["size"], item["sha256"], item["media_type"]))
            except BaseException:
                for path in created:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass  # An unindexed private orphan is never published or served.
                raise
            return JSONResponse(full_record(view_id, project_id, recheck=False), status_code=200 if existing else 201)
        except IntegrityError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @api.post("/api/view-exports", status_code=201)
    async def create_view(request: Request):
        # Manual parsing sets the contract's 2 MiB JSON-part ceiling (the
        # multipart parser default is 1 MiB). The ASGI middleware caps total bytes.
        try:
            form = await request.form(max_files=1, max_fields=3, max_part_size=MAX_STATE_BYTES)
        except StarletteHTTPException as exc:
            if exc.status_code == 400:
                status = 413 if str(exc.detail).startswith("Part exceeded maximum size") else 422
                raise HTTPException(status, "视图表单字段超过大小限制。" if status == 413 else "视图上传表单无效。") from exc
            raise
        try:
            if set(form) != {"project_id", "title", "state", "image"} or len(form.multi_items()) != 4:
                raise HTTPException(422, "需要且仅接受 project_id、title、state 与 image。")
            project_id, title, state_text, image_file = (form[name] for name in ("project_id", "title", "state", "image"))
            if not all(isinstance(value, str) for value in (project_id, title, state_text)) or not isinstance(image_file, UploadFile):
                raise HTTPException(422, "视图字段类型无效。")
            if not 1 <= len(title) <= 120 or not title.strip() or any(ord(char) < 32 for char in title):
                raise HTTPException(422, "视图标题须为 1–120 个可显示字符。")
            if len(state_text.encode("utf-8")) > MAX_STATE_BYTES:
                raise HTTPException(413, "视图状态超过 2 MiB。")
            image = await image_file.read(MAX_PNG_BYTES + 1)
            if len(image) > MAX_PNG_BYTES:
                raise HTTPException(413, "PNG 超过 8 MiB。")
            return await run_in_threadpool(save, project_id, title, state_text, image)
        finally:
            await form.close()

    @api.get("/api/view-exports")
    def list_views(project_id: str, offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 100):
        get_project(project_id)
        try:
            with store.connect() as connection:
                connection.execute("BEGIN")
                rows = connection.execute("SELECT * FROM view_exports WHERE project_id=? ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?", (project_id, limit, offset)).fetchall()
                return [response_record(dict(row), [dict(item) for item in connection.execute("SELECT * FROM view_export_artifacts WHERE view_export_id=? ORDER BY name", (row["id"],))], summary=True) for row in rows]
        except IntegrityError as exc:
            raise HTTPException(409, str(exc)) from exc

    @api.get("/api/view-exports/{view_id}")
    def get_view(view_id: str, project_id: str):
        try:
            return full_record(view_id, project_id)
        except IntegrityError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, "保存视图的来源结构无法解析。") from exc
        except HTTPException as exc:
            if exc.status_code == 422:
                raise HTTPException(409, "保存视图的状态与当前来源不一致。") from exc
            raise

    @api.get("/api/view-exports/{view_id}/archive")
    def view_archive(view_id: str, project_id: str):
        # Only this project's immutable, already-persisted view artifacts.
        # Never send a partial archive or synthesize a new drawing.
        get_project(project_id)
        if not active_archives.acquire(blocking=False):
            raise HTTPException(503, "本地正在整理图件。请稍候重试。")
        try:
            row, artifacts, contents = verified_record(view_id, project_id)
            manifest = {
                "format": "structuralab/figure-archive/v1",
                "created_at": row["created_at"],
                "includes_source_coordinates_file": False,
                "artifacts": [{k: item[k] for k in ("name","size","sha256","media_type")}
                              for item in sorted(artifacts,key=lambda x:x["name"])],
            }
            output = BytesIO()
            contents["manifest.json"] = json_bytes(manifest)
            with ZipFile(output, "w", compression=ZIP_STORED) as z:
                for name, payload in sorted(contents.items()):
                    info = ZipInfo(name, (1980,1,1,0,0,0))
                    info.create_system = 3
                    info.external_attr = 0o100644 << 16
                    z.writestr(info, payload, compress_type=ZIP_STORED)
            body = output.getvalue()
            filename = "StructuraLab-view-" + hashlib.sha256(row["id"].encode("utf-8")).hexdigest()[:12] + ".zip"
            return Response(body,media_type="application/zip",headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Content-SHA256": hashlib.sha256(body).hexdigest(),
                "Cache-Control": "no-store",
            })
        except IntegrityError as exc:
            raise HTTPException(409, str(exc)) from exc
        finally:
            active_archives.release()

    @api.get("/api/view-exports/{view_id}/artifacts/{name}")
    def artifact(view_id: str, name: str, project_id: str, download: bool = True):
        if name not in ARTIFACT_TYPES:
            raise HTTPException(404, "视图文件不存在。")
        _, artifacts = record(view_id, project_id)
        item = next((item for item in artifacts if item["name"] == name), None)
        if item is None:
            raise HTTPException(404, "视图文件不存在。")
        try:
            content = verified_view_bytes(store, item)
        except IntegrityError as exc:
            raise HTTPException(409, str(exc)) from exc
        disposition = "attachment" if download else "inline"
        return Response(content, media_type=ARTIFACT_TYPES[name], headers={"Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(name)}", "X-Content-SHA256": item["sha256"]})
