"""Pairwise API/worker integration. Scientific metric validation lives in engine tests."""
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import time

from fastapi.testclient import TestClient
import pytest

from apps.api.main import create_app
from apps.api.registry import APP_VERSION
from apps.api import registry
from engines.alignment import usalign

FIXTURES = Path(__file__).resolve().parent / "fixtures"
PARAMETERS = {"mobile_model_id": "1", "mobile_auth_asym_id": "A", "reference_model_id": "1", "reference_auth_asym_id": "A"}


def upload(client, name="1CRN.pdb", project_id=None):
    project_id = project_id or client.get("/api/projects").json()[0]["id"]
    content = (FIXTURES / name).read_bytes()
    response = client.post("/api/files", data={"project_id": project_id}, files={"file": (name, content)})
    assert response.status_code == 201, response.text
    return response.json()


def payload(mobile, reference, parameters=None):
    return {"tool_id": "usalign_pairwise", "file_id": mobile["id"], "reference_file_id": reference["id"], "parameters": PARAMETERS if parameters is None else parameters}


def wait(client, task_id):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        task = client.get(f"/api/tasks/{task_id}").json()
        if task["status"] in {"completed", "failed", "cancelled", "interrupted"}:
            return task
        time.sleep(.02)
    pytest.fail(f"Task did not finish: {task}")


@pytest.fixture
def available(monkeypatch):
    # Isolates submission/schema checks from a native executable installation.
    monkeypatch.setattr(registry, "alignment_status", lambda: {"available": True, "reason": None, "version": "synthetic-runtime-for-api-tests"})


def test_pair_input_capture_defaults_same_file_and_versions(tmp_path, available):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        record = upload(client)
        response = client.post("/api/tasks", json=payload(record, record))
        assert response.status_code == 202, response.text
        task = response.json()
        assert task["reference_file_id"] == record["id"]
        assert task["input_sha256"] == record["sha256"]
        assert {item["role"] for item in task["inputs"]} == {"mobile", "reference"}
        assert {item["sha256"] for item in task["inputs"]} == {record["sha256"]}
        assert task["parameters"] == {**PARAMETERS, "atom_selection": "CA", "alignment_mode": "rigid", "altloc_policy": "highest_occupancy"}
        assert task["tool_version"] == "0.1.0"
        tools = {tool["tool_id"]: tool for tool in client.get("/api/tools").json()}
        assert {tools[key]["version"] for key in ("structure_summary", "residue_mapping", "sequence_summary")} == {"0.2.0"}
        assert tools["usalign_pairwise"]["version"] == "0.1.0"
        assert client.get("/api/health").json()["version"] == APP_VERSION


@pytest.mark.parametrize("parameters", [
    {}, {**PARAMETERS, "mobile_model_id": 1}, {**PARAMETERS, "mobile_auth_asym_id": None},
    {**PARAMETERS, "atom_selection": "all"}, {**PARAMETERS, "alignment_mode": "flexible"},
    {**PARAMETERS, "altloc_policy": "random"}, {**PARAMETERS, "shell": "whoami"},
])
def test_pair_parameters_are_strict(tmp_path, available, parameters):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        record = upload(client)
        assert client.post("/api/tasks", json=payload(record, record, parameters)).status_code == 422
        assert client.get("/api/tasks").json() == []


def test_pair_missing_reference_format_project_and_legacy_guards(tmp_path, available):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        mobile = upload(client)
        request = payload(mobile, mobile)
        request.pop("reference_file_id")
        assert client.post("/api/tasks", json=request).status_code == 422
        assert client.post("/api/tasks", json={**request, "reference_file_id": "absent"}).status_code == 404
        other = client.post("/api/projects", json={"name": "Other"}).json()["id"]
        reference = upload(client, project_id=other)
        assert client.post("/api/tasks", json=payload(mobile, reference)).status_code == 422
        fasta = client.post("/api/files", data={"project_id": mobile["project_id"]}, files={"file": ("synthetic.fa", b">test\nACGT\n")}).json()
        assert client.post("/api/tasks", json=payload(mobile, fasta)).status_code == 422
        assert client.post("/api/tasks", json={"tool_id": "structure_summary", "file_id": mobile["id"], "reference_file_id": mobile["id"]}).status_code == 422


def test_missing_runtime_is_visible_and_submission_returns_503(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "alignment_status", lambda: {"available": False, "reason": "Synthetic missing executable"})
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        record = upload(client)
        tools = client.get("/api/tools").json()
        alignment = next(tool for tool in tools if tool["tool_id"] == "usalign_pairwise")
        assert alignment["available"] is False
        assert "missing executable" in alignment["unavailable_reason"]
        capability = next(item for item in client.get("/api/capabilities").json() if item["id"] == "alignment")
        assert capability["status"] == "planned" and capability["available"] is False
        response = client.post("/api/tasks", json=payload(record, record))
        assert response.status_code == 503
        assert "missing executable" in response.json()["detail"]
        assert client.get("/api/tasks").json() == []


@pytest.mark.parametrize("which", ["mobile", "reference"])
def test_both_input_hashes_verified_at_submission(tmp_path, available, which):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        mobile, reference = upload(client), upload(client, "1CRN.cif")
        record = mobile if which == "mobile" else reference
        client.app.state.store.path(record["id"]).write_bytes(b"externally changed")
        response = client.post("/api/tasks", json=payload(mobile, reference))
        assert response.status_code == 409
        assert "SHA-256" in response.json()["detail"]
        assert client.get("/api/tasks").json() == []


def test_reference_is_reverified_when_recovered_task_runs(tmp_path, available):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        mobile, reference = upload(client), upload(client, "1CRN.cif")
        task = client.post("/api/tasks", json=payload(mobile, reference)).json()
        client.app.state.store.path(reference["id"]).write_bytes(b"changed after submission")
    with TestClient(create_app(tmp_path)) as restarted:
        task = wait(restarted, task["id"])
        assert task["status"] == "failed"
        assert "SHA-256" in task["error"]
        assert task["results"] == []


def test_queued_tool_version_mismatch_is_interrupted_before_execution(tmp_path):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        record = upload(client)
        task = client.post("/api/tasks", json={"tool_id": "structure_summary", "file_id": record["id"]}).json()
        with client.app.state.store.connect() as connection:
            connection.execute("UPDATE tasks SET tool_version='obsolete-test-version' WHERE id=?", (task["id"],))
    with TestClient(create_app(tmp_path)) as restarted:
        task = restarted.get(f"/api/tasks/{task['id']}").json()
        assert task["status"] == "interrupted"
        assert task["started_at"] is None
        assert task["finished_at"] and task["error"]
        assert task["results"] == []


def test_alignment_cancel_callback_reaches_owned_execution(tmp_path, available, monkeypatch):
    entered = threading.Event()

    def cancellable(mobile, reference, parameters, work_dir, cancelled=None):
        entered.set()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if cancelled():
                raise ValueError("Synthetic cancellation acknowledged")
            time.sleep(.01)
        raise ValueError("Synthetic executor timed out waiting for cancellation")

    monkeypatch.setattr(usalign, "align_structures", cancellable)
    with TestClient(create_app(tmp_path)) as client:
        record = upload(client)
        task = client.post("/api/tasks", json=payload(record, record)).json()
        assert entered.wait(4)
        response = client.post(f"/api/tasks/{task['id']}/cancel").json()
        assert response["status"] in {"cancelling", "cancelled"}
        task = wait(client, task["id"])
        assert task["status"] == "cancelled"
        assert task["results"] == []
        assert list(client.app.state.store.scratch.iterdir()) == []


def test_native_alignment_artifacts_mime_provenance_and_restart(tmp_path):
    if not usalign.tool_status()["available"]:
        pytest.skip("Native US-align runtime unavailable; API state tests still run")
    with TestClient(create_app(tmp_path)) as client:
        mobile, reference = upload(client), upload(client, "1CRN.cif")
        response = client.post("/api/tasks", json=payload(mobile, reference))
        assert response.status_code == 202, response.text
        task = wait(client, response.json()["id"])
        assert task["status"] == "completed", task
        artifacts = {item["name"]: item for item in task["results"]}
        assert set(artifacts) == {"alignment.json", "residue_pairs.csv", "usalign_stdout.txt", "transform.json", "overlay.cif", "provenance.json"}
        downloads = {}
        for name, artifact in artifacts.items():
            download = client.get(artifact["download_url"])
            raw = client.get(artifact["raw_url"])
            assert download.status_code == raw.status_code == 200
            assert download.content == raw.content
            assert hashlib.sha256(raw.content).hexdigest() == artifact["sha256"]
            assert raw.headers["content-type"].startswith(artifact["media_type"])
            assert raw.headers["content-disposition"].startswith("inline")
            downloads[name] = raw.content
        assert artifacts["overlay.cif"]["format"] == "cif"
        assert artifacts["usalign_stdout.txt"]["media_type"] == "text/plain"
        report = json.loads(downloads["alignment.json"])
        assert report["metrics"]["tm_score_mobile"] == pytest.approx(1, abs=1e-5)
        assert report["metrics"]["tm_score_reference"] == pytest.approx(1, abs=1e-5)
        provenance = json.loads(downloads["provenance.json"])
        assert {entry["role"]: entry["sha256"] for entry in provenance["inputs"]} == {"mobile": mobile["sha256"], "reference": reference["sha256"]}
        assert provenance["input"]["sha256"] == mobile["sha256"]
        assert provenance["tool"]["executable_sha256"] == usalign.tool_status()["executable_sha256"]
        assert len(provenance["artifacts"]) == 5
        assert provenance["execution"]
    with TestClient(create_app(tmp_path)) as restarted:
        persisted = restarted.get(f"/api/tasks/{task['id']}").json()
        assert persisted == task
        for name, artifact in artifacts.items():
            assert restarted.get(artifact["raw_url"]).content == downloads[name]
        overlay = artifacts["overlay.cif"]
        restarted.app.state.store.result_path(overlay["id"]).write_bytes(b"corrupt")
        assert restarted.get(overlay["raw_url"]).status_code == 409
        assert restarted.get(overlay["download_url"]).status_code == 409


def test_incomplete_engine_artifacts_fail_without_publication(tmp_path, available, monkeypatch):
    def incomplete(*args, **kwargs):
        return {"report": {}, "artifacts": [{"name": "alignment.json", "content": b"{}", "media_type": "application/json"}]}

    monkeypatch.setattr(usalign, "align_structures", incomplete)
    with TestClient(create_app(tmp_path)) as client:
        record = upload(client)
        task = client.post("/api/tasks", json=payload(record, record)).json()
        task = wait(client, task["id"])
        assert task["status"] == "failed"
        assert "US-align" in task["error"]
        assert task["results"] == []
        assert list(client.app.state.store.results.iterdir()) == []


def test_v2_database_migration_preserves_old_records_and_artifacts(tmp_path):
    (tmp_path / "originals").mkdir()
    (tmp_path / "results").mkdir()
    original = (FIXTURES / "1CRN.pdb").read_bytes()
    artifact = b'{"old_result":true}'
    (tmp_path / "originals" / "file-old").write_bytes(original)
    (tmp_path / "results" / "result-old").write_bytes(artifact)
    digest = hashlib.sha256(original).hexdigest()
    with sqlite3.connect(tmp_path / "structuralab.sqlite3") as db:
        db.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,name TEXT,description TEXT,created_at TEXT);
        CREATE TABLE files(id TEXT PRIMARY KEY,project_id TEXT,name TEXT,format TEXT,size INTEGER,sha256 TEXT,created_at TEXT,version INTEGER,source_type TEXT,validation TEXT);
        CREATE TABLE tasks(id TEXT PRIMARY KEY,project_id TEXT,file_id TEXT,tool_id TEXT,tool_version TEXT,input_sha256 TEXT,parameters TEXT,status TEXT,created_at TEXT,started_at TEXT,finished_at TEXT,error TEXT);
        CREATE TABLE results(id TEXT PRIMARY KEY,task_id TEXT,name TEXT,size INTEGER,sha256 TEXT,kind TEXT,created_at TEXT);
        CREATE TABLE task_logs(id INTEGER PRIMARY KEY AUTOINCREMENT,task_id TEXT,timestamp TEXT,level TEXT,message TEXT);
        PRAGMA user_version=2;
        """)
        db.execute("INSERT INTO projects VALUES ('project-old','Old project','','2026-01-01')")
        db.execute("INSERT INTO files VALUES (?,?,?,?,?,?,?,?,?,?)", ("file-old", "project-old", "1CRN.pdb", "pdb", len(original), digest, "2026-01-01", 1, "unknown", '{"status":"valid","checks":[],"warnings":[]}'))
        db.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", ("task-old", "project-old", "file-old", "structure_summary", "0.2.0", digest, "{}", "completed", "2026-01-01", "2026-01-01", "2026-01-01", None))
        db.execute("INSERT INTO results VALUES (?,?,?,?,?,?,?)", ("result-old", "task-old", "old.json", len(artifact), hashlib.sha256(artifact).hexdigest(), "result", "2026-01-01"))
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        task = client.get("/api/tasks/task-old").json()
        assert task["status"] == "completed" and task["tool_version"] == "0.2.0"
        assert task["inputs"] == [{"role": "primary", "file_id": "file-old", "sha256": digest, "name": "1CRN.pdb", "format": "pdb", "version": 1}]
        assert task["reference_file_id"] is None
        assert client.get("/api/files/file-old/download").content == original
        assert client.get("/api/results/result-old/raw").content == artifact
        assert client.get("/api/results/result-old/raw").headers["content-type"].startswith("application/json")
        with client.app.state.store.connect() as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 6
