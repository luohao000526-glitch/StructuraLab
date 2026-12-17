"""Isolated task/result integration for source-coordinate atom distance."""
import hashlib
import json
from pathlib import Path
from fastapi.testclient import TestClient
import pytest
from apps.api.main import create_app
from apps.api.registry import APP_VERSION
from apps.api import registry, tasks
from engines.geometry import distance
from test_distance import cif, row, parameters

FIXTURES = Path(__file__).parent / "fixtures"
MIMES = {"distance.json": "application/json", "selected_atoms.csv": "text/csv", "provenance.json": "application/json"}


def upload(client, name="SYNTHETIC_DISTANCE.cif", content=None, project=None):
    if project is None:
        project = client.get("/api/projects").json()[0]["id"]
    if content is None:
        content = cif([row(), row(id=2, Cartn_x=3, Cartn_y=4)])
    response = client.post("/api/files", data={"project_id": project}, files={"file": (name, content)})
    assert response.status_code == 201, response.text
    return response.json()


def submit(client, file, params=None, **extra):
    return client.post("/api/tasks", json={"tool_id": "atom_distance", "file_id": file["id"],
                                          "parameters": parameters() if params is None else params, **extra})


def execute(client):
    worker = client.app.state.worker
    task = worker._claim()
    assert task is not None
    try:
        worker._execute(task)
    except Exception as exc:
        worker._fail(task["id"], exc)
    return client.get("/api/tasks/" + task["id"]).json()


def test_directory_scope_registry_and_finite_task_schema(tmp_path):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        file = upload(client)
        options = client.get(f"/api/files/{file['id']}/atom-options", params={"project_id": file["project_id"]})
        assert options.status_code == 200, options.text
        options = options.json()
        assert options["file_id"] == options["input"]["file_id"] == file["id"]
        assert options["input"]["sha256"] == file["sha256"]
        assert [atom["source_atom_index"] for atom in options["atoms"]] == [1, 2]
        assert "source_fields" not in options["atoms"][0]
        other = client.post("/api/projects", json={"name": "Other isolated project"}).json()["id"]
        assert client.get(f"/api/files/{file['id']}/atom-options", params={"project_id": other}).status_code == 404
        assert client.get("/api/files/missing/atom-options").status_code == 404
        tool = next(tool for tool in client.get("/api/tools").json() if tool["tool_id"] == "atom_distance")
        assert tool["available"] is True and tool["version"] == "0.1.0"
        assert tool["resource_requirements"]["max_atom_rows"] == 100000
        assert tool["execution_backend"] == "local-python-thread"
        assert client.get("/api/health").json()["version"] == APP_VERSION


@pytest.mark.parametrize("filename", ["1CRN.pdb", "1CRN.cif", "1CA2.cif"])
def test_real_distance_exports_provenance_and_restart(tmp_path, filename):
    content = (FIXTURES / filename).read_bytes()
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        file = upload(client, filename, content)
        response = submit(client, file)
        assert response.status_code == 202, response.text
        task = execute(client)
        assert task["status"] == "completed", task.get("error")
        assert task["parameters"] == parameters()
        assert {item["name"]: item["media_type"] for item in task["results"]} == MIMES
        result_bytes = {}
        for result in task["results"]:
            raw = client.get(result["raw_url"])
            download = client.get(result["download_url"])
            assert raw.content == download.content
            assert raw.headers["content-type"].split(";")[0] == MIMES[result["name"]]
            assert hashlib.sha256(raw.content).hexdigest() == result["sha256"]
            result_bytes[result["name"]] = raw.content
        report = json.loads(result_bytes["distance.json"])
        provenance = json.loads(result_bytes["provenance.json"])
        assert report["task_id"] == provenance["task_id"] == task["id"]
        assert report["input"]["file_id"] == provenance["input"]["file_id"] == file["id"]
        assert report["input"]["sha256"] == hashlib.sha256(content).hexdigest()
        assert report["distance_angstrom"] == provenance["distance_angstrom"]
        assert provenance["selection"]["atom_a"] == report["atom_a"]
        assert provenance["parser_versions"]["primary"] == report["parser_version"]
        assert provenance["runtime_versions"]["structuralab"] == APP_VERSION
        assert len(provenance["artifacts"]) == 2
        assert client.get(f"/api/files/{file['id']}/download").content == content
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        restored = client.get("/api/tasks/" + task["id"]).json()
        assert restored["status"] == "completed" and restored["results"] == task["results"]
        for result in restored["results"]:
            assert client.get(result["raw_url"]).content == result_bytes[result["name"]]


@pytest.mark.parametrize("bad", [{}, parameters(True, 2), parameters(1.0, 2), parameters("1", 2), parameters(0, 2),
                                      parameters(1, 3), parameters(1, 1), parameters(1, 2, 1), parameters(1, 2, "7"),
                                      {**parameters(), "coordinates": [[0, 0, 0], [3, 4, 0]]}])
def test_reject_unknown_coerced_or_supplied_geometry_before_queue(tmp_path, bad):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        assert submit(client, upload(client), bad).status_code == 422
        assert client.get("/api/tasks").json() == []


def test_cross_model_and_non_original_input_rejected(tmp_path):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        file = upload(client, content=cif([row(pdbx_PDB_model_num=7), row(id=2, pdbx_PDB_model_num=19)]))
        assert submit(client, file, parameters(1, 2, "7")).status_code == 422
        assert submit(client, file, reference_file_id=file["id"]).status_code == 422
        fasta = upload(client, "synthetic.fa", b">source\nACGT\n")
        assert submit(client, fasta).status_code == 422
        assert client.get(f"/api/files/{fasta['id']}/atom-options").status_code == 422
        assert client.get("/api/tasks").json() == []


@pytest.mark.parametrize("damage", ["replace", "delete"])
def test_integrity_at_options_submit_and_execution(tmp_path, damage):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        file = upload(client)
        assert submit(client, file).status_code == 202
        path = client.app.state.store.path(file["id"])
        path.unlink() if damage == "delete" else path.write_bytes(b"SYNTHETIC CORRUPTION")
        assert client.get(f"/api/files/{file['id']}/atom-options").status_code == 409
        assert submit(client, file).status_code == 409
        task = execute(client)
        assert task["status"] == "failed" and task["results"] == []


def test_engine_unavailable_and_version_recovery(tmp_path, monkeypatch):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        file = upload(client)
        queued = submit(client, file).json()
        monkeypatch.setattr(registry, "distance_status", lambda: {"available": False, "reason": "Synthetic unavailable engine"})
        assert submit(client, file).status_code == 503
        assert client.get(f"/api/files/{file['id']}/atom-options").status_code == 503
        with client.app.state.store.connect() as connection:
            connection.execute("UPDATE tasks SET tool_version='invalid' WHERE id=?", (queued["id"],))
        client.app.state.worker.recover()
        task = client.get("/api/tasks/" + queued["id"]).json()
        assert task["status"] == "interrupted" and task["results"] == []


def test_cancel_during_calculation_publishes_nothing(tmp_path, monkeypatch):
    original = distance.measure_distance
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        file = upload(client)
        queued = submit(client, file).json()
        def cancel_then_measure(*args, **kwargs):
            with client.app.state.store.connect() as connection:
                connection.execute("UPDATE tasks SET status='cancelling' WHERE id=?", (queued["id"],))
            return original(*args, **kwargs)
        monkeypatch.setattr(distance, "measure_distance", cancel_then_measure)
        task = execute(client)
        assert task["status"] == "cancelled" and task["results"] == []


@pytest.mark.parametrize("poison", ["sha", "parameters", "atom", "distance", "missing_csv", "mime"])
def test_result_consistency_rejection_publishes_nothing(tmp_path, monkeypatch, poison):
    original = distance.measure_distance
    def poisoned(*args, **kwargs):
        result = original(*args, **kwargs)
        if poison == "sha": result["report"]["input"]["sha256"] = "0" * 64
        elif poison == "parameters": result["report"]["parameters"]["model_id"] = "wrong"
        elif poison == "atom": result["report"]["atom_a"]["source_atom_index"] = 99
        elif poison == "distance": result["report"]["distance_angstrom"] = 999
        elif poison == "missing_csv": result["artifacts"].pop()
        elif poison == "mime": result["artifacts"][0]["media_type"] = "text/html"
        return result
    monkeypatch.setattr(distance, "measure_distance", poisoned)
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        assert submit(client, upload(client)).status_code == 202
        task = execute(client)
        assert task["status"] == "failed" and task["results"] == []


def test_publication_failure_rolls_back_all_result_files(tmp_path, monkeypatch):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        assert submit(client, upload(client)).status_code == 202
        original = tasks.os.fsync
        calls = 0
        def fail_second(fd):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("Synthetic result persistence failure")
            return original(fd)
        monkeypatch.setattr(tasks.os, "fsync", fail_second)
        task = execute(client)
        assert task["status"] == "failed" and task["results"] == []
        assert not list((tmp_path / "results").glob("*"))
