"""Historical drafts never mutate source tasks or implicitly execute."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from apps.api.main import create_app
from apps.api import registry

PDB = (Path(__file__).parent / "fixtures/1CRN.pdb").read_bytes()
FASTA = b">duplicate\nACDEFG\n>duplicate\nACDEFG\n"
PARAMETERS = {"structure_summary": {}, "residue_mapping": {}, "sequence_summary": {},
    "usalign_pairwise": {"mobile_model_id": "1", "mobile_auth_asym_id": "A", "reference_model_id": "1", "reference_auth_asym_id": "A"},
    "mafft_msa": {"sequence_type": "protein"}, "structure_prepare": {},
    "atom_distance": {"model_id": "1", "atom_a_index": 1, "atom_b_index": 2}}


@pytest.fixture
def client(tmp_path, monkeypatch):
    for name in ("alignment_status", "mafft_status", "preparation_status", "distance_status"):
        monkeypatch.setattr(registry, name, lambda: {"available": True, "reason": None})
    with TestClient(create_app(tmp_path, start_worker=False)) as instance:
        yield instance


def source_task(client, tool="structure_summary", state="cancelled"):
    pid = client.get("/api/projects").json()[0]["id"]
    fasta = tool in {"sequence_summary", "mafft_msa"}
    file = client.post("/api/files", data={"project_id": pid}, files={"file": ("sample.fasta" if fasta else "1CRN.pdb", FASTA if fasta else PDB)}).json()
    request = {"tool_id": tool, "file_id": file["id"], "parameters": PARAMETERS[tool]}
    if tool == "usalign_pairwise":
        request["reference_file_id"] = file["id"]
    response = client.post("/api/tasks", json=request)
    assert response.status_code == 202, response.text
    task_id = response.json()["id"]
    client.post(f"/api/tasks/{task_id}/cancel")
    if state != "cancelled":
        with client.app.state.store.connect() as db:
            db.execute("UPDATE tasks SET status=? WHERE id=?", (state, task_id))
    return client.get(f"/api/tasks/{task_id}").json(), file


def draft(client, task):
    return client.get(f"/api/tasks/{task['id']}/reuse-draft", params={"project_id": task["project_id"]})


def confirmation(task, proposed, **changes):
    return {"project_id": task["project_id"], "draft_fingerprint": proposed["draft_fingerprint"],
            "parameters": proposed["parameters"], "request_id": str(uuid4()), **changes}


@pytest.mark.parametrize("tool", list(PARAMETERS))
def test_all_tool_drafts_lock_inputs_and_submit_only_after_confirmation(client, tool):
    old, file = source_task(client, tool)
    before = client.get("/api/tasks").json()
    response = draft(client, old)
    assert response.status_code == 200, response.text
    proposed = response.json()
    assert client.get("/api/tasks").json() == before
    assert proposed["tool_id"] == tool and proposed["tool_version"] == old["tool_version"]
    assert proposed["parameters"] == old["parameters"] and proposed["inputs"] == old["inputs"]
    response = client.post(f"/api/tasks/{old['id']}/reuse", json=confirmation(old, proposed))
    assert response.status_code == 202, response.text
    new = response.json()
    assert new["id"] != old["id"] and new["status"] == "queued"
    assert new["inputs"] == old["inputs"] and new["parameters"] == old["parameters"]
    assert new["reuse"]["source_task_id"] == old["id"] and new["reuse"]["parameters_changed"] is False
    assert client.get(f"/api/tasks/{old['id']}").json() == old
    assert client.get(f"/api/files/{file['id']}/download").content == (FASTA if tool in {"sequence_summary", "mafft_msa"} else PDB)


@pytest.mark.parametrize("status", ["completed", "failed", "cancelled", "interrupted", "queued", "running", "cancelling"])
def test_only_terminal_tasks_can_be_reused(client, status):
    task, _ = source_task(client, state=status)
    assert draft(client, task).status_code == (200 if status in {"completed", "failed", "cancelled", "interrupted"} else 409)


def test_edited_parameters_concurrent_idempotency_and_source_immutability(client):
    old, _ = source_task(client, "atom_distance")
    proposed = draft(client, old).json()
    changed = {**proposed["parameters"], "atom_b_index": 3}
    request = confirmation(old, proposed, parameters=changed)
    url = f"/api/tasks/{old['id']}/reuse"
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: client.post(url, json=request), range(2)))
    assert sorted(r.status_code for r in responses) == [200, 202]
    new = responses[0].json()
    assert new["id"] == responses[1].json()["id"]
    assert new["parameters"] == changed and new["reuse"]["parameters_changed"] is True
    assert new["reuse"]["source_parameters"] == old["parameters"]
    assert client.get(f"/api/tasks/{old['id']}").json() == old
    assert len(client.get("/api/tasks").json()) == 2
    assert client.post(url, json={**request, "parameters": proposed["parameters"]}).status_code == 409
    assert client.post(url, json={**request, "request_id": str(uuid4())}).status_code == 202


@pytest.mark.parametrize("change", ["disk", "missing", "file_sha", "task_sha", "version", "role", "params"])
def test_draft_and_confirmation_recheck_source_changes(client, change):
    old, file = source_task(client)
    proposed = draft(client, old).json()
    store = client.app.state.store
    if change == "disk":
        store.path(file["id"]).write_bytes(PDB + b"changed")
    elif change == "missing":
        store.path(file["id"]).unlink()
    else:
        with store.connect() as db:
            if change == "file_sha":
                db.execute("UPDATE files SET sha256=? WHERE id=?", ("0" * 64, file["id"]))
            elif change == "task_sha":
                db.execute("UPDATE tasks SET input_sha256=? WHERE id=?", ("0" * 64, old["id"]))
            elif change == "version":
                db.execute("UPDATE tasks SET tool_version='old' WHERE id=?", (old["id"],))
            elif change == "role":
                db.execute("UPDATE task_inputs SET role='reference' WHERE task_id=?", (old["id"],))
            else:
                db.execute("UPDATE tasks SET parameters=? WHERE id=?", (json.dumps({"extra": 1}), old["id"]))
    assert draft(client, old).status_code == 409
    response = client.post(f"/api/tasks/{old['id']}/reuse", json=confirmation(old, proposed))
    assert response.status_code == 409, response.text
    assert len(client.get("/api/tasks").json()) == 1


def test_cross_project_stale_fingerprint_locked_inputs_and_unavailable_tool(client, monkeypatch):
    old, _ = source_task(client, "atom_distance")
    proposed = draft(client, old).json()
    request = confirmation(old, proposed)
    url = f"/api/tasks/{old['id']}/reuse"
    other = client.post("/api/projects", json={"name": "other"}).json()["id"]
    assert client.get(url + "-draft", params={"project_id": other}).status_code == 404
    assert client.post(url, json={**request, "project_id": other}).status_code == 404
    assert client.post(url, json={**request, "draft_fingerprint": "0" * 64}).status_code == 409
    for key, value in [("tool_id", "structure_summary"), ("file_id", old["file_id"]), ("reference_file_id", old["file_id"]), ("command", "anything")]:
        assert client.post(url, json={**request, key: value}).status_code == 422
    for invalid in ({"model_id": "1", "atom_a_index": True, "atom_b_index": 3}, {"model_id": "1", "atom_a_index": 1, "atom_b_index": 1}):
        assert client.post(url, json={**request, "parameters": invalid}).status_code == 422
    monkeypatch.setattr(registry, "distance_status", lambda: {"available": False, "reason": "unavailable fixture"})
    assert draft(client, old).status_code == 503
    assert client.post(url, json=request).status_code == 503
    assert len(client.get("/api/tasks").json()) == 1


@pytest.mark.parametrize("change", ["disk", "cross_project", "missing_role", "swapped_roles"])
def test_reference_input_hash_and_project_are_checked(client, change):
    old, first = source_task(client, "usalign_pairwise")
    second = client.post("/api/files", data={"project_id": old["project_id"]}, files={"file": ("reference.pdb", PDB)}).json()
    with client.app.state.store.connect() as db:
        db.execute("UPDATE task_inputs SET file_id=?,sha256=? WHERE task_id=? AND role='reference'", (second["id"], second["sha256"], old["id"]))
    old = client.get(f"/api/tasks/{old['id']}").json()
    proposed = draft(client, old).json()
    if change == "disk":
        client.app.state.store.path(second["id"]).write_bytes(PDB + b"changed")
    elif change == "cross_project":
        other = client.post("/api/projects", json={"name": "elsewhere"}).json()["id"]
        with client.app.state.store.connect() as db:
            db.execute("UPDATE files SET project_id=? WHERE id=?", (other, second["id"]))
    elif change == "missing_role":
        with client.app.state.store.connect() as db:
            db.execute("DELETE FROM task_inputs WHERE task_id=? AND role='reference'", (old["id"],))
    else:
        with client.app.state.store.connect() as db:
            db.execute("UPDATE task_inputs SET file_id=? WHERE task_id=? AND role='mobile'", (second["id"], old["id"]))
            db.execute("UPDATE task_inputs SET file_id=? WHERE task_id=? AND role='reference'", (first["id"], old["id"]))
    assert client.get(f"/api/files/{first['id']}/download").content == PDB
    assert draft(client, old).status_code == 409
    assert client.post(f"/api/tasks/{old['id']}/reuse", json=confirmation(old, proposed)).status_code == 409


def test_confirmation_metadata_failure_does_not_publish_partial_new_task(client):
    old, _ = source_task(client)
    request = confirmation(old, draft(client, old).json())
    before = client.get("/api/tasks").json()
    with client.app.state.store.connect() as db:
        db.execute("CREATE TRIGGER reject_reuse BEFORE INSERT ON task_reuses BEGIN SELECT RAISE(ABORT,'simulated reuse failure'); END")
    with pytest.raises(Exception, match="simulated reuse failure"):
        client.post(f"/api/tasks/{old['id']}/reuse", json=request)
    assert client.get("/api/tasks").json() == before
    with client.app.state.store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM task_reuses").fetchone()[0] == 0


def test_imported_inputs_reuse_results_provenance_and_restart(tmp_path):
    from test_import_api import transport, payload, CIF
    with TestClient(create_app(tmp_path, start_worker=False, import_transport=transport())) as client:
        imported = client.post("/api/files/import-pdb", json=payload(client)).json()
        response = client.post("/api/tasks", json={"tool_id": "atom_distance", "file_id": imported["id"], "parameters": PARAMETERS["atom_distance"]})
        assert response.status_code == 202, response.text
        worker = client.app.state.worker
        worker._execute(worker._claim())
        old = client.get(f"/api/tasks/{response.json()['id']}").json()
        assert old["status"] == "completed", old
        original_results = {item["id"]: client.get(item["raw_url"]).content for item in old["results"]}
        proposed = draft(client, old).json()
        request = confirmation(old, proposed, parameters={**proposed["parameters"], "atom_b_index": 3})
        response = client.post(f"/api/tasks/{old['id']}/reuse", json=request)
        assert response.status_code == 202, response.text
        new_id = response.json()["id"]
        worker._execute(worker._claim())
        new = client.get(f"/api/tasks/{new_id}").json()
        assert new["status"] == "completed", new
        provenance = client.get(next(item["raw_url"] for item in new["results"] if item["kind"] == "provenance")).json()
        assert provenance["reuse"] == new["reuse"]
        assert provenance["reuse"]["source_task_id"] == old["id"]
        assert provenance["reuse"]["parameters_changed"] is True
        assert provenance["input"]["import_source"] == imported["import_source"]
        assert client.get(f"/api/tasks/{old['id']}").json() == old
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        assert client.get(f"/api/tasks/{new_id}").json() == new
        assert client.get(f"/api/tasks/{old['id']}").json() == old
        assert client.get(f"/api/files/{imported['id']}/download").content == CIF
        assert client.post(f"/api/tasks/{old['id']}/reuse", json=request).json() == new
        assert original_results == {item["id"]: client.get(item["raw_url"]).content for item in old["results"]}


def test_successful_retry_does_not_resubmit_after_runtime_becomes_unavailable(client, monkeypatch):
    old, _ = source_task(client, "atom_distance")
    request = confirmation(old, draft(client, old).json())
    url = f"/api/tasks/{old['id']}/reuse"
    first = client.post(url, json=request)
    assert first.status_code == 202
    monkeypatch.setattr(registry, "distance_status", lambda: {"available": False, "reason": "test outage"})
    retried = client.post(url, json=request)
    assert retried.status_code == 200 and retried.json()["id"] == first.json()["id"]
    assert client.post(url, json={**request, "request_id": str(uuid4())}).status_code == 503
