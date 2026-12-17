"""Bound query work and preserve source/report semantics on large local reads."""
from contextlib import contextmanager
import hashlib
import json
import sqlite3
from uuid import uuid4

from fastapi.testclient import TestClient

from apps.api.main import create_app
from engines.structure.parser import parse_fasta


def test_long_wrapped_fasta_preserves_records_headers_and_original_bytes(tmp_path):
    # A valid 2.4 MB, 40,000-line record previously copied its entire accumulated
    # string on every line. This remains within the ordinary 25 MiB upload cap.
    sequence_line = "acgtbzxuoj" * 6
    original = ("\ufeff>same 合成软件测试，不代表生物序列\r\n" + (sequence_line + "\r\n") * 40000
                + "\r\n>same second duplicate record\r\n aa \r\nCc\r\n").encode("utf-8")
    path = tmp_path / "SYNTHETIC_LONG_WRAPPED.fasta"
    path.write_bytes(original)
    report = parse_fasta(path)
    assert report["records"] == [
        {"id": "same", "description": "same 合成软件测试，不代表生物序列", "sequence": sequence_line.upper() * 40000, "length": 2400000},
        {"id": "same", "description": "same second duplicate record", "sequence": "AACC", "length": 4},
    ]
    assert report["summary"] == {"record_count": 2, "residue_count": 2400004}
    assert report["warnings"] == ["Duplicate FASTA identifiers are retained as separate input records"]
    assert path.read_bytes() == original


def test_wrapped_fasta_api_retains_hash_and_sequence_summary_contract(tmp_path):
    original = b">SYNTHETIC_WRAPPED format test only\n" + b"acgtn\n" * 20000 + b">tail\nxy\nz\n"
    with TestClient(create_app(tmp_path / "data", start_worker=False)) as client:
        project = client.get("/api/projects").json()[0]["id"]
        uploaded = client.post("/api/files", data={"project_id": project}, files={"file": ("SYNTHETIC.fasta", original)})
        assert uploaded.status_code == 201
        record = uploaded.json()
        response = client.get(f"/api/files/{record['id']}/sequence")
        assert response.status_code == 200
        report = response.json()
        assert report["input_sha256"] == record["sha256"] == hashlib.sha256(original).hexdigest()
        assert report["file_id"] == record["id"] and report["parser_version"] == "0.2.0"
        assert report["records"][0]["sequence"] == "ACGTN" * 20000
        assert report["records"][1]["sequence"] == "XYZ"
        assert report["summary"] == {"record_count": 2, "residue_count": 100003}
        assert client.get(f"/api/files/{record['id']}/download").content == original


def seed_files(store, project, count, *, imported=False):
    expected = []
    with store.connect() as db:
        for index in range(count):
            record = {"id": str(uuid4()), "project_id": project, "name": f"SYNTHETIC_{index:04}.cif", "format": "cif", "size": 10,
                      "sha256": "a" * 64, "created_at": f"2026-11-19T00:{index // 60:02}:{index % 60:02}Z",
                      "version": 1, "source_type": "unknown", "validation": {"status": "valid", "checks": [], "warnings": ["Synthetic metadata fixture"]}}
            db.execute("INSERT INTO files VALUES (?,?,?,?,?,?,?,?,?,?)", (*[record[key] for key in ("id", "project_id", "name", "format", "size", "sha256", "created_at", "version", "source_type")], json.dumps(record["validation"])))
            if imported or index % 2:
                source = {"provider": "rcsb_pdb", "requested_id": "1CRN", "canonical_id": "pdb_00001crn", "entry_id": "1CRN",
                          "url": "https://files.rcsb.org/download/pdb_00001crn.cif", "retrieved_at": record["created_at"],
                          "sha256": record["sha256"], "size": record["size"], "etag": '"original-etag"', "last_modified": None}
                db.execute("INSERT INTO file_import_sources VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (record["id"], project, str(uuid4()), *source.values()))
                record["import_source"] = source
            expected.append(record)
    return sorted(expected, key=lambda item: item["created_at"], reverse=True)


def test_file_listing_batches_import_sources_and_preserves_scope_and_exact_metadata(tmp_path, monkeypatch):
    with TestClient(create_app(tmp_path / "data", start_worker=False)) as client:
        project = client.get("/api/projects").json()[0]["id"]
        other = client.post("/api/projects", json={"name": "other"}).json()["id"]
        store = client.app.state.store
        expected = seed_files(store, project, 300)
        isolated = seed_files(store, other, 1, imported=True)
        queries, connections = [], []
        original = store.connect
        @contextmanager
        def traced():
            with original() as db:
                connections.append(db)
                db.set_trace_callback(queries.append)
                yield db
        monkeypatch.setattr(store, "connect", traced)
        def no_file_read(*_args):
            raise AssertionError("Metadata listing must not read original file bytes")
        monkeypatch.setattr(store, "path", no_file_read)
        for pid, records in ((other, isolated), (project, expected)):
            queries.clear(); connections.clear()
            response = client.get("/api/files", params={"project_id": pid})
            assert response.status_code == 200 and response.json() == records
            assert len(connections) == 2
            assert len([sql for sql in queries if sql.lstrip().upper().startswith("SELECT")]) == 2
        queries.clear(); connections.clear()
        all_files = client.get("/api/files").json()
        assert {item["id"]: item for item in all_files} == {item["id"]: item for item in expected + isolated}
        assert len(connections) == 1
        assert len([sql for sql in queries if sql.lstrip().upper().startswith("SELECT")]) == 1
        # Detail and list continue to expose identical fields for local/imported files.
        for record in expected[:2]:
            assert client.get(f"/api/files/{record['id']}").json() == record


def test_file_listing_and_import_provenance_share_one_snapshot_during_concurrent_write(tmp_path, monkeypatch):
    with TestClient(create_app(tmp_path / "data", start_worker=False)) as client:
        project = client.get("/api/projects").json()[0]["id"]
        store = client.app.state.store
        expected = seed_files(store, project, 3, imported=True)
        original = store.connect
        written = False
        def after_first_file_row(cursor, values):
            nonlocal written
            row = sqlite3.Row(cursor, values)
            if not written and "validation" in row.keys():
                written = True
                writer = sqlite3.connect(store.database)
                try:
                    writer.execute("UPDATE files SET name='changed-' || name WHERE project_id=?", (project,))
                    writer.execute("UPDATE file_import_sources SET etag='changed after file read' WHERE project_id=?", (project,))
                    writer.commit()
                finally:
                    writer.close()
            return row
        @contextmanager
        def concurrent():
            with original() as db:
                db.row_factory = after_first_file_row
                yield db
        monkeypatch.setattr(store, "connect", concurrent)
        first = client.get("/api/files", params={"project_id": project})
        assert first.status_code == 200 and written
        assert first.json() == expected
        second = client.get("/api/files", params={"project_id": project}).json()
        assert all(item["name"].startswith("changed-SYNTHETIC_") and item["import_source"]["etag"] == "changed after file read" for item in second)
