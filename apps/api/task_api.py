import json
from urllib.parse import quote
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import Header, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from .analysis import IntegrityError, parse_file, verified_bytes, verified_result_bytes, bytes_snapshot
from .store import now
from .tasks import log, task_record, artifact_media_type
from .registry import FORMATS, TOOL_VERSIONS, normalized_parameters, tool_definitions
from . import registry


class TaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool_id: str = Field(min_length=1, max_length=100)
    file_id: str = Field(min_length=1, max_length=100)
    reference_file_id: str | None = Field(default=None, min_length=1, max_length=100)
    parameters: dict = Field(default_factory=dict)


def add_routes(api, store, worker, get_file, get_project):
    def get_task(task_id):
        task = task_record(store, task_id)
        if task is None:
            raise HTTPException(404, "任务不存在。")
        return task

    def analyzed(file_id, formats):
        record = get_file(file_id)
        if record["format"] not in formats:
            raise HTTPException(422, "文件格式与此分析接口不兼容。")
        try:
            return parse_file(store, record)
        except IntegrityError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @api.get("/api/files/{file_id}/structure")
    def structure(file_id: str):
        return analyzed(file_id, {"pdb", "cif"})

    @api.get("/api/files/{file_id}/sequence")
    def sequence(file_id: str):
        return analyzed(file_id, {"fasta"})

    @api.get("/api/files/{file_id}/preparation-options")
    def preparation_options(file_id: str):
        record = get_file(file_id)
        if record["format"] not in {"pdb", "cif"}:
            raise HTTPException(422, "结构准备仅接受 PDB 或 mmCIF。")
        status = registry.preparation_status()
        if not status["available"]:
            raise HTTPException(503, status.get("reason") or "结构准备引擎不可用。")
        try:
            from engines.preparation.prepare import inspect_structure
            options = inspect_structure(verified_bytes(store, record), record["format"])
            if options["input"]["sha256"] != record["sha256"] or options["input"]["format"] != record["format"]:
                raise ValueError("准备选项报告与原始文件来源记录不一致。")
            return {**options, "file_id": record["id"], "input": {**options["input"], "file_id": record["id"]}}
        except IntegrityError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @api.get("/api/files/{file_id}/raw")
    def raw(file_id: str):
        record = get_file(file_id)
        try:
            content = verified_bytes(store, record)
        except IntegrityError as exc:
            raise HTTPException(409, str(exc)) from exc
        return Response(content, media_type="text/plain", headers={"X-Content-SHA256": record["sha256"], "Content-Disposition": "inline"})

    @api.get("/api/tools")
    def tools():
        return tool_definitions()

    def prepare_task(payload: TaskCreate):
        if payload.tool_id not in FORMATS:
            raise HTTPException(422, "工具未注册。只能执行工具中心已注册的工具。")
        try:
            parameters = normalized_parameters(payload.tool_id, payload.parameters)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        alignment = payload.tool_id == "usalign_pairwise"
        if alignment and payload.reference_file_id is None:
            raise HTTPException(422, "US-align 需要明确指定参考文件。")
        if not alignment and payload.reference_file_id is not None:
            raise HTTPException(422, "此工具不接受第二个输入文件。")
        record = get_file(payload.file_id)
        if record["format"] not in FORMATS[payload.tool_id]:
            raise HTTPException(422, "此工具不支持所选文件格式。")
        inputs = [("mobile" if alignment else "primary", record)]
        if alignment:
            reference = get_file(payload.reference_file_id)
            if reference["format"] not in FORMATS[payload.tool_id]:
                raise HTTPException(422, "参考文件必须为 PDB 或 mmCIF。")
            if reference["project_id"] != record["project_id"]:
                raise HTTPException(422, "两个输入文件必须属于同一项目。")
            status = registry.alignment_status()
            if not status["available"]:
                raise HTTPException(503, status.get("reason") or "US-align 本地运行环境不可用。")
            inputs.append(("reference", reference))
            try:
                for _, source in inputs:
                    verified_bytes(store, source)
            except IntegrityError as exc:
                raise HTTPException(409, str(exc)) from exc
        elif payload.tool_id == "mafft_msa":
            status = registry.mafft_status()
            if not status["available"]:
                raise HTTPException(503, status.get("reason") or "MAFFT 本地运行环境不可用。")
            try:
                from engines.msa.mafft import validate_input
                validate_input(verified_bytes(store, record), parameters)
            except IntegrityError as exc:
                raise HTTPException(409, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        elif payload.tool_id == "structure_prepare":
            status = registry.preparation_status()
            if not status["available"]:
                raise HTTPException(503, status.get("reason") or "结构准备引擎不可用。")
            try:
                from engines.preparation.prepare import validate_input
                validate_input(verified_bytes(store, record), record["format"], parameters)
            except IntegrityError as exc:
                raise HTTPException(409, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        if payload.tool_id == "atom_distance":
            status = registry.distance_status()
            if not status["available"]:
                raise HTTPException(503, status.get("reason") or "原子测距引擎不可用。")
            try:
                from engines.geometry.distance import validate_input
                parameters = validate_input(verified_bytes(store, record), record["format"], parameters)
            except IntegrityError as exc:
                raise HTTPException(409, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        return {"payload": payload, "parameters": parameters, "record": record, "inputs": inputs}

    def publish_task(prepared, reuse=None, request_key=None):
        payload, parameters, record, inputs = (prepared[key] for key in ("payload", "parameters", "record", "inputs"))
        task_id = str(uuid5(NAMESPACE_URL, f"structuralab:task:{record['project_id']}:{request_key}")) if request_key else str(uuid4())
        with store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if request_key:
                previous = connection.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
                if previous is not None:
                    previous_inputs = connection.execute("SELECT role,file_id FROM task_inputs WHERE task_id=? ORDER BY role", (task_id,)).fetchall()
                    if (previous["tool_id"] != payload.tool_id or json.loads(previous["parameters"]) != parameters
                            or [tuple(row) for row in previous_inputs] != sorted((role, source["id"]) for role, source in inputs)):
                        raise HTTPException(409, "此请求编号已用于不同的任务参数。")
                    return get_task(task_id), False
            if reuse is not None:
                previous = connection.execute("SELECT task_id,request_fingerprint FROM task_reuses WHERE project_id=? AND request_id=?", (record["project_id"], reuse["request_id"])).fetchone()
                if previous is not None:
                    if previous["request_fingerprint"] != reuse["request_fingerprint"]:
                        raise HTTPException(409, "此复用请求 ID 已用于其他确认内容。")
                    return get_task(previous["task_id"]), False
            count = connection.execute("SELECT COUNT(*) FROM tasks WHERE status IN ('queued','running','cancelling')").fetchone()[0]
            if count >= 100:
                raise HTTPException(429, "本地任务队列已满，请等待任务完成或取消待执行任务。")
            connection.execute("INSERT INTO tasks (id,project_id,file_id,tool_id,tool_version,input_sha256,parameters,status,created_at) VALUES (?,?,?,?,?,?,?,?,?)", (task_id, record["project_id"], record["id"], payload.tool_id, TOOL_VERSIONS[payload.tool_id], record["sha256"], json.dumps(parameters, ensure_ascii=False), "queued", now()))
            for role, source in inputs:
                connection.execute("INSERT INTO task_inputs(task_id,role,file_id,sha256) VALUES (?,?,?,?)", (task_id, role, source["id"], source["sha256"]))
            log(connection, task_id, "任务已保存到本地持久队列。")
            if reuse is not None:
                connection.execute("INSERT INTO task_reuses(task_id,source_task_id,project_id,request_id,request_fingerprint,source_snapshot,created_at) VALUES (?,?,?,?,?,?,?)",
                    (task_id, reuse["source_snapshot"]["source_task_id"], record["project_id"], reuse["request_id"], reuse["request_fingerprint"], json.dumps(reuse["source_snapshot"], ensure_ascii=False), now()))
                log(connection, task_id, f"参数复用于历史任务 {reuse['source_snapshot']['source_task_id']}；原任务保持不变。")
        worker.wake_event.set()
        return get_task(task_id), True

    @api.post("/api/tasks", status_code=202)
    def create_task(payload: TaskCreate, idempotency_key: UUID | None = Header(default=None)):
        task, _ = publish_task(prepare_task(payload), request_key=idempotency_key)
        return task

    from .reuse import add_reuse_routes
    add_reuse_routes(api, store, get_project, prepare_task, publish_task, get_task)

    @api.get("/api/tasks")
    def tasks(project_id: str | None = None):
        if project_id is not None:
            get_project(project_id)
        with store.connect() as connection:
            rows = connection.execute("SELECT id FROM tasks" + (" WHERE project_id=?" if project_id else "") + " ORDER BY created_at DESC,id", (project_id,) if project_id else ()).fetchall()
        return [get_task(row["id"]) for row in rows]

    @api.get("/api/tasks/{task_id}")
    def task_detail(task_id: str):
        return get_task(task_id)

    @api.post("/api/tasks/{task_id}/cancel")
    def cancel(task_id: str):
        with store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "任务不存在。")
            if row["status"] == "queued":
                connection.execute("UPDATE tasks SET status='cancelled',finished_at=? WHERE id=?", (now(), task_id))
                log(connection, task_id, "待执行任务已取消。")
            elif row["status"] == "running":
                connection.execute("UPDATE tasks SET status='cancelling' WHERE id=?", (task_id,))
                log(connection, task_id, "已请求取消：解析调用在检查点停止，所属外部计算进程收到取消检查，不发布新结果。", "warning")
        worker.wake_event.set()
        return get_task(task_id)

    def get_result(result_id: str):
        with store.connect() as connection:
            row = connection.execute("SELECT results.*,tasks.project_id,tasks.file_id AS original_file_id,tasks.input_sha256 AS original_input_sha256,tasks.tool_id FROM results JOIN tasks ON tasks.id=results.task_id WHERE results.id=? AND tasks.status='completed'", (result_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "结果不存在。")
        return dict(row)

    def result_response(result_id: str, inline: bool):
        row = get_result(result_id)
        try:
            content = verified_result_bytes(store, row)
        except IntegrityError as exc:
            raise HTTPException(409, str(exc)) from exc
        media_type = row["media_type"] or artifact_media_type(row["name"])
        disposition = "inline" if inline else "attachment"
        return Response(content, media_type=media_type, headers={"Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(row['name'])}", "X-Content-SHA256": row["sha256"]})

    @api.get("/api/results/{result_id}/download")
    def result_download(result_id: str):
        return result_response(result_id, False)

    @api.get("/api/results/{result_id}/raw")
    def result_raw(result_id: str):
        return result_response(result_id, True)

    @api.get("/api/results/{result_id}/structure")
    def result_structure(result_id: str):
        row = get_result(result_id)
        if row["tool_id"] != "structure_prepare" or row["name"] != "prepared.cif":
            raise HTTPException(422, "仅结构准备任务的 prepared.cif 支持派生结构解析。")
        try:
            from engines.structure.parser import PARSER_VERSION, parse_structure
            content = verified_result_bytes(store, row)
            with bytes_snapshot(store, content, "cif") as path:
                parsed = parse_structure(path, "cif")
        except IntegrityError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {**parsed, "parser_version": parsed.get("parser_version", PARSER_VERSION), "result_id": row["id"],
                "task_id": row["task_id"], "project_id": row["project_id"], "input_sha256": row["sha256"],
                "original_file_id": row["original_file_id"], "original_input_sha256": row["original_input_sha256"], "source_type": "derived"}
