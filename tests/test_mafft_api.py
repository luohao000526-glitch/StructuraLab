"""MAFFT API boundary, durable queue, original bytes and result provenance."""
import csv
import hashlib
import io
import json
from pathlib import Path
import threading
import time

from fastapi.testclient import TestClient
import pytest

from apps.api.main import create_app
from apps.api.registry import APP_VERSION
from apps.api import registry
from apps.api import tasks as task_module
from engines.msa import mafft


FASTA = b">duplicate first\nAcDEFGHIKLMNPQRSTVWY\n>duplicate second\nAcDEFGHIKLNPQRSTVWY\n"
PARAMETERS = {"sequence_type": "protein", "strategy": "fft-ns-2", "threads": 1, "preserve_case": True}
MIMES = {"msa.json": "application/json", "alignment.fasta": "text/plain", "position_mapping.csv": "text/csv",
         "sequence_metadata.csv": "text/csv", "mafft_stderr.txt": "text/plain", "provenance.json": "application/json"}


def upload(client, content=FASTA, filename="synthetic.fa", project_id=None):
    project_id = project_id or client.get("/api/projects").json()[0]["id"]
    response = client.post("/api/files", data={"project_id": project_id}, files={"file": (filename, content)})
    assert response.status_code == 201, response.text
    return response.json()


def submit(client, record, parameters=None, **extra):
    return client.post("/api/tasks", json={"tool_id": "mafft_msa", "file_id": record["id"],
                                          "parameters": {"sequence_type": "protein"} if parameters is None else parameters, **extra})


def wait(client, task_id):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        task = client.get(f"/api/tasks/{task_id}").json()
        if task["status"] in task_module.TERMINAL:
            return task
        time.sleep(.02)
    pytest.fail(f"MAFFT task did not finish: {task}")


@pytest.fixture
def available(monkeypatch):
    # Schema/queue tests deliberately isolate native availability from policy.
    monkeypatch.setattr(registry, "mafft_status", lambda: {"available": True, "reason": None, "version": "synthetic-runtime"})


def test_registry_versions_canonical_parameters_and_project_isolation(tmp_path, available):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        record = upload(client)
        response = submit(client, record)
        assert response.status_code == 202, response.text
        task = response.json()
        assert task["parameters"] == PARAMETERS
        assert task["tool_version"] == "0.1.0" and task["reference_file_id"] is None
        assert task["inputs"] == [{"role": "primary", "file_id": record["id"], "sha256": record["sha256"],
                                   "name": record["name"], "format": "fasta", "version": 1}]
        tools = {item["tool_id"]: item for item in client.get("/api/tools").json()}
        assert {key: tool["version"] for key, tool in tools.items()} == {
            "structure_summary": "0.2.0", "residue_mapping": "0.2.0", "sequence_summary": "0.2.0",
            "usalign_pairwise": "0.1.0", "mafft_msa": "0.1.0", "structure_prepare": "0.1.0", "atom_distance": "0.1.0"}
        assert tools["mafft_msa"]["parameter_schema"]["required"] == ["sequence_type"]
        assert tools["mafft_msa"]["input_schema"]["supported_formats"] == ["fasta"]
        assert tools["mafft_msa"]["resource_requirements"]["cpu"] == 1
        assert tools["mafft_msa"]["resource_requirements"]["max_total_symbols"] == 50000
        assert client.get("/api/health").json()["version"] == APP_VERSION
        other = client.post("/api/projects", json={"name": "Separate"}).json()["id"]
        assert client.get("/api/tasks", params={"project_id": other}).json() == []
        assert len(client.get("/api/tasks", params={"project_id": record["project_id"]}).json()) == 1


@pytest.mark.parametrize("parameters", [
    {}, {"sequence_type": "auto"}, {"sequence_type": "DNA"}, {"sequence_type": 1}, {"sequence_type": None},
    {**PARAMETERS, "threads": 2}, {**PARAMETERS, "threads": True}, {**PARAMETERS, "threads": "1"},
    {**PARAMETERS, "threads": 1.0}, {**PARAMETERS, "strategy": "auto"},
    {**PARAMETERS, "preserve_case": False}, {**PARAMETERS, "preserve_case": 1}, {**PARAMETERS, "preserve_case": "true"},
    {**PARAMETERS, "shell": "whoami"},
])
def test_strict_parameters_fail_without_queuing(tmp_path, available, parameters):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        assert submit(client, upload(client), parameters).status_code == 422
        assert client.get("/api/tasks").json() == []


@pytest.mark.parametrize("content,sequence_type", [
    (b">one\nACGT\n", "dna"),
    (b">one\nACGU\n>two\nACGT\n", "dna"),
    (b">one\nACGT\n>two\nACGU\n", "rna"),
    (b">one\nXXXJOU\n>two\nACD\n", "protein"),
    (b">one\nNNNN\n>two\nACGT\n", "dna"),
    (b">one\nAAAAA\n>two\nACZ\n", "rna"),
    (b">one\n" + b"A" * 5001 + b"\n>two\nACD\n", "protein"),
    ((">" + "h" * 1001 + "\nACD\n>two\nACD\n").encode(), "protein"),
    (b"".join(f">row{i}\nACD\n".encode() for i in range(101)), "protein"),
    (b"".join(f">row{i}\n".encode() + b"A" * 5000 + b"\n" for i in range(11)), "protein"),
])
def test_uploaded_valid_fasta_rejects_invalid_mafft_policy_before_queue(tmp_path, available, content, sequence_type):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        record = upload(client, content)
        assert submit(client, record, {"sequence_type": sequence_type}).status_code == 422
        assert client.get("/api/tasks").json() == []
        assert client.get(f"/api/files/{record['id']}/download").content == content


def test_no_second_input_or_structure_input_and_missing_runtime(tmp_path, available, monkeypatch):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        record = upload(client)
        assert submit(client, record, reference_file_id=record["id"]).status_code == 422
        structure = upload(client, (Path(__file__).parent / "fixtures/1CRN.pdb").read_bytes(), "1CRN.pdb")
        assert submit(client, structure).status_code == 422
        assert submit(client, {"id": "missing"}).status_code == 404
        monkeypatch.setattr(registry, "mafft_status", lambda: {"available": False, "reason": "Synthetic failed runtime integrity"})
        tool = next(item for item in client.get("/api/tools").json() if item["tool_id"] == "mafft_msa")
        capability = next(item for item in client.get("/api/capabilities").json() if item["id"] == "msa")
        assert tool["available"] is False and capability["available"] is False
        assert capability["status"] == "planned"
        response = submit(client, record)
        assert response.status_code == 503 and "runtime integrity" in response.json()["detail"]
        assert client.get("/api/tasks").json() == []


@pytest.mark.parametrize("state", ["changed", "missing"])
def test_original_integrity_checked_before_submission(tmp_path, available, state):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        record = upload(client)
        path = client.app.state.store.path(record["id"])
        if state == "changed":
            path.write_bytes(b"changed by synthetic integrity test")
        else:
            path.unlink()
        assert submit(client, record).status_code == 409
        assert client.get("/api/tasks").json() == []


def test_queued_input_is_reverified_on_execution(tmp_path, available):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        record = upload(client)
        response = submit(client, record)
        assert response.status_code == 202
        client.app.state.store.path(record["id"]).write_bytes(b"changed after queuing")
    with TestClient(create_app(tmp_path)) as client:
        task = wait(client, response.json()["id"])
        assert task["status"] == "failed" and "SHA-256" in task["error"]
        assert task["results"] == []


def test_verified_original_bytes_bypass_uppercase_summary_parser_and_cancel(tmp_path, available, monkeypatch):
    content = '\ufeff>duplicate  原始 α  \r\nAcDefG\r\n>duplicate second\r\nAcDG\r\n'.encode('utf-8')
    entered = threading.Event()
    seen = []
    validation = mafft.validate_input

    def validate(original, parameters):
        seen.append(original)
        return validation(original, parameters)

    def forbidden_summary(*args):
        raise AssertionError("MAFFT must not use the uppercasing sequence_summary parser")

    def execute(original, parameters, work_dir, cancelled=None):
        assert original == content and parameters == PARAMETERS
        assert Path(work_dir).is_dir()
        entered.set()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if cancelled():
                raise mafft.MafftCancelled("Synthetic executor acknowledged cancellation")
            time.sleep(.01)
        raise AssertionError("Cancellation did not reach the executor")

    monkeypatch.setattr(mafft, "validate_input", validate)
    monkeypatch.setattr(mafft, "align_fasta", execute)
    monkeypatch.setattr(task_module, "parse_file", forbidden_summary)
    with TestClient(create_app(tmp_path)) as client:
        record = upload(client, content)
        task = submit(client, record).json()
        assert entered.wait(4)
        assert client.post(f"/api/tasks/{task['id']}/cancel").json()["status"] in {"cancelling", "cancelled"}
        task = wait(client, task["id"])
        assert task["status"] == "cancelled" and task["results"] == []
        assert seen == [content, content]
        assert client.get(f"/api/files/{record['id']}/download").content == content
        assert list(client.app.state.store.scratch.iterdir()) == []


@pytest.mark.parametrize("previous", ["queued-cancel", "running", "cancelling", "obsolete-version"])
def test_queue_cancel_and_restart_recovery(tmp_path, available, previous):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        task = submit(client, upload(client)).json()
        if previous == "queued-cancel":
            task = client.post(f"/api/tasks/{task['id']}/cancel").json()
            assert task["status"] == "cancelled"
            assert client.post(f"/api/tasks/{task['id']}/cancel").json() == task
        else:
            with client.app.state.store.connect() as connection:
                if previous == "obsolete-version":
                    connection.execute("UPDATE tasks SET tool_version='obsolete' WHERE id=?", (task["id"],))
                else:
                    connection.execute("UPDATE tasks SET status=?,started_at=created_at WHERE id=?", (previous, task["id"]))
    with TestClient(create_app(tmp_path)) as client:
        recovered = client.get(f"/api/tasks/{task['id']}").json()
        assert recovered["status"] == ("cancelled" if previous == "queued-cancel" else "interrupted")
        assert recovered["results"] == [] and recovered["finished_at"]


def fake_output(content, parameters):
    report = {"method": "Synthetic API failure fixture, not a scientific result", "input": {"sha256": hashlib.sha256(content).hexdigest()},
              "parameters": parameters, "tool": {"name": "Synthetic test stub"}, "execution": {}, "policy": {}, "limitations": []}
    return {"report": report, "artifacts": [{"name": name, "content": b"synthetic", "media_type": mime} for name, mime in MIMES.items() if name != "provenance.json"]}


@pytest.mark.parametrize("corruption", ["incomplete", "wrong-sha", "wrong-file-id", "wrong-parameters", "wrong-mime"])
def test_invalid_engine_output_never_publishes(tmp_path, available, monkeypatch, corruption):
    def execute(content, parameters, work_dir, cancelled=None):
        output = fake_output(content, parameters)
        if corruption == "incomplete":
            output["artifacts"].pop()
        elif corruption == "wrong-sha":
            output["report"]["input"]["sha256"] = "wrong"
        elif corruption == "wrong-file-id":
            output["report"]["input"]["file_id"] = "another-file"
        elif corruption == "wrong-parameters":
            output["report"]["parameters"] = {"sequence_type": "auto"}
        else:
            output["artifacts"][0]["media_type"] = "text/html"
        return output

    monkeypatch.setattr(mafft, "align_fasta", execute)
    with TestClient(create_app(tmp_path)) as client:
        response = submit(client, upload(client))
        assert response.status_code == 202
        task = wait(client, response.json()["id"])
        assert task["status"] == "failed" and "MAFFT" in task["error"]
        assert task["results"] == []
        assert list(client.app.state.store.results.iterdir()) == []
        assert list(client.app.state.store.scratch.iterdir()) == []


@pytest.mark.parametrize("sequence_type,letters", [
    ("protein", ["AcDEFGHIKLMNPQRSTVWY", "AcDEFGHIKLNPQRSTVWY", "AcDEFGHIKLMNPQRSVWY"]),
    ("dna", ["AcGTRYSWKMBDHVNACGT", "AcGTRYSKMBDHVNACGT", "AcGTRYSWKMBDHVACGT"]),
    ("rna", ["AcGURYSWKMBDHVNACGU", "AcGURYSKMBDHVNACGU", "AcGURYSWKMBDHVACGU"]),
])
def test_native_queue_completion_artifacts_provenance_and_restart(tmp_path, sequence_type, letters):
    assert mafft.tool_status()["available"], "Native MAFFT is mandatory for release acceptance"
    headers = ["duplicate  原始 α  ", "duplicate second", "third record"]
    content = ("\ufeff" + "".join(f">{header}\r\n{sequence}\r\n" for header, sequence in zip(headers, letters))).encode("utf-8")
    params = {**PARAMETERS, "sequence_type": sequence_type}
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        record = upload(client, content)
        response = submit(client, record, {"sequence_type": sequence_type})
        assert response.status_code == 202, response.text
        assert response.json()["status"] == "queued"
    with TestClient(create_app(tmp_path)) as client:
        task = wait(client, response.json()["id"])
        assert task["status"] == "completed", task
        assert task["parameters"] == params and task["tool_version"] == "0.1.0"
        assert len(task["logs"]) >= 4
        artifacts = {item["name"]: item for item in task["results"]}
        assert set(artifacts) == set(MIMES)
        contents = {}
        for name, artifact in artifacts.items():
            download = client.get(artifact["download_url"])
            raw = client.get(artifact["raw_url"])
            assert download.status_code == raw.status_code == 200
            assert raw.content == download.content
            assert download.headers["content-type"].split(";")[0] == raw.headers["content-type"].split(";")[0] == MIMES[name]
            assert download.headers["content-disposition"].startswith("attachment") and raw.headers["content-disposition"].startswith("inline")
            assert hashlib.sha256(download.content).hexdigest() == artifact["sha256"] == raw.headers["x-content-sha256"]
            contents[name] = download.content
        report = json.loads(contents["msa.json"])
        provenance = json.loads(contents["provenance.json"])
        assert report["input"]["file_id"] == record["id"] and report["input"]["sha256"] == record["sha256"]
        assert report["parameters"] == params
        assert [row["source_header"] for row in report["records"]] == headers
        assert [row["row_id"] for row in report["records"]] == ["seq_000001", "seq_000002", "seq_000003"]
        assert [row["source_id"] for row in report["records"]] == ["duplicate", "duplicate", "third"]
        assert [row["source_sequence"] for row in report["records"]] == letters
        assert [row["aligned_sequence"].replace("-", "") for row in report["records"]] == letters
        for row in report["records"]:
            source_position = 0
            for column, symbol in enumerate(row["aligned_sequence"], 1):
                if symbol == "-":
                    assert row["alignment_to_source"][column - 1] is None
                else:
                    source_position += 1
                    assert row["alignment_to_source"][column - 1] == source_position
                    assert row["source_to_alignment"][source_position - 1] == column
        assert provenance["parameters"] == params and provenance["tool_version"] == "0.1.0"
        assert provenance["input"] == provenance["inputs"][0]
        assert provenance["input"]["role"] == "primary" and provenance["input"]["sha256"] == record["sha256"]
        assert provenance["tool"] == report["tool"] and provenance["execution"] == report["execution"]
        assert provenance["policy"] == report["policy"]
        assert provenance["runtime_versions"]["structuralab"] == APP_VERSION
        assert len(provenance["artifacts"]) == 5
        for artifact in provenance["artifacts"]:
            assert hashlib.sha256(contents[artifact["name"]]).hexdigest() == artifact["sha256"]
        metadata = list(csv.DictReader(io.StringIO(contents["sequence_metadata.csv"].decode("utf-8-sig"))))
        assert [row["source_header"] for row in metadata] == headers
        assert client.get(f"/api/files/{record['id']}/download").content == content
        assert list(client.app.state.store.scratch.iterdir()) == []
    with TestClient(create_app(tmp_path, start_worker=False)) as restarted:
        assert restarted.get(f"/api/tasks/{task['id']}").json() == task
        for name, artifact in artifacts.items():
            assert restarted.get(artifact["download_url"]).content == contents[name]
        assert restarted.get(f"/api/files/{record['id']}/download").content == content
        corrupted = artifacts["alignment.fasta"]
        restarted.app.state.store.result_path(corrupted["id"]).write_bytes(b"synthetic corruption")
        assert restarted.get(corrupted["raw_url"]).status_code == restarted.get(corrupted["download_url"]).status_code == 409
