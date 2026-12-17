"""Read-only historical drafts and explicit, idempotent new submissions."""
import hashlib
import json

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .analysis import IntegrityError, verified_bytes
from .ingest import request_uuid
from . import registry

TERMINAL = {"completed", "failed", "cancelled", "interrupted"}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


class ReuseConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    project_id: str = Field(min_length=1, max_length=100)
    draft_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    parameters: dict
    request_id: str = Field(min_length=36, max_length=36)

    @field_validator("request_id")
    @classmethod
    def valid_request(cls, value):
        return request_uuid(value)


def reuse_details(store, task_id):
    with store.connect() as connection:
        row = connection.execute("SELECT task_reuses.source_snapshot,tasks.parameters FROM task_reuses JOIN tasks ON tasks.id=task_reuses.task_id WHERE task_reuses.task_id=?", (task_id,)).fetchone()
    if row is None:
        return None
    source = json.loads(row["source_snapshot"])
    return {"source_task_id": source["source_task_id"], "source_tool_version": source["tool_version"],
            "source_parameters": source["parameters"], "source_inputs": source["inputs"],
            "parameters_changed": json.loads(row["parameters"]) != source["parameters"]}


def source_snapshot(store, get_task, task_id, project_id):
    source = get_task(task_id)
    if source["project_id"] != project_id:
        raise HTTPException(404, "此项目中没有该历史任务。")
    if source["status"] not in TERMINAL:
        raise HTTPException(409, "仅已完成、失败、取消或中断的历史任务可以复用参数。")
    tool_id = source["tool_id"]
    if registry.TOOL_VERSIONS.get(tool_id) != source["tool_version"]:
        raise HTTPException(409, "原任务工具版本与当前注册版本不一致，不能直接复用。")
    definition = next((tool for tool in registry.tool_definitions() if tool["tool_id"] == tool_id), None)
    if definition is None:
        raise HTTPException(409, "原任务工具已不在注册白名单中。")
    if not definition["available"]:
        raise HTTPException(503, definition.get("unavailable_reason") or "原任务工具当前不可用。")
    try:
        parameters = registry.normalized_parameters(tool_id, source["parameters"])
    except ValueError as exc:
        raise HTTPException(409, "历史参数已不符合当前工具契约，不能直接复用。") from exc
    roles = [item["role"] for item in source["inputs"]]
    expected = ["mobile", "reference"] if tool_id == "usalign_pairwise" else ["primary"]
    with store.connect() as connection:
        raw_inputs = connection.execute("SELECT role,file_id,sha256 FROM task_inputs WHERE task_id=?", (task_id,)).fetchall()
        if raw_inputs and (len(raw_inputs) != len(expected) or {row["role"] for row in raw_inputs} != set(expected)):
            raise HTTPException(409, "历史任务的输入角色记录不完整或不一致。")
        if roles != expected or not source["inputs"]:
            raise HTTPException(409, "历史任务缺少原始输入记录。")
        if source["inputs"][0]["file_id"] != source["file_id"] or source["inputs"][0]["sha256"] != source["input_sha256"]:
            raise HTTPException(409, "历史任务的主输入身份不一致。")
        for item in source["inputs"]:
            row = connection.execute("SELECT * FROM files WHERE id=?", (item["file_id"],)).fetchone()
            if row is None or row["project_id"] != project_id:
                raise HTTPException(409, "历史任务输入缺失或不属于此项目。")
            if row["sha256"] != item["sha256"] or row["format"] not in registry.FORMATS[tool_id]:
                raise HTTPException(409, "历史任务输入的格式或 SHA-256 与保存记录不一致。")
            try:
                verified_bytes(store, dict(row))
            except IntegrityError as exc:
                raise HTTPException(409, str(exc)) from exc
    snapshot = {"source_task_id": task_id, "project_id": project_id, "tool_id": tool_id,
                "tool_version": source["tool_version"], "parameters": source["parameters"], "inputs": source["inputs"]}
    return snapshot, parameters, source["status"]


def add_reuse_routes(api, store, get_project, prepare_task, publish_task, get_task):
    @api.get("/api/tasks/{task_id}/reuse-draft")
    def draft(task_id: str, project_id: str):
        get_project(project_id)
        snapshot, parameters, status = source_snapshot(store, get_task, task_id, project_id)
        return {**snapshot, "parameters": parameters, "source_status": status, "draft_fingerprint": fingerprint(snapshot),
                "warnings": ["确认后创建独立新任务；原任务和结果保持不变。", "新任务使用当前可用运行环境，不保证结果字节完全相同。"]}

    @api.post("/api/tasks/{task_id}/reuse")
    def confirm(task_id: str, payload: ReuseConfirm):
        get_project(payload.project_id)
        source = get_task(task_id)
        if source["project_id"] != payload.project_id:
            raise HTTPException(404, "此项目中没有该历史任务。")
        try:
            parameters = registry.normalized_parameters(source["tool_id"], payload.parameters)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        request_hash = fingerprint({"source_task_id": task_id, "project_id": payload.project_id,
                                    "draft_fingerprint": payload.draft_fingerprint, "parameters": parameters})
        # Acknowledged retries look up the new task, never schedule it again.
        with store.connect() as connection:
            previous = connection.execute("SELECT task_id,request_fingerprint FROM task_reuses WHERE project_id=? AND request_id=?", (payload.project_id, payload.request_id)).fetchone()
        if previous is not None:
            if previous["request_fingerprint"] != request_hash:
                raise HTTPException(409, "此复用请求 ID 已用于其他确认内容。")
            return JSONResponse(get_task(previous["task_id"]), status_code=200)
        snapshot, _, _ = source_snapshot(store, get_task, task_id, payload.project_id)
        if fingerprint(snapshot) != payload.draft_fingerprint:
            raise HTTPException(409, "复用草稿已过期，请重新读取历史任务。")
        from .task_api import TaskCreate
        primary = snapshot["inputs"][0]["file_id"]
        reference = next((item["file_id"] for item in snapshot["inputs"] if item["role"] == "reference"), None)
        prepared = prepare_task(TaskCreate(tool_id=snapshot["tool_id"], file_id=primary, reference_file_id=reference, parameters=parameters))
        record, created = publish_task(prepared, {"request_id": payload.request_id, "request_fingerprint": request_hash, "source_snapshot": snapshot})
        return JSONResponse(record, status_code=202 if created else 200)
