"""Isolated synthetic database fixtures for bounded, stable task pagination."""
import base64
from contextlib import contextmanager
import hashlib
import json
import sqlite3
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from apps.api.main import create_app
from apps.api import tasks, task_summaries as summaries

STAMP = "2026-11-17T00:00:00+00:00"
DIGEST = hashlib.sha256(b"SYNTHETIC TASK LIST SOURCE").hexdigest()
SUMMARY_FIELDS = set(summaries.SUMMARY_FIELDS) | {"inputs", "reference_file_id"}


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path, start_worker=False)) as value:
        yield value


def project(client):
    if not hasattr(client, "_summary_project_id"):
        client._summary_project_id = client.get("/api/projects").json()[0]["id"]
    return client._summary_project_id


def file_row(db, project_id, name="SYNTHETIC original.pdb"):
    file_id = str(uuid4())
    version = db.execute("SELECT COALESCE(MAX(version),0)+1 FROM files WHERE project_id=? AND name=?", (project_id, name)).fetchone()[0]
    db.execute("INSERT INTO files VALUES (?,?,?,?,?,?,?,?,?,?)", (file_id, project_id, name, "pdb", 0, DIGEST, STAMP, version, "unknown", "{}"))
    return file_id


def seed(client, count, *, project_id=None, tool="structure_summary", legacy=False, created_at=STAMP, states=None):
    project_id = project_id or project(client)
    ids = []
    with client.app.state.store.connect() as db:
        primary = file_row(db, project_id)
        reference = file_row(db, project_id, "SYNTHETIC reference.pdb") if tool == "usalign_pairwise" else None
        for index in range(count):
            task_id = str(uuid4())
            state = states[index % len(states)] if states else "completed"
            db.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (task_id, project_id, primary, tool, "0.2.0" if tool == "structure_summary" else "0.1.0", DIGEST,
                        "{}", state, created_at, None, None, None))
            if not legacy:
                db.execute("INSERT INTO task_inputs VALUES (?,?,?,?)", (task_id, "mobile" if reference else "primary", primary, DIGEST))
                if reference:
                    db.execute("INSERT INTO task_inputs VALUES (?,?,?,?)", (task_id, "reference", reference, DIGEST))
            ids.append(task_id)
    return ids, primary, reference


def page(client, **params):
    params.setdefault("project_id", project(client))
    return client.get("/api/task-summaries", params=params)


def decoded(value):
    return json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))


def encoded(value):
    return base64.urlsafe_b64encode(json.dumps(value, separators=(",", ":")).encode()).decode().rstrip("=")


def test_empty_project_and_zero_watermark_stays_empty_after_new_insert(client):
    first = page(client).json()
    assert set(first) == {"items", "next_cursor", "snapshot_cursor", "total", "status_counts"}
    assert first["items"] == [] and first["total"] == 0 and first["next_cursor"] is None
    assert first["status_counts"] == dict.fromkeys(summaries.STATES, 0)
    assert decoded(first["snapshot_cursor"])["watermark"] == {"rowid": 0, "task_id": None}
    seed(client, 1)
    assert page(client, cursor=first["snapshot_cursor"]).json() == first
    assert page(client).json()["total"] == 1


def test_tied_timestamps_all_pages_are_complete_stable_and_whitelisted(client):
    ids, _, _ = seed(client, 137, states=summaries.STATES)
    collected, cursor = [], None
    while True:
        response = page(client, limit=17, **({"cursor": cursor} if cursor else {}))
        assert response.status_code == 200, response.text
        value = response.json()
        assert value["total"] == 137 and sum(value["status_counts"].values()) == 137
        for item in value["items"]:
            assert set(item) == SUMMARY_FIELDS
            assert set(item["inputs"][0]) == set(summaries.INPUT_FIELDS)
            assert item["reference_file_id"] is None
        collected += [item["id"] for item in value["items"]]
        cursor = value["next_cursor"]
        if cursor is None:
            break
    assert collected == sorted(ids, reverse=True)
    assert len(set(collected)) == 137


def test_automatic_inserts_with_same_or_backdated_time_are_excluded(client):
    ids, _, _ = seed(client, 9)
    first = page(client, limit=3).json()
    new_same, _, _ = seed(client, 2)
    new_old, _, _ = seed(client, 2, created_at="1900-01-01")
    cursor = first["next_cursor"]
    collected = [item["id"] for item in first["items"]]
    while cursor:
        result = page(client, cursor=cursor, limit=2).json()
        assert result["total"] == 9
        collected += [item["id"] for item in result["items"]]
        cursor = result["next_cursor"]
    assert collected == sorted(ids, reverse=True)
    assert not set(collected).intersection(new_same + new_old)
    assert page(client).json()["total"] == 13
    assert page(client, cursor=first["snapshot_cursor"], limit=3).json() == first


def test_live_status_counts_cover_whole_filtered_watermark_not_remaining_page(client):
    ids, _, _ = seed(client, 14, states=summaries.STATES)
    seed(client, 4, tool="residue_mapping")
    first = page(client, tool_id="structure_summary", limit=2).json()
    assert first["status_counts"] == dict.fromkeys(summaries.STATES, 2)
    with client.app.state.store.connect() as db:
        db.execute("UPDATE tasks SET status='completed' WHERE id=?", (ids[0],))
    seed(client, 3, tool="structure_summary", states=["running"])
    updated = page(client, tool_id="structure_summary", cursor=first["next_cursor"], limit=1).json()
    assert updated["total"] == 14 and updated["status_counts"]["queued"] == 1
    assert updated["status_counts"]["completed"] == 3 and updated["status_counts"]["running"] == 2
    assert page(client, tool_id="structure_summary").json()["total"] == 17


def test_legacy_input_alignment_order_unknown_tool_and_project_isolation(client):
    old, primary, _ = seed(client, 1, legacy=True, tool="retired_tool")
    alignment, mobile, reference = seed(client, 1, tool="usalign_pairwise")
    other = client.post("/api/projects", json={"name": "Other synthetic project"}).json()["id"]
    seed(client, 3, project_id=other)
    old_row = page(client, tool_id="retired_tool").json()["items"][0]
    assert old_row["id"] == old[0]
    assert old_row["inputs"] == [{"role": "primary", "file_id": primary, "sha256": DIGEST, "name": "SYNTHETIC original.pdb", "format": "pdb", "version": 1}]
    pair = page(client, tool_id="usalign_pairwise").json()["items"][0]
    assert pair["id"] == alignment[0] and pair["reference_file_id"] == reference
    assert [(item["role"], item["file_id"]) for item in pair["inputs"]] == [("mobile", mobile), ("reference", reference)]
    assert page(client).json()["total"] == 2
    assert page(client, project_id=other).json()["total"] == 3
    assert page(client, tool_id="does_not_exist").json()["total"] == 0
    assert page(client, project_id="missing").status_code == 404


@pytest.mark.parametrize("query", [{"limit": value} for value in ("0", "101", "-1", "+1", "1.0", "01", " 1", "true", "", "1e2", "١")]
                         + [{"tool_id": value} for value in ("", "A", "with space", "a' OR 1=1", "a" * 101)]
                         + [{"offset": "0"}, {"status": "running"}, {"cursor": ""}, {"project_id": ""}])
def test_invalid_query_is_rejected(client, query):
    assert page(client, **query).status_code == 422


def test_duplicate_query_missing_project_and_page_size_limits(client):
    pid = project(client)
    assert client.get("/api/task-summaries").status_code == 422
    assert client.get("/api/task-summaries", params=[("project_id", pid), ("project_id", pid)]).status_code == 422
    assert client.get("/api/task-summaries", params=[("project_id", pid), ("limit", "1"), ("limit", "2")]).status_code == 422
    seed(client, 101)
    assert len(page(client).json()["items"]) == 50
    assert len(page(client, limit=100).json()["items"]) == 100
    assert len(page(client, limit=1).json()["items"]) == 1


@pytest.mark.parametrize("mutation,expected", [
    (lambda x: x.update(v=True), 422), (lambda x: x.update(v=2), 409),
    (lambda x: x.update(epoch="invalid"), 422), (lambda x: x.update(epoch=str(uuid4())), 409),
    (lambda x: x.update(sort_version="old.v0"), 409), (lambda x: x.update(extra=1), 422),
    (lambda x: x.update(project_id="other"), 422), (lambda x: x.update(tool_id="structure_summary"), 422),
    (lambda x: x["watermark"].update(rowid=True), 422), (lambda x: x["watermark"].update(rowid=1.0), 422),
    (lambda x: x["watermark"].update(rowid=-1), 422), (lambda x: x["watermark"].update(rowid=1 << 63), 422),
    (lambda x: x["watermark"].update(rowid=0), 422), (lambda x: x["watermark"].update(task_id=None), 422),
    (lambda x: x["watermark"].update(extra=1), 422), (lambda x: x.update(watermark=[]), 422),
    (lambda x: x.update(after=[]), 422), (lambda x: x["after"].update(created_at=123), 422),
    (lambda x: x["after"].update(id="\ud800"), 422), (lambda x: x["after"].update(created_at="\udfff"), 422),
    (lambda x: x["watermark"].update(task_id="\ud800"), 422),
    (lambda x: x["after"].update(id=""), 422), (lambda x: x["after"].update(extra=1), 422),
    (lambda x: x["after"].update(id="missing"), 409), (lambda x: x["watermark"].update(task_id="missing"), 409),
])
def test_cursor_schema_scope_and_anchor_checks(client, mutation, expected):
    seed(client, 3)
    cursor = decoded(page(client, limit=1).json()["next_cursor"])
    mutation(cursor)
    assert page(client, cursor=encoded(cursor)).status_code == expected


@pytest.mark.parametrize("cursor", ["!", "abc=", "a", "abc def", "a\nb", "A" * 2049,
    base64.urlsafe_b64encode(b"\xff").decode().rstrip("="), encoded([]), encoded(None),
    base64.urlsafe_b64encode(b'{"v":1,"v":1}').decode().rstrip("="),
    base64.urlsafe_b64encode(b'{"v":NaN}').decode().rstrip("="),
    base64.urlsafe_b64encode(b'[' * 700 + b']' * 700).decode().rstrip("=")])
def test_malformed_cursor_encoding_never_becomes_a_server_error(client, cursor):
    assert page(client, cursor=cursor).status_code == 422


def test_noncanonical_base64_unused_bits_and_cross_project_cursor(client):
    seed(client, 3)
    original = page(client, limit=1).json()["next_cursor"]
    raw = base64.urlsafe_b64decode(original + "=" * (-len(original) % 4))
    while len(raw) % 3 == 0:
        raw += b" "
    canonical = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    malformed = canonical[:-1] + alphabet[alphabet.index(canonical[-1]) + 1]
    assert page(client, cursor=malformed).status_code == 422
    other = client.post("/api/projects", json={"name": "Other cursor scope"}).json()["id"]
    assert page(client, project_id=other, cursor=original).status_code == 422


def test_deleted_watermark_rowid_reuse_is_rejected(client):
    seed(client, 5)
    first = page(client, limit=1).json()
    watermark = decoded(first["snapshot_cursor"])["watermark"]
    with client.app.state.store.connect() as db:
        db.execute("DELETE FROM task_inputs WHERE task_id=?", (watermark["task_id"],))
        db.execute("DELETE FROM tasks WHERE id=?", (watermark["task_id"],))
    new, _, _ = seed(client, 1)
    with client.app.state.store.connect() as db:
        assert db.execute("SELECT rowid FROM tasks WHERE id=?", (new[0],)).fetchone()[0] == watermark["rowid"]
    assert page(client, cursor=first["next_cursor"]).status_code == 409
    assert page(client, cursor=first["snapshot_cursor"]).status_code == 409
    assert page(client).json()["total"] == 5


def test_changed_after_anchor_and_global_rowid_overflow_are_rejected(client):
    seed(client, 4)
    first = page(client, limit=1).json()
    after = decoded(first["next_cursor"])["after"]
    with client.app.state.store.connect() as db:
        db.execute("UPDATE tasks SET created_at='changed-time' WHERE id=?", (after["id"],))
    assert page(client, cursor=first["next_cursor"]).status_code == 409
    other = client.post("/api/projects", json={"name": "Other overflow scope"}).json()["id"]
    ids, _, _ = seed(client, 1, project_id=other)
    with client.app.state.store.connect() as db:
        db.execute("UPDATE tasks SET rowid=? WHERE id=?", (summaries.SQLITE_MAX_ROWID, ids[0]))
    assert page(client).status_code == 503


@pytest.mark.parametrize("corruption", ["primary_project", "reference_project", "missing_reference", "extra_role", "primary_sha", "invalid_status"])
def test_corrupt_source_metadata_cannot_leak_as_a_valid_summary(client, corruption):
    ids, primary, reference = seed(client, 1, tool="usalign_pairwise")
    other = client.post("/api/projects", json={"name": "Other private metadata"}).json()["id"]
    with client.app.state.store.connect() as db:
        outside = file_row(db, other, "PRIVATE OTHER PROJECT NAME")
        if corruption == "primary_project": db.execute("UPDATE tasks SET file_id=? WHERE id=?", (outside, ids[0]))
        elif corruption == "reference_project": db.execute("UPDATE task_inputs SET file_id=? WHERE task_id=? AND role='reference'", (outside, ids[0]))
        elif corruption == "missing_reference": db.execute("DELETE FROM task_inputs WHERE task_id=? AND role='reference'", (ids[0],))
        elif corruption == "extra_role": db.execute("INSERT INTO task_inputs VALUES (?,?,?,?)", (ids[0], "unexpected", primary, DIGEST))
        elif corruption == "primary_sha": db.execute("UPDATE task_inputs SET sha256=? WHERE task_id=? AND role='mobile'", ("0" * 64, ids[0]))
        elif corruption == "invalid_status": db.execute("UPDATE tasks SET status='unknown' WHERE id=?", (ids[0],))
    response = page(client)
    assert response.status_code == 409
    assert "PRIVATE OTHER PROJECT NAME" not in response.text


def test_restart_expires_cursor_but_preserves_old_detail_link(tmp_path):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        ids, _, _ = seed(client, 5)
        first = page(client, limit=1).json()
        selected = sorted(ids)[0]
        assert selected != first["items"][0]["id"]
        detail = client.get("/api/tasks/" + selected).json()
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        assert page(client, cursor=first["next_cursor"]).status_code == 409
        assert client.get("/api/tasks/" + selected).json() == detail
        assert page(client).json()["total"] == 5


def test_long_details_never_affect_summary_size_or_query_count(client, monkeypatch):
    ids, _, _ = seed(client, 120)
    baseline = page(client, limit=100)
    with client.app.state.store.connect() as db:
        db.executemany("UPDATE tasks SET parameters=?,error=? WHERE id=?",
                       [(json.dumps({"SYNTHETIC_PRIVATE_PARAMETERS": "P" * 20000}), "SYNTHETIC_PRIVATE_ERROR" * 1000, task_id) for task_id in ids])
        db.executemany("INSERT INTO task_logs(task_id,timestamp,level,message) VALUES (?,?,?,?)",
                       [(task_id, STAMP, "info", "SYNTHETIC_PRIVATE_LOG" * 200) for task_id in ids for _ in range(10)])
        db.executemany("INSERT INTO results(id,task_id,name,size,sha256,kind,created_at,media_type) VALUES (?,?,?,?,?,?,?,?)",
                       [(str(uuid4()), task_id, "SYNTHETIC_PRIVATE_RESULT.json", 2000000, DIGEST, "result", STAMP, "application/json") for task_id in ids for _ in range(3)])
    def forbidden(*args, **kwargs):
        pytest.fail("Summary attempted to read full details or source file bodies")
    monkeypatch.setattr(tasks, "task_record", forbidden)
    monkeypatch.setattr(client.app.state.store, "file_record", forbidden)
    monkeypatch.setattr(client.app.state.store, "path", forbidden)
    queries = []
    original = client.app.state.store.connect
    @contextmanager
    def traced():
        with original() as db:
            db.set_trace_callback(queries.append)
            yield db
    monkeypatch.setattr(client.app.state.store, "connect", traced)
    responses = []
    counts = []
    for limit in (1, 100):
        queries.clear()
        response = page(client, limit=limit)
        assert response.status_code == 200, response.text
        responses.append(response)
        counts.append(len([sql for sql in queries if sql.lstrip().upper().startswith("SELECT")]))
        assert not any(token in " ".join(queries).lower() for token in ("task_logs", "parameters", "task_reuses", "file_import_sources"))
    assert counts[0] == counts[1] == 6
    assert responses[1].content == baseline.content
    assert len(responses[1].content) < 200000
    assert b"SYNTHETIC_PRIVATE" not in responses[1].content


def test_counts_list_and_inputs_share_one_read_transaction_during_write(client, monkeypatch):
    ids, primary, _ = seed(client, 6, states=["queued"])
    pid = project(client)
    store = client.app.state.store
    original = store.connect
    written = False
    new_id = str(uuid4())
    def between_count_and_list(sql):
        nonlocal written
        if written or not sql.startswith("SELECT t.id,t.project_id"):
            return
        written = True
        with sqlite3.connect(store.database) as writer:
            writer.execute("UPDATE tasks SET status='completed'")
            writer.execute("UPDATE files SET name='SYNTHETIC updated after read snapshot.pdb' WHERE id=?", (primary,))
            writer.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                           (new_id, pid, primary, "structure_summary", "0.2.0", DIGEST, "{}", "running", STAMP, None, None, None))
    @contextmanager
    def concurrent():
        with original() as db:
            db.set_trace_callback(between_count_and_list)
            yield db
    monkeypatch.setattr(store, "connect", concurrent)
    old_snapshot = page(client).json()
    assert written
    assert old_snapshot["total"] == 6 and old_snapshot["status_counts"]["queued"] == 6
    assert {item["status"] for item in old_snapshot["items"]} == {"queued"}
    assert {item["inputs"][0]["name"] for item in old_snapshot["items"]} == {"SYNTHETIC original.pdb"}
    assert {item["id"] for item in old_snapshot["items"]} == set(ids)
    current = page(client).json()
    assert current["total"] == 7 and current["status_counts"]["completed"] == 6 and current["status_counts"]["running"] == 1


def test_gets_do_not_modify_tables_schema_or_files(client):
    seed(client, 4)
    store = client.app.state.store
    sentinel = store.originals / "SYNTHETIC-sentinel"
    sentinel.write_bytes(b"Unchanged original sentinel")
    def snapshot():
        with store.connect() as db:
            names = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            records = {name: [tuple(row) for row in db.execute('SELECT * FROM "' + name + '" ORDER BY rowid')] for name in names}
            return db.execute("PRAGMA user_version").fetchone()[0], records
    before = snapshot()
    first = page(client, limit=1).json()
    assert page(client, cursor=first["next_cursor"]).status_code == 200
    assert page(client, cursor="invalid!").status_code == 422
    assert snapshot() == before
    assert before[0] == 6 and sentinel.read_bytes() == b"Unchanged original sentinel"


def test_new_tasks_and_reuse_after_snapshot_remain_outside_old_members(client):
    source = b"HEADER    SYNTHETIC PAGINATION INPUT\nATOM      1  CA  GLY A   1       0.000   0.000   0.000  1.00 20.00           C\nEND\n"
    pid = project(client)
    response = client.post("/api/files", data={"project_id": pid}, files={"file": ("synthetic.pdb", source)})
    assert response.status_code == 201, response.text
    file_id = response.json()["id"]
    request = {"tool_id": "structure_summary", "file_id": file_id, "parameters": {}}
    old = client.post("/api/tasks", json=request).json()
    client.post(f"/api/tasks/{old['id']}/cancel")
    first = page(client).json()
    draft = client.get(f"/api/tasks/{old['id']}/reuse-draft", params={"project_id": pid}).json()
    reused = client.post(f"/api/tasks/{old['id']}/reuse", json={"project_id": pid, "draft_fingerprint": draft["draft_fingerprint"],
                         "parameters": {}, "request_id": str(uuid4())})
    assert reused.status_code == 202, reused.text
    assert client.post("/api/tasks", json=request).status_code == 202
    frozen = page(client, cursor=first["snapshot_cursor"]).json()
    assert frozen["total"] == 1 and [item["id"] for item in frozen["items"]] == [old["id"]]
    assert page(client).json()["total"] == 3
