"""Offline tutorial retries reuse the same immutable file and distance task."""
import hashlib
import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from apps.api.main import create_app


def test_concurrent_sample_and_distance_retries_keep_project_history(tmp_path):
    expected = (Path(__file__).parent / "fixtures" / "1CRN.cif").read_bytes()
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        project = client.get("/api/projects").json()[0]["id"]
        endpoint = f"/api/projects/{project}/samples/1crn"
        with ThreadPoolExecutor(2) as pool:
            first, second = list(pool.map(lambda _: client.post(endpoint), range(2)))
        assert sorted((first.status_code, second.status_code)) == [200, 201]
        sample = first.json()
        assert sample["id"] == second.json()["id"]
        assert client.get(f"/api/files/{sample['id']}/raw").content == expected
        assert sample["sha256"] == hashlib.sha256(expected).hexdigest()
        assert sample["import_source"]["retrieved_at"] == "2026-11-13"
        directory = client.get(f"/api/files/{sample['id']}/atom-options", params={"project_id": project}).json()
        residues = [a for a in directory["atoms"] if a["auth_asym_id"] == "A" and a["auth_seq_id"] == "1" and a["comp_id"] == "THR"]
        n, ca = [next(atom for atom in residues if atom["name"] == name) for name in ("N", "CA")]
        body = {"tool_id": "atom_distance", "file_id": sample["id"], "parameters": {
            "model_id": "1", "atom_a_index": n["source_atom_index"], "atom_b_index": ca["source_atom_index"]}}
        header = {"Idempotency-Key": str(uuid4())}
        with ThreadPoolExecutor(2) as pool:
            submitted = list(pool.map(lambda _: client.post("/api/tasks", json=body, headers=header), range(2)))
        assert all(response.status_code == 202 for response in submitted), [r.text for r in submitted]
        task_id = submitted[0].json()["id"]
        assert task_id == submitted[1].json()["id"]
        changed = {**body, "parameters": {**body["parameters"], "atom_b_index": 3}}
        assert client.post("/api/tasks", json=changed, headers=header).status_code == 409
        worker = client.app.state.worker
        worker._execute(worker._claim())
        record = client.get(f"/api/tasks/{task_id}").json()
        artifact = next(item for item in record["results"] if item["name"] == "distance.json")
        report = client.get(artifact["raw_url"]).json()
        assert math.isclose(report["distance_angstrom"], math.dist([n[k] for k in "xyz"], [ca[k] for k in "xyz"]))
        assert client.post("/api/tasks", json=body, headers=header).json()["status"] == "completed"
        assert len(client.get("/api/tasks", params={"project_id": project}).json()) == 1
        other = client.post("/api/projects", json={"name": "Second project"}).json()["id"]
        assert client.post(f"/api/projects/{other}/samples/1crn").json()["id"] != sample["id"]
        assert client.get("/api/tasks", params={"project_id": other}).json() == []
