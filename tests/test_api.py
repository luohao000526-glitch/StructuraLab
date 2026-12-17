"""Synthetic format fixtures test upload integrity, not scientific accuracy."""
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from apps.api.main import create_app

PDB = b"HEADER    SYNTHETIC FORMAT FIXTURE\nATOM      1  CA  GLY A   1      11.000  12.000  13.000  1.00 20.00           C  \nEND\n"
CIF = b"data_synthetic\nloop_\n_atom_site.id\n_atom_site.Cartn_x\n_atom_site.Cartn_y\n_atom_site.Cartn_z\n1 11.0 12.0 13.0\n#\n"
FASTA = b">synthetic_sequence Format fixture only\nACDEFGHIKLMNPQRSTVWY\n"


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "data", start_worker=False)) as instance:
        yield instance


def project_id(client):
    return client.get("/api/projects").json()[0]["id"]


def upload(client, filename="sample.pdb", content=PDB, pid=None, **fields):
    return client.post("/api/files", data={"project_id": pid or project_id(client), **fields}, files={"file": (filename, content)})


def test_health_default_project_and_empty_stats(client):
    result = client.get("/api/health").json()
    assert result["status"] == "ok"
    assert result["phase"] == "1-7"
    assert client.get("/api/projects").json()[0]["name"] == "My Research"
    assert client.get("/api/stats").json() == {"project_count": 1, "file_count": 0, "total_bytes": 0, "formats": {"pdb": 0, "cif": 0, "fasta": 0}}


def test_project_create_edit_and_isolation(client):
    original = project_id(client)
    made = client.post("/api/projects", json={"name": " 新项目 ", "description": "Test"})
    assert made.status_code == 201
    pid = made.json()["id"]
    assert made.json()["name"] == "新项目"
    assert client.patch(f"/api/projects/{pid}", json={"name": "Renamed"}).json()["name"] == "Renamed"
    upload(client, pid=pid)
    assert len(client.get("/api/files", params={"project_id": original}).json()) == 0
    assert len(client.get("/api/files", params={"project_id": pid}).json()) == 1
    assert client.get("/api/stats", params={"project_id": pid}).json()["file_count"] == 1


@pytest.mark.parametrize("payload", [{"name": " "}, {"name": ""}, {"name": "a", "command": "shell"}, {"name": "a" * 101}])
def test_reject_bad_project_input(client, payload):
    assert client.post("/api/projects", json=payload).status_code == 422


@pytest.mark.parametrize("payload", [{}, {"name": None}, {"description": None}, {"name": "  "}])
def test_reject_bad_project_patch(client, payload):
    assert client.patch(f"/api/projects/{project_id(client)}", json=payload).status_code == 422


@pytest.mark.parametrize("name,content,fmt", [("sample.pdb", PDB, "pdb"), ("sample.ent", PDB, "pdb"),
    ("sample.cif", CIF, "cif"), ("sample.mmcif", CIF, "cif"), ("sample.fasta", FASTA, "fasta"), ("sample.FAA", FASTA, "fasta"), ("sample.fna", b">dna\nACGTN\n", "fasta")])
def test_upload_original_byte_integrity_and_metadata(client, name, content, fmt):
    response = upload(client, name, content, source_type="experimental")
    assert response.status_code == 201, response.text
    record = response.json()
    assert record["format"] == fmt
    assert record["sha256"] == hashlib.sha256(content).hexdigest()
    assert record["size"] == len(content)
    assert record["version"] == 1
    assert record["source_type"] == "experimental"
    assert record["validation"]["status"] == "valid"
    assert record["validation"]["warnings"]
    assert client.get(f"/api/files/{record['id']}").json() == record
    downloaded = client.get(f"/api/files/{record['id']}/download")
    assert downloaded.content == content
    assert downloaded.headers["x-content-type-options"] == "nosniff"
    assert "attachment" in downloaded.headers["content-disposition"]
    assert client.get(f"/api/files/{record['id']}/preview").json()["text"] == content.decode()


def test_versions_keep_originals_and_project_independence(client):
    first = upload(client).json()
    updated = PDB.replace(b"11.000", b"14.000")
    second = upload(client, content=updated).json()
    assert first["id"] != second["id"]
    assert second["version"] == 2
    assert first["sha256"] != second["sha256"]
    assert client.get(f"/api/files/{first['id']}/download").content == PDB
    other = client.post("/api/projects", json={"name": "Other"}).json()["id"]
    assert upload(client, pid=other).json()["version"] == 1


def test_concurrent_versions_are_unique(client):
    pid = project_id(client)
    with ThreadPoolExecutor(max_workers=4) as executor:
        responses = list(executor.map(lambda _: upload(client, pid=pid), range(4)))
    assert all(response.status_code == 201 for response in responses)
    assert sorted(response.json()["version"] for response in responses) == [1, 2, 3, 4]


@pytest.mark.parametrize("name,content", [
    ("bad.exe", PDB), ("empty.pdb", b""), ("binary.pdb", b"\x00\x01"), ("encoding.pdb", b"\xff\xfe"),
    ("fake.pdb", b"This is text"), ("short.pdb", b"ATOM      1"),
    ("nan.pdb", PDB.replace(b"  11.000", b"     nan")),
    ("inf.cif", CIF.replace(b"11.0", b"inf")),
    ("uneven.cif", CIF.replace(b"1 11.0 12.0 13.0", b"1 11.0 12.0")),
    ("missing.cif", b"data_empty\n_entry.id X\n"),
    ("scalar.cif", b"data_scalar\n_atom_site.Cartn_x 1\n_atom_site.Cartn_y 2\n_atom_site.Cartn_z 3\nloop_\n_other.id\nx\n"),
    ("duplicate.cif", CIF + b"_atom_site.Cartn_x 7\n"),
    ("dangling.cif", CIF + b"_missing.value\n"),
    ("incomplete-other.cif", CIF + b"loop_\n_test.a\n_test.b\none\n"),
    ("empty-other.cif", CIF + b"loop_\n_test.a\n_test.b\n"),
    ("duplicate-case.cif", CIF + b"_ATOM_SITE.CARTN_X 7\n"),
    ("unclosed.cif", CIF + b"_test.note 'Unclosed\n"),
    ("wrong.cif", b"no_data\n_atom_site.Cartn_x 1\n"),
    ("bad.fa", b"ACGT\n"), ("empty.fa", b">header\n"), ("empty-record.fa", b">a\n>b\nACG\n"),
    ("digits.fa", b">header\nACGT123\n"), ("gap.fa", b">header\nAC-G\n"), ("title.fa", b"> \nACGT\n"),
])
def test_reject_invalid_files_without_persistence(client, name, content):
    result = upload(client, name, content)
    assert result.status_code == 422, result.text
    assert client.get("/api/files").json() == []
    assert list(client.app.state.store.originals.iterdir()) == []


def test_reject_invalid_source_and_unknown_project(client):
    assert upload(client, source_type="assumed").status_code == 422
    assert upload(client, pid="not-a-project").status_code == 404
    assert client.get("/api/files", params={"project_id": "missing"}).status_code == 404
    assert client.get("/api/stats", params={"project_id": "missing"}).status_code == 404


@pytest.mark.parametrize("content", [
    CIF.lower(),
    CIF.replace(b"data_", b"DATA_").replace(b"loop_", b"LOOP_").replace(b"_atom_site.", b"_ATOM_SITE."),
    CIF + b"_test.note 'loop_ _not.a_tag'\n",
    CIF + b"_test.note\n;\nloop_\n_not.a_tag\n;\n",
    CIF.replace(b"11.0", b"11.0(2)"),
])
def test_cif_case_insensitivity_quoting_and_numeric_esd(client, content):
    response = upload(client, "valid.cif", content)
    assert response.status_code == 201, response.text
    assert client.get(f"/api/files/{response.json()['id']}/download").content == content


@pytest.mark.parametrize("name", ["../../escape.pdb", "C:\\users\\secret\\escape.pdb"])
def test_untrusted_paths_cannot_escape_storage(client, name):
    record = upload(client, name).json()
    assert record["name"] == "escape.pdb"
    assert client.app.state.store.path(record["id"]).parent == client.app.state.store.originals
    assert len(list(client.app.state.store.originals.iterdir())) == 1


def test_preview_is_bounded_and_preserves_original(client):
    content = b">large\n" + b"ACGT" * 5000
    record = upload(client, "large.fa", content).json()
    preview = client.get(f"/api/files/{record['id']}/preview").json()
    assert preview["truncated"] is True
    assert len(preview["text"].encode()) == 16384
    assert client.get(f"/api/files/{record['id']}/download").content == content


@pytest.mark.parametrize("change", ["same_size", "after_preview", "enlarged", "missing"])
def test_preview_rejects_changed_or_missing_original_even_beyond_preview(client, change):
    content = b">large\n" + b"ACGT" * 5000
    uploaded = upload(client, "large.fa", content)
    assert uploaded.status_code == 201, uploaded.text
    record = uploaded.json()
    path = client.app.state.store.path(record["id"])
    if change == "missing":
        path.unlink()
    elif change == "same_size":
        path.write_bytes(content.replace(b"ACGT", b"TCGT", 1))
    elif change == "after_preview":
        path.write_bytes(content[:-1] + b"A")
        assert path.read_bytes()[:16384] == content[:16384]
    else:
        path.write_bytes(content + b"A" * 1024)
    response = client.get(f"/api/files/{record['id']}/preview")
    assert response.status_code == 409
    assert "text" not in response.json()
    assert ("缺失" if change == "missing" else "SHA-256") in response.json()["detail"]
    # Failed preview never rewrites the stored upload identity or creates another version.
    assert client.get(f"/api/files/{record['id']}").json() == record
    assert client.get("/api/files").json() == [record]


def test_preview_returns_same_verified_snapshot_if_source_changes_later(client, monkeypatch):
    from apps.api import main

    record = upload(client).json()
    path = client.app.state.store.path(record["id"])
    verify = main.verified_bytes

    def verify_then_change(store, metadata, **options):
        content = verify(store, metadata, **options)
        path.write_bytes(PDB.replace(b"11.000", b"14.000"))
        return content

    monkeypatch.setattr(main, "verified_bytes", verify_then_change)
    response = client.get(f"/api/files/{record['id']}/preview")
    assert response.status_code == 200
    assert response.json() == {"text": PDB.decode(), "truncated": False, "encoding": "utf-8"}
    assert path.read_bytes() != PDB
    assert client.get(f"/api/files/{record['id']}/preview").status_code == 409


def test_restart_persists_metadata_and_original(tmp_path):
    directory = tmp_path / "persistent"
    with TestClient(create_app(directory)) as client:
        record = upload(client).json()
        pid = project_id(client)
    with TestClient(create_app(directory)) as restarted:
        assert project_id(restarted) == pid
        assert restarted.get(f"/api/files/{record['id']}").json() == record
        assert restarted.get(f"/api/files/{record['id']}/download").content == PDB
        assert upload(restarted).json()["version"] == 2


def test_missing_disk_file_returns_actionable_error(client):
    record = upload(client).json()
    client.app.state.store.path(record["id"]).unlink()
    assert client.get(f"/api/files/{record['id']}/download").status_code == 409


@pytest.mark.parametrize("corrupt_bytes", [PDB.replace(b"11.000", b"14.000"), PDB + b"X" * 1024])
def test_original_download_checks_actual_bytes_and_keeps_unicode_filename(client, corrupt_bytes):
    record = upload(client, "原始结构.pdb").json()
    response = client.get(f"/api/files/{record['id']}/download")
    assert response.status_code == 200
    assert response.content == PDB
    assert response.headers["content-disposition"].startswith("attachment; filename*=UTF-8''")
    assert "%E5%8E%9F" in response.headers["content-disposition"]
    assert response.headers["x-content-sha256"] == hashlib.sha256(response.content).hexdigest()
    # Same-size corruption must be caught by SHA, not only a length check.
    client.app.state.store.path(record["id"]).write_bytes(corrupt_bytes)
    corrupted = client.get(f"/api/files/{record['id']}/download")
    assert corrupted.status_code == 409
    assert "SHA-256" in corrupted.json()["detail"]


def test_size_limit(tmp_path):
    with TestClient(create_app(tmp_path / "limit", max_upload_bytes=64)) as client:
        assert upload(client).status_code == 413
        assert client.get("/api/files").json() == []


def test_streaming_request_limit_without_content_length(tmp_path):
    with TestClient(create_app(tmp_path / "chunked", max_upload_bytes=64)) as client:
        pid = project_id(client)
        boundary = "test-boundary"
        prefix = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"project_id\"\r\n\r\n{pid}\r\n"
                  f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"large.fa\"\r\n"
                  "Content-Type: application/octet-stream\r\n\r\n").encode()

        def stream():
            yield prefix
            for _ in range(10):
                yield b"A" * 65536
            yield f"\r\n--{boundary}--\r\n".encode()

        response = client.post("/api/files", content=stream(), headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        assert response.status_code == 413, response.text
        assert client.get("/api/files").json() == []


@pytest.mark.parametrize("origin", ["http://attacker.invalid", "null", "https://localhost:3000"])
def test_cross_origin_rejected_even_for_simple_multipart(client, origin):
    result = client.post("/api/files", headers={"Origin": origin}, data={"project_id": project_id(client)}, files={"file": ("sample.pdb", PDB)})
    assert result.status_code == 403
    assert client.get("/api/files").json() == []


def test_loopback_origins_and_host_boundary(client):
    assert client.get("/api/projects", headers={"Origin": "http://localhost:3000"}).status_code == 200
    assert client.get("/api/projects", headers={"Host": "attacker.invalid"}).status_code == 400
    assert client.get("/api/projects", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403


def test_capabilities_do_not_claim_advanced_analysis(client):
    result = client.get("/api/capabilities").json()
    assert {"projects", "files", "structure-parser", "molstar", "tasks"} <= {item["id"] for item in result if item["status"] == "available"}
    assert next(item for item in result if item["id"] == "analysis")["status"] == "planned"
    assert client.get("/api/tasks").status_code == 200
    assert client.get("/api/files/missing/structure").status_code == 404


def test_unknown_file_and_project(client):
    assert client.get("/api/files/missing").status_code == 404
    assert client.get("/api/files/missing/download").status_code == 404
    assert client.patch("/api/projects/missing", json={"name": "New"}).status_code == 404
