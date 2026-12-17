"""Controlled remote import, using isolated stores and synthetic HTTP transport."""
import gzip
import hashlib
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import anyio
import httpx
import pytest
from fastapi.testclient import TestClient

from apps.api.main import create_app

CIF = (Path(__file__).parent / "fixtures/1CRN.cif").read_bytes()


class Body(httpx.AsyncByteStream):
    def __init__(self, content, delay=0, fail=False):
        self.content, self.delay, self.fail = content, delay, fail

    async def __aiter__(self):
        for start in range(0, len(self.content), 1024):
            if self.delay:
                await anyio.sleep(self.delay)
            if self.fail:
                raise httpx.ReadError("interrupted")
            yield self.content[start:start + 1024]


def transport(content=CIF, status=200, headers=None, delay=0, fail=False, calls=None):
    def handle(request):
        if calls is not None:
            calls.append(request)
        return httpx.Response(status, headers=headers, stream=Body(content, delay, fail))
    return httpx.MockTransport(handle)


def payload(client, pdb_id="1CRN", request_id=None, project_id=None):
    return {"project_id": project_id or client.get("/api/projects").json()[0]["id"],
            "pdb_id": pdb_id, "request_id": request_id or str(uuid4())}


def assert_empty(client):
    assert client.get("/api/files").json() == []
    store = client.app.state.store
    assert list(store.originals.iterdir()) == []
    assert list(store.scratch.iterdir()) == []
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM file_import_sources").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


@pytest.mark.parametrize("compressed", [False, True])
def test_real_entity_bytes_source_aliases_versions_idempotency_and_restart(tmp_path, compressed):
    wire = gzip.compress(CIF) if compressed else CIF
    headers = {"Content-Length": str(len(wire)), "Content-Type": "application/octet-stream", "ETag": '"test-version"'}
    if compressed:
        headers["Content-Encoding"] = "gzip"
    calls = []
    with TestClient(create_app(tmp_path, start_worker=False, import_transport=transport(wire, headers=headers, calls=calls))) as client:
        request = payload(client, "1crn")
        response = client.post("/api/files/import-pdb", json=request)
        assert response.status_code == 201, response.text
        record = response.json()
        assert record["name"] == "1CRN.cif" and record["format"] == "cif" and record["version"] == 1
        assert record["source_type"] == "unknown"
        source = record["import_source"]
        assert source["canonical_id"] == "pdb_00001crn" and source["entry_id"].upper() == "1CRN"
        assert source["sha256"] == record["sha256"] == hashlib.sha256(CIF).hexdigest()
        assert source["size"] == record["size"] == len(CIF)
        assert source["retrieved_at"] and source["etag"] == '"test-version"'
        assert source["url"] == str(calls[0].url) == "https://files.rcsb.org/download/pdb_00001crn.cif"
        assert calls[0].headers["accept-encoding"] == "identity"
        assert client.get(f"/api/files/{record['id']}/download").content == CIF
        replay = client.post("/api/files/import-pdb", json={**request, "pdb_id": "PDB_00001CRN"})
        assert replay.status_code == 200 and replay.json() == record and len(calls) == 1
        second = client.post("/api/files/import-pdb", json=payload(client, "pdb_00001crn")).json()
        assert second["version"] == 2 and second["id"] != record["id"]
        assert client.post("/api/files/import-pdb", json={**request, "pdb_id": "1CA2"}).status_code == 409
    with TestClient(create_app(tmp_path, start_worker=False, import_transport=transport(status=500))) as client:
        assert client.get(f"/api/files/{record['id']}").json() == record
        assert client.post("/api/files/import-pdb", json=request).json() == record
        assert client.get(f"/api/files/{record['id']}/structure").json()["metadata"]["entry_id"] == "1CRN"


@pytest.mark.parametrize("pdb_id", ["../1crn", "https://evil/1crn", "1CRN?x", "1crn.cif", "0000", "Ａ1CR", "pdb_00001crn/", "D_1000038924", ""])
def test_invalid_ids_never_request_network(tmp_path, pdb_id):
    calls = []
    with TestClient(create_app(tmp_path, start_worker=False, import_transport=transport(calls=calls))) as client:
        assert client.post("/api/files/import-pdb", json=payload(client, pdb_id)).status_code == 422
        assert calls == []
        assert_empty(client)


@pytest.mark.parametrize("content,headers,status,expected", [
    (CIF, {"Location": "https://evil.invalid/a.cif"}, 302, 502),
    (CIF, {}, 404, 404), (CIF, {}, 500, 502),
    (b"<html>Not coordinates</html>", {}, 200, 422),
    (CIF.replace(b"_entry.id   1CRN", b"_entry.id   1CA2"), {}, 200, 422),
    (CIF + b"data_extra\n_entry.id 1CRN\n", {}, 200, 422),
    (CIF, {"Content-Length": str(len(CIF) + 1)}, 200, 502),
    (CIF, {"Content-Length": "-1"}, 200, 502),
    (CIF, {"Content-Encoding": "br"}, 200, 502),
    (gzip.compress(CIF)[:-4], {"Content-Encoding": "gzip"}, 200, 502),
    (gzip.compress(CIF) + b"trailing", {"Content-Encoding": "gzip"}, 200, 502),
    (b"invalid gzip", {"Content-Encoding": "gzip"}, 200, 502),
])
def test_remote_failures_never_publish(tmp_path, content, headers, status, expected):
    with TestClient(create_app(tmp_path, start_worker=False, import_transport=transport(content, status, headers))) as client:
        response = client.post("/api/files/import-pdb", json=payload(client))
        assert response.status_code == expected, response.text
        assert_empty(client)


@pytest.mark.parametrize("compressed", [False, True])
def test_streamed_size_limits_include_decoded_gzip(tmp_path, compressed):
    wire = gzip.compress(CIF) if compressed else CIF
    with TestClient(create_app(tmp_path, start_worker=False, max_upload_bytes=2000,
        import_transport=transport(wire, headers={"Content-Encoding": "gzip"} if compressed else {}))) as client:
        assert client.post("/api/files/import-pdb", json=payload(client)).status_code == 413
        assert_empty(client)


@pytest.mark.parametrize("failure", ["deadline", "read"])
def test_network_failure_and_total_deadline_leave_no_file(tmp_path, monkeypatch, failure):
    if failure == "deadline":
        monkeypatch.setattr("apps.api.ingest.TOTAL_DOWNLOAD_SECONDS", .02)
    with TestClient(create_app(tmp_path, start_worker=False, import_transport=transport(delay=.05 if failure == "deadline" else 0, fail=failure == "read"))) as client:
        assert client.post("/api/files/import-pdb", json=payload(client)).status_code == (504 if failure == "deadline" else 502)
        assert_empty(client)


@pytest.mark.parametrize("same_request", [False, True])
def test_concurrent_import_version_allocation_and_request_idempotency(tmp_path, same_request):
    with TestClient(create_app(tmp_path, start_worker=False, import_transport=transport(delay=.001))) as client:
        first = payload(client)
        requests = [first, first if same_request else {**first, "request_id": str(uuid4())}]
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda body: client.post("/api/files/import-pdb", json=body), requests))
        assert sorted(r.status_code for r in responses) == ([200, 201] if same_request else [201, 201])
        files = client.get("/api/files").json()
        assert len(files) == (1 if same_request else 2)
        assert sorted(r["version"] for r in files) == ([1] if same_request else [1, 2])
        assert len(list(client.app.state.store.originals.iterdir())) == len(files)


@pytest.mark.parametrize("failure", ["disk", "source_insert"])
def test_publication_failures_rollback_source_metadata_and_own_file(tmp_path, monkeypatch, failure):
    with TestClient(create_app(tmp_path, start_worker=False, import_transport=transport()), raise_server_exceptions=False) as client:
        request = payload(client)
        if failure == "disk":
            def fail(_):
                raise OSError("simulated fsync error")
            monkeypatch.setattr("apps.api.file_storage.os.fsync", fail)
        else:
            with client.app.state.store.connect() as db:
                db.execute("CREATE TRIGGER reject_import BEFORE INSERT ON file_import_sources BEGIN SELECT RAISE(ABORT,'simulated source failure'); END")
        assert client.post("/api/files/import-pdb", json=request).status_code == 500
        assert_empty(client)


def test_import_project_strict_body_and_replay_integrity(tmp_path):
    calls = []
    with TestClient(create_app(tmp_path, start_worker=False, import_transport=transport(calls=calls))) as client:
        request = payload(client)
        for changed in ({**request, "url": "https://elsewhere"}, {**request, "request_id": "bad"}, {**request, "pdb_id": True}):
            assert client.post("/api/files/import-pdb", json=changed).status_code == 422
        assert client.post("/api/files/import-pdb", json={**request, "project_id": "missing"}).status_code == 404
        assert calls == []
        record = client.post("/api/files/import-pdb", json=request).json()
        other = client.post("/api/projects", json={"name": "other"}).json()["id"]
        second = client.post("/api/files/import-pdb", json={**request, "project_id": other}).json()
        assert second["version"] == 1 and second["id"] != record["id"]
        client.app.state.store.path(record["id"]).write_bytes(CIF + b"modified")
        assert client.post("/api/files/import-pdb", json=request).status_code == 409
        assert len(calls) == 2


def test_v4_migration_preserves_every_old_row_and_artifact(tmp_path):
    from apps.api.store import Store
    store = Store(tmp_path)
    store.initialize()
    content = b"old raw byte fixture"
    artifacts = {"originals/old-file": content, "results/old-result": b"old result", "view_artifacts/old-image": b"old PNG bytes"}
    for name, value in artifacts.items():
        (tmp_path / name).write_bytes(value)
    with store.connect() as db:
        pid = db.execute("SELECT id FROM projects").fetchone()[0]
        db.execute("INSERT INTO files VALUES(?,?,?,?,?,?,?,?,?,?)", ("old-file", pid, "old.pdb", "pdb", len(content), hashlib.sha256(content).hexdigest(), "2025-01-01", 1, "unknown", '{"status":"valid"}'))
        db.execute("INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", ("old-task", pid, "old-file", "structure_summary", "0.2.0", hashlib.sha256(content).hexdigest(), "{}", "completed", "2025-01-01", "2025-01-01", "2025-01-01", None))
        db.execute("INSERT INTO task_inputs VALUES('old-task','primary','old-file',?)", (hashlib.sha256(content).hexdigest(),))
        db.execute("INSERT INTO task_logs(task_id,timestamp,level,message) VALUES('old-task','2025-01-01','info','old log')")
        db.execute("INSERT INTO results VALUES(?,?,?,?,?,?,?,?)", ("old-result", "old-task", "old.json", 10, "old-sha", "result", "2025-01-01", "application/json"))
        db.execute("INSERT INTO view_exports VALUES(?,?,?,?,?,?,?,?,?)", ("old-view", pid, "old view", "2025-01-01", "capture", "original", "old-file", None, '{"app_version":"0.6.0"}'))
        db.execute("INSERT INTO view_export_artifacts VALUES('old-image','old-view','view.png',13,'old-sha','image/png')")
        db.execute("DROP TABLE task_reuses")
        db.execute("DROP TABLE file_import_sources")
        db.execute("PRAGMA user_version=4")
        tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        before = {name: [tuple(r) for r in db.execute(f'SELECT * FROM "{name}"')] for name in tables}
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        with store.connect() as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 6
            assert before == {name: [tuple(r) for r in db.execute(f'SELECT * FROM "{name}"')] for name in tables}
            assert db.execute("SELECT COUNT(*) FROM file_import_sources").fetchone()[0] == 0
            assert db.execute("SELECT COUNT(*) FROM task_reuses").fetchone()[0] == 0
        assert {name: (tmp_path / name).read_bytes() for name in artifacts} == artifacts


def test_concurrent_download_limit_rejects_third_without_publication(tmp_path):
    both_started, release = threading.Event(), threading.Event()
    calls = []

    async def handle(request):
        calls.append(request)
        if len(calls) == 2:
            both_started.set()
        while not release.is_set():
            await anyio.sleep(.005)
        return httpx.Response(200, stream=Body(CIF))

    with TestClient(create_app(tmp_path, start_worker=False, import_transport=httpx.MockTransport(handle))) as client:
        requests = [payload(client), payload(client)]
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = [pool.submit(client.post, "/api/files/import-pdb", json=body) for body in requests]
            try:
                assert both_started.wait(2)
                assert client.post("/api/files/import-pdb", json=payload(client)).status_code == 429
                assert_empty(client)
                assert len(calls) == 2
            finally:
                release.set()
            assert [future.result().status_code for future in pending] == [201, 201]
