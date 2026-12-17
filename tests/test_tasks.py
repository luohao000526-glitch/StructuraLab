"""Task API integration/state tests use isolated stores and labeled fixtures."""
import csv
import hashlib
import io
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from apps.api.main import create_app
import apps.api.tasks as task_module

PDB = b"HEADER    SYNTHETIC FORMAT FIXTURE\nATOM      1  CA  GLY A   1      11.000  12.000  13.000  1.00 20.00           C  \nEND\n"
FASTA = b">synthetic_test_sequence\nACDEFGHIKLMNPQRSTVWY\n"


def upload(client, content=PDB, name="synthetic.pdb", project_id=None):
    if project_id is None:
        project_id = client.get("/api/projects").json()[0]["id"]
    response = client.post("/api/files", data={"project_id": project_id, "source_type": "unknown"}, files={"file": (name, content)})
    assert response.status_code == 201, response.text
    return response.json()


def submit(client, record, tool="structure_summary"):
    response = client.post("/api/tasks", json={"tool_id": tool, "file_id": record["id"], "parameters": {}})
    assert response.status_code == 202, response.text
    return response.json()


def terminal(client, task_id, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        task = client.get(f"/api/tasks/{task_id}").json()
        if task["status"] in task_module.TERMINAL:
            return task
        time.sleep(0.02)
    pytest.fail(f"Task did not finish: {task}")


def test_registry_is_explicit_and_tasks_validate_inputs(tmp_path):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        tools = client.get("/api/tools").json()
        assert {tool["tool_id"] for tool in tools} == {"structure_summary", "residue_mapping", "sequence_summary", "usalign_pairwise", "mafft_msa", "structure_prepare", "atom_distance"}
        for tool in tools:
            assert {"tool_id", "name", "version", "category", "description", "input_schema", "parameter_schema", "output_schema", "execution_backend", "container_image", "resource_requirements", "license_metadata"} <= tool.keys()
            assert tool["parameter_schema"]["additionalProperties"] is False
        record = upload(client)
        for payload in [
            {"tool_id": "shell", "file_id": record["id"]},
            {"tool_id": "structure_summary", "file_id": record["id"], "parameters": {"shell": "whoami"}},
            {"tool_id": "structure_summary", "file_id": record["id"], "command": "whoami"},
            {"tool_id": "sequence_summary", "file_id": record["id"]},
        ]:
            assert client.post("/api/tasks", json=payload).status_code == 422
        assert client.post("/api/tasks", json={"tool_id": "structure_summary", "file_id": "missing"}).status_code == 404
        assert client.get("/api/tasks").json() == []


def test_structure_sequence_endpoints_and_raw_integrity(tmp_path):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        pdb = upload(client)
        structure = client.get(f"/api/files/{pdb['id']}/structure")
        assert structure.status_code == 200, structure.text
        parsed = structure.json()
        assert parsed["summary"]["atom_count"] == 1
        assert parsed["input_sha256"] == pdb["sha256"]
        assert parsed["source_type"] == "unknown"
        assert parsed["residues"][0]["auth_seq_id"] == "1"
        raw = client.get(f"/api/files/{pdb['id']}/raw")
        assert raw.content == PDB
        assert raw.headers["content-disposition"] == "inline"
        assert raw.headers["x-content-sha256"] == pdb["sha256"]
        assert client.get(f"/api/files/{pdb['id']}/sequence").status_code == 422
        fasta = upload(client, FASTA, "synthetic.fa")
        sequence = client.get(f"/api/files/{fasta['id']}/sequence").json()
        assert sequence["summary"] == {"record_count": 1, "residue_count": 20}
        assert sequence["input_sha256"] == fasta["sha256"]
        assert client.get(f"/api/files/{fasta['id']}/structure").status_code == 422
        assert list(client.app.state.store.scratch.iterdir()) == []


@pytest.mark.parametrize("tool", ["structure_summary", "residue_mapping", "sequence_summary"])
def test_completed_tool_results_provenance_hashes_and_originals(tmp_path, tool):
    with TestClient(create_app(tmp_path)) as client:
        record = upload(client, FASTA, "synthetic.fa") if tool == "sequence_summary" else upload(client)
        task = terminal(client, submit(client, record, tool)["id"])
        assert task["status"] == "completed", task
        assert task["input_sha256"] == record["sha256"]
        assert task["tool_version"] == "0.2.0"
        assert task["parameters"] == {}
        assert task["started_at"] and task["finished_at"]
        assert len(task["logs"]) >= 3
        assert {item["kind"] for item in task["results"]} == {"result", "provenance"}
        artifacts = {}
        for item in task["results"]:
            response = client.get(item["download_url"])
            assert response.status_code == 200
            assert hashlib.sha256(response.content).hexdigest() == item["sha256"]
            assert len(response.content) == item["size"]
            artifacts[item["kind"]] = response.content
        provenance = json.loads(artifacts["provenance"])
        assert provenance["input"]["sha256"] == record["sha256"]
        assert provenance["artifact"]["sha256"] == hashlib.sha256(artifacts["result"]).hexdigest()
        assert {"python", "biopython", "gemmi", "structuralab"} <= provenance["runtime_versions"].keys()
        assert provenance["parameters"] == {}
        if tool == "residue_mapping":
            rows = list(csv.DictReader(io.StringIO(artifacts["result"].decode("utf-8-sig"))))
            assert rows[0]["auth_seq_id"] == "1"
            assert rows[0]["observed_sequence_index"] == "1"
        else:
            result = json.loads(artifacts["result"])
            assert result["input_sha256"] == record["sha256"]
        assert client.get(f"/api/files/{record['id']}/download").content == (FASTA if tool == "sequence_summary" else PDB)
        assert client.post(f"/api/tasks/{task['id']}/cancel").json()["status"] == "completed"


def test_queued_cancel_and_project_filter(tmp_path):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        record = upload(client)
        task = submit(client, record)
        assert task["status"] == "queued"
        other = client.post("/api/projects", json={"name": "Other"}).json()["id"]
        assert client.get("/api/tasks", params={"project_id": other}).json() == []
        assert len(client.get("/api/tasks", params={"project_id": record["project_id"]}).json()) == 1
        response = client.post(f"/api/tasks/{task['id']}/cancel").json()
        assert response["status"] == "cancelled"
        assert response["results"] == []
        assert response["started_at"] is None
        assert response["finished_at"]
        assert client.post(f"/api/tasks/{task['id']}/cancel").json() == response
        assert client.get("/api/tasks/missing").status_code == 404
        assert client.post("/api/tasks/missing/cancel").status_code == 404
        assert client.get("/api/results/missing/download").status_code == 404


def test_cancel_running_is_cooperative_and_publishes_nothing(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    original = task_module.parse_file

    def blocked(store, record):
        entered.set()
        assert release.wait(5)
        return original(store, record)

    monkeypatch.setattr(task_module, "parse_file", blocked)
    with TestClient(create_app(tmp_path)) as client:
        task = submit(client, upload(client))
        try:
            assert entered.wait(3)
            cancelling = client.post(f"/api/tasks/{task['id']}/cancel").json()
            assert cancelling["status"] == "cancelling"
            assert cancelling["finished_at"] is None
            assert cancelling["results"] == []
        finally:
            release.set()
        result = terminal(client, task["id"])
        assert result["status"] == "cancelled"
        assert result["results"] == []
        assert list(client.app.state.store.results.iterdir()) == []


def test_input_corruption_fails_before_calculation(tmp_path):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        record = upload(client)
        client.app.state.store.path(record["id"]).write_bytes(PDB.replace(b"11.000", b"14.000"))
        assert client.get(f"/api/files/{record['id']}/structure").status_code == 409
        assert client.get(f"/api/files/{record['id']}/raw").status_code == 409
        task = submit(client, record)
    with TestClient(create_app(tmp_path)) as restarted:
        result = terminal(restarted, task["id"])
        assert result["status"] == "failed"
        assert "SHA-256" in result["error"]
        assert result["results"] == []


def test_queued_recovery_and_abandoned_running_interruption(tmp_path):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        record = upload(client)
        queued = submit(client, record)
        abandoned = submit(client, record)
        with client.app.state.store.connect() as connection:
            connection.execute("UPDATE tasks SET status='running',started_at=created_at WHERE id=?", (abandoned["id"],))
    with TestClient(create_app(tmp_path)) as restarted:
        interrupted = restarted.get(f"/api/tasks/{abandoned['id']}").json()
        assert interrupted["status"] == "interrupted"
        assert interrupted["finished_at"] and interrupted["error"]
        assert interrupted["results"] == []
        assert terminal(restarted, queued["id"])["status"] == "completed"


def test_result_persistence_and_corruption_detection(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        task = terminal(client, submit(client, upload(client))["id"])
        result = next(item for item in task["results"] if item["kind"] == "result")
        original = client.get(result["download_url"]).content
    with TestClient(create_app(tmp_path)) as restarted:
        assert restarted.get(f"/api/tasks/{task['id']}").json() == task
        assert restarted.get(result["download_url"]).content == original
        restarted.app.state.store.result_path(result["id"]).write_bytes(b"corrupt")
        assert restarted.get(result["download_url"]).status_code == 409


def test_parser_failure_is_logged_without_results(tmp_path, monkeypatch):
    def fail(*args):
        raise ValueError("Deliberate synthetic parser failure")

    monkeypatch.setattr(task_module, "parse_file", fail)
    with TestClient(create_app(tmp_path)) as client:
        task = terminal(client, submit(client, upload(client))["id"])
        assert task["status"] == "failed"
        assert "Deliberate synthetic" in task["error"]
        assert any(entry["level"] == "error" for entry in task["logs"])
        assert task["results"] == []


def test_partial_result_write_rolls_back_metadata_and_new_outputs(tmp_path, monkeypatch):
    with TestClient(create_app(tmp_path)) as client:
        store = client.app.state.store
        original = store.result_path
        count = 0

        def fail_second_write(result_id):
            nonlocal count
            count += 1
            if count == 2:
                raise OSError("Synthetic full disk")
            return original(result_id)

        monkeypatch.setattr(store, "result_path", fail_second_write)
        record = upload(client)
        task = terminal(client, submit(client, record)["id"])
        assert task["status"] == "failed"
        assert "Synthetic full disk" in task["error"]
        assert task["results"] == []
        assert list(store.results.iterdir()) == []
        assert store.path(record["id"]).read_bytes() == PDB
