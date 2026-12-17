"""Bounded task summaries with snapshot membership and independent live status.

No log, parameter, result or file-body reads. A source rowid watermark is
guarded by its immutable task ID and a per-app epoch; it is not a timestamp.
"""
from __future__ import annotations

import base64
import binascii
import json
import re
from uuid import UUID, uuid4

from fastapi import HTTPException, Request

STATES = ("queued", "running", "cancelling", "completed", "failed", "cancelled", "interrupted")
SORT_VERSION = "created_desc_id_desc.v1"
SQLITE_MAX_ROWID = (1 << 63) - 1
CURSOR_FIELDS = {"v", "epoch", "project_id", "tool_id", "sort_version", "watermark", "after"}
SUMMARY_FIELDS = ("id", "project_id", "file_id", "tool_id", "tool_version", "status", "input_sha256",
                  "created_at", "started_at", "finished_at")
INPUT_FIELDS = ("role", "file_id", "sha256", "name", "format", "version")


def _text(value, maximum=100):
    if not isinstance(value, str) or not 1 <= len(value) <= maximum:
        return False
    try:
        value.encode("utf-8")
    except UnicodeError:
        return False
    return True


def _tool(value):
    return value is None or isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,99}", value) is not None


def _invalid(message="分页查询或游标格式无效。"):
    raise HTTPException(422, message)


def _expired(message="分页范围已失效，请重新加载任务列表首页。"):
    raise HTTPException(409, message)


def _inconsistent():
    raise HTTPException(409, "任务摘要的源记录不一致，请检查任务和输入记录；未返回其他项目数据。")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _constant(_value):
    raise ValueError("Nonfinite JSON value")


def _decode_cursor(encoded, project_id, tool_id, epoch):
    if not isinstance(encoded, str) or not 1 <= len(encoded) <= 2048 or not re.fullmatch(r"[A-Za-z0-9_-]+", encoded):
        _invalid()
    try:
        raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
        if len(raw) > 1536 or base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != encoded:
            _invalid()
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_constant)
    except (binascii.Error, UnicodeError, ValueError, RecursionError) as exc:
        raise HTTPException(422, "分页游标编码或JSON无效。") from exc
    if not isinstance(value, dict) or set(value) != CURSOR_FIELDS:
        _invalid()
    if type(value["v"]) is not int or not _text(value["epoch"], 36) or not _text(value["sort_version"]):
        _invalid()
    try:
        if str(UUID(value["epoch"])) != value["epoch"]:
            _invalid()
    except ValueError as exc:
        raise HTTPException(422, "分页游标的实例标识无效。") from exc
    if not _text(value["project_id"]) or not _tool(value["tool_id"]):
        _invalid()
    watermark, after = value["watermark"], value["after"]
    if not isinstance(watermark, dict) or set(watermark) != {"rowid", "task_id"}:
        _invalid()
    rowid = watermark["rowid"]
    if type(rowid) is not int or not 0 <= rowid < SQLITE_MAX_ROWID:
        _invalid()
    if rowid == 0:
        if watermark["task_id"] is not None or after is not None:
            _invalid()
    elif not _text(watermark["task_id"]):
        _invalid()
    if after is not None and (not isinstance(after, dict) or set(after) != {"created_at", "id"}
                              or not _text(after["created_at"]) or not _text(after["id"])):
        _invalid()
    if value["project_id"] != project_id or value["tool_id"] != tool_id:
        _invalid("分页游标不属于当前项目或工具过滤。")
    if value["v"] != 1 or value["sort_version"] != SORT_VERSION or value["epoch"] != epoch:
        _expired()
    return value


def _encode_cursor(value):
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(raw) > 1536:
        _expired("源任务标识超过分页游标大小限制，请检查记录。")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _scope(project_id, tool_id):
    where, parameters = "t.project_id=?", [project_id]
    if tool_id is not None:
        where += " AND t.tool_id=?"
        parameters.append(tool_id)
    return where, parameters


def _query(request, project_id, tool_id, limit, cursor):
    seen = set()
    for key, _ in request.query_params.multi_items():
        if key not in {"project_id", "tool_id", "limit", "cursor"} or key in seen:
            _invalid("不接受未知或重复的分页查询参数。")
        seen.add(key)
    if not _text(project_id) or not _tool(tool_id):
        _invalid()
    if not re.fullmatch(r"[1-9][0-9]{0,2}", limit) or int(limit) > 100:
        _invalid("limit必须为1到100的十进制整数。")
    if cursor is not None and not cursor:
        _invalid()
    return int(limit)


def _check_summary(row):
    for field in ("id", "project_id", "file_id", "tool_id", "tool_version", "created_at"):
        if not _text(row[field]):
            _inconsistent()
    for field in ("started_at", "finished_at"):
        if row[field] is not None and not _text(row[field]):
            _inconsistent()
    if row["status"] not in STATES or not isinstance(row["input_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", row["input_sha256"]):
        _inconsistent()
    if row["_source_file_id"] != row["file_id"] or row["_source_project_id"] != row["project_id"]:
        _inconsistent()


def _input(source, project_id):
    if source["source_project_id"] != project_id or source["source_file_id"] != source["file_id"]:
        _inconsistent()
    if source["role"] not in {"primary", "mobile", "reference"} or not _text(source["file_id"]):
        _inconsistent()
    if not _text(source["name"], 200) or not _text(source["format"]) or type(source["version"]) is not int or source["version"] < 1:
        _inconsistent()
    if not isinstance(source["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", source["sha256"]):
        _inconsistent()
    return {field: source[field] for field in INPUT_FIELDS}


def _summaries(connection, rows):
    if not rows:
        return []
    ids = [row["id"] for row in rows]
    grouped = {task_id: [] for task_id in ids}
    placeholders = ",".join("?" for _ in ids)
    # Cap even corrupt role rows; valid tasks have at most two inputs.
    inputs = connection.execute(
        "SELECT i.task_id,i.role,i.file_id,i.sha256,f.id AS source_file_id,f.project_id AS source_project_id,f.name,f.format,f.version "
        "FROM task_inputs i LEFT JOIN files f ON f.id=i.file_id "
        f"WHERE i.task_id IN ({placeholders}) LIMIT ?", [*ids, len(ids) * 2 + 1]).fetchall()
    if len(inputs) > len(ids) * 2:
        _inconsistent()
    for source in inputs:
        grouped[source["task_id"]].append(source)
    items = []
    for row in rows:
        _check_summary(row)
        sources = grouped[row["id"]]
        alignment = row["tool_id"] == "usalign_pairwise"
        if not sources and not alignment:
            sources = [{"role": "primary", "file_id": row["file_id"], "sha256": row["input_sha256"],
                        "source_file_id": row["_source_file_id"], "source_project_id": row["_source_project_id"],
                        "name": row["_source_name"], "format": row["_source_format"], "version": row["_source_version"]}]
        expected_roles = ["mobile", "reference"] if alignment else ["primary"]
        if len(sources) != len(expected_roles) or {source["role"] for source in sources} != set(expected_roles):
            _inconsistent()
        by_role = {source["role"]: source for source in sources}
        clean = [_input(by_role[role], row["project_id"]) for role in expected_roles]
        if clean[0]["file_id"] != row["file_id"] or clean[0]["sha256"] != row["input_sha256"]:
            _inconsistent()
        items.append({**{field: row[field] for field in SUMMARY_FIELDS}, "inputs": clean,
                      "reference_file_id": clean[1]["file_id"] if alignment else None})
    return items


def _page(store, project_id, tool_id, limit, cursor, epoch):
    parsed = _decode_cursor(cursor, project_id, tool_id, epoch) if cursor is not None else None
    where, parameters = _scope(project_id, tool_id)
    with store.connect() as connection:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        # Project existence participates in the same read snapshot as the page.
        if connection.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone() is None:
            raise HTTPException(404, "项目不存在。")
        maximum = connection.execute("SELECT COALESCE(MAX(rowid),0) FROM tasks").fetchone()[0]
        if maximum >= SQLITE_MAX_ROWID:
            raise HTTPException(503, "任务表达到rowid上界，无法安全建立分页；请先检查数据库。")
        if parsed is None:
            watermark_row = connection.execute(f"SELECT t.rowid,t.id FROM tasks t WHERE {where} ORDER BY t.rowid DESC LIMIT 1", parameters).fetchone()
            watermark = {"rowid": watermark_row[0], "task_id": watermark_row[1]} if watermark_row else {"rowid": 0, "task_id": None}
            if watermark_row and (watermark["rowid"] <= 0 or not _text(watermark["task_id"])):
                _inconsistent()
            parsed = {"v": 1, "epoch": epoch, "project_id": project_id, "tool_id": tool_id,
                      "sort_version": SORT_VERSION, "watermark": watermark, "after": None}
        elif parsed["watermark"]["rowid"]:
            watermark = parsed["watermark"]
            anchor = connection.execute(f"SELECT 1 FROM tasks t WHERE {where} AND t.rowid=? AND t.id=?",
                                        [*parameters, watermark["rowid"], watermark["task_id"]]).fetchone()
            if anchor is None:
                _expired()
        watermark = parsed["watermark"]
        member_where = where + " AND t.rowid<=?"
        member_parameters = [*parameters, watermark["rowid"]]
        after = parsed["after"]
        if after is not None:
            anchor = connection.execute(f"SELECT 1 FROM tasks t WHERE {member_where} AND t.id=? AND t.created_at=?",
                                        [*member_parameters, after["id"], after["created_at"]]).fetchone()
            if anchor is None:
                _expired()
        counts = dict.fromkeys(STATES, 0)
        for state, count in connection.execute(f"SELECT t.status,COUNT(*) FROM tasks t WHERE {member_where} GROUP BY t.status", member_parameters):
            if state not in counts:
                _inconsistent()
            counts[state] = count
        page_where, page_parameters = member_where, list(member_parameters)
        if after is not None:
            page_where += " AND (t.created_at<? OR (t.created_at=? AND t.id<?))"
            page_parameters.extend([after["created_at"], after["created_at"], after["id"]])
        columns = ",".join("t." + field for field in SUMMARY_FIELDS)
        rows = connection.execute(
            f"SELECT {columns},f.id AS _source_file_id,f.project_id AS _source_project_id,"
            "f.name AS _source_name,f.format AS _source_format,f.version AS _source_version "
            f"FROM tasks t LEFT JOIN files f ON f.id=t.file_id WHERE {page_where} "
            "ORDER BY t.created_at DESC,t.id DESC LIMIT ?", [*page_parameters, limit + 1]).fetchall()
        items = _summaries(connection, rows[:limit])
        snapshot_cursor = _encode_cursor({**parsed, "after": None})
        next_cursor = None
        if len(rows) > limit:
            last = items[-1]
            next_cursor = _encode_cursor({**parsed, "after": {"created_at": last["created_at"], "id": last["id"]}})
        return {"items": items, "next_cursor": next_cursor, "snapshot_cursor": snapshot_cursor,
                "total": sum(counts.values()), "status_counts": counts}


def add_task_summary_routes(api, store, get_project):
    epoch = str(uuid4())

    @api.get("/api/task-summaries")
    def task_summaries(request: Request, project_id: str, tool_id: str | None = None, limit: str = "50", cursor: str | None = None):
        size = _query(request, project_id, tool_id, limit, cursor)
        # Deliberately check the project within _page's transaction rather than
        # using get_project's separate connection and a different snapshot.
        return _page(store, project_id, tool_id, size, cursor, epoch)
