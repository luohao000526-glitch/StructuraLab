"""Browser export integrity, isolation, publication and backward-compatible storage."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sqlite3
import struct
import time
from uuid import uuid4
import zlib

from fastapi.testclient import TestClient
import pytest

from apps.api.main import create_app
from apps.api.registry import APP_VERSION
from apps.api import view_api
from apps.api.view_validation import MAX_PNG_BYTES, MAX_STATE_BYTES, MAX_VIEW_REQUEST_BYTES
from engines.structure import parser

FIXTURES = Path(__file__).parent / "fixtures"


def chunk(name, data=b""):
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(data, zlib.crc32(name)))


def png(width=256, height=256, *, raw=None, depth=8, color=6, interlace=0, middle=b""):
    if raw is None:
        raw = (b"\0" + b"\x50\xa0\xe0\xff" * width) * height
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, color, 0, 0, interlace))
            + middle + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND"))


PNG = png()


def upload(client, name="1CRN.pdb", project_id=None):
    response = client.post("/api/files", data={"project_id": project_id or client.get("/api/projects").json()[0]["id"]},
                           files={"file": (name, (FIXTURES / name).read_bytes())})
    assert response.status_code == 201, response.text
    return response.json()


def make_state(file, report, image=PNG, model_index=0):
    model = report["models"][model_index]
    return {"schema_version": "1", "app_version": "0.6.0", "molstar_version": "5.13.1",
            "capture_id": str(uuid4()), "created_at": "2026-11-15T09:30:00.123+08:00",
            "source": {"kind": "original", "project_id": file["project_id"], "file_id": file["id"], "result_id": None,
                       "task_id": None, "sha256": file["sha256"], "original_sha256": file["sha256"], "format": file["format"], "name": file["name"]},
            "model": {"id": model["model_id"], "index": model["index"], "atom_count": model["atom_count"]},
            "display": {"representation": "cartoon", "color": "chain-id", "waters": False, "background": "#f3f6fa", "polymer_fallback": False},
            "selection": {"index_semantics": "molstar-5.13.1-atomic-unit-order", "atom_indices": [0, 2, 4], "count": 3, "chain_key": None, "residue_key": None},
            "camera": {"mode": "perspective", "fov": .785398, "position": [15, 2, 60], "up": [0, 1, 0], "target": [1, 2, 3],
                       "radius": 10, "radiusMax": 20, "fog": 50, "clipFar": True, "minNear": 5, "minFar": 0},
            "image": {"width": 256, "height": 256, "transparent": False, "mime_type": "image/png", "sha256": hashlib.sha256(image).hexdigest()}}


def submit(client, state, image=PNG, title="结构视图", **fields):
    return client.post("/api/view-exports", data={"project_id": state["source"]["project_id"], "title": title, "state": json.dumps(state), **fields},
                       files={"image": ("../untrusted-name.png", image, "image/png")})


def artifact_url(view, name, **extra):
    return f"/api/view-exports/{view['id']}/artifacts/{name}", {"project_id": view["project_id"], **extra}


def full(client, view):
    return client.get(f"/api/view-exports/{view['id']}", params={"project_id": view["project_id"]})


def assert_empty(client):
    store = client.app.state.store
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM view_exports").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM view_export_artifacts").fetchone()[0] == 0
    assert list(store.view_artifacts.iterdir()) == []


@pytest.fixture
def sample(tmp_path):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        file = upload(client)
        report = client.get(f"/api/files/{file['id']}/structure").json()
        yield client, file, report, make_state(file, report)


def prepared_state(client, file):
    worker = client.app.state.worker
    worker.start()
    try:
        task = client.post("/api/tasks", json={"file_id": file["id"], "tool_id": "structure_prepare", "parameters": {}}).json()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            task = client.get(f"/api/tasks/{task['id']}").json()
            if task["status"] in {"completed", "failed", "cancelled"}:
                break
            time.sleep(.01)
        assert task["status"] == "completed", task
    finally:
        worker.stop()
    result = next(item for item in task["results"] if item["name"] == "prepared.cif")
    report = client.get(f"/api/results/{result['id']}/structure").json()
    state = make_state(file, report)
    state["source"].update(kind="prepared", task_id=task["id"], result_id=result["id"], format="cif", name="prepared.cif", sha256=result["sha256"])
    return state, task


def test_original_export_artifacts_provenance_immutable_restart(sample):
    client, file, report, state = sample
    old_tasks = client.get("/api/tasks").json()
    old_files = client.get("/api/files").json()
    state["selection"].update(chain_key=report["chains"][0]["key"], residue_key=report["residues"][0]["key"])
    response = submit(client, state)
    assert response.status_code == 201, response.text
    view = response.json()
    assert set(view) == {"id", "project_id", "title", "created_at", "source_kind", "source_file_id", "source_result_id", "capture_id", "state", "artifacts"}
    assert view["state"] == state and view["source_file_id"] == file["id"] and view["source_result_id"] is None
    assert view["created_at"] != state["created_at"]
    assert client.get("/api/tasks").json() == old_tasks and client.get("/api/files").json() == old_files
    bodies = {}
    for item in view["artifacts"]:
        url, params = artifact_url(view, item["name"])
        result = client.get(url, params=params)
        assert result.status_code == 200 and result.headers["content-disposition"].startswith("attachment;")
        assert result.headers["content-type"].startswith(item["media_type"])
        assert result.headers["x-content-sha256"] == item["sha256"] == hashlib.sha256(result.content).hexdigest()
        assert result.headers["x-content-type-options"] == "nosniff"
        assert len(result.content) == item["size"]
        bodies[item["name"]] = result.content
    assert bodies["view.png"] == PNG and json.loads(bodies["view-state.json"]) == state
    provenance = json.loads(bodies["provenance.json"])
    assert provenance["capture_origin"] == "client_molstar" and provenance["backend"] == "browser"
    assert provenance["validation_scope"] == ["source_integrity", "state_schema", "selection_bounds", "png_integrity"]
    assert provenance["app_version"] == APP_VERSION and provenance["molstar_version"] == "5.13.1"
    assert provenance["source"]["sha256"] == file["sha256"] and provenance["source"]["size"] == file["size"]
    assert provenance["source"]["original_version"] == file["version"]
    assert provenance["capture_id"] == state["capture_id"] and provenance["view_export_id"] == view["id"]
    assert provenance["artifacts"] == [next(item for item in view["artifacts"] if item["name"] == name) for name in ("view.png", "view-state.json")]
    url, params = artifact_url(view, "view.png", download="false")
    assert client.get(url, params=params).headers["content-disposition"].startswith("inline;")
    assert full(client, view).json() == view
    summaries = client.get("/api/view-exports", params={"project_id": file["project_id"]}).json()
    assert len(summaries) == 1 and "state" not in summaries[0]
    assert (summaries[0]["source_name"], summaries[0]["model_id"], summaries[0]["width"], summaries[0]["height"]) == (file["name"], "1", 256, 256)
    assert next(item for item in client.get("/api/capabilities").json() if item["id"] == "figures")["status"] == "available"
    with TestClient(create_app(client.app.state.store.root, start_worker=False)) as restarted:
        assert full(restarted, view).json() == view
        assert restarted.get("/api/files").json() == old_files and restarted.get("/api/tasks").json() == old_tasks


def test_prepared_export_real_task_and_result_source(sample):
    client, file, _, _ = sample
    state, task = prepared_state(client, file)
    response = submit(client, state)
    assert response.status_code == 201, response.text
    view = response.json()
    assert view["source_kind"] == "prepared" and view["source_result_id"] == state["source"]["result_id"]
    assert full(client, view).json() == view
    url, params = artifact_url(view, "provenance.json")
    source = client.get(url, params=params).json()["source"]
    assert source["task_id"] == task["id"] and source["original_sha256"] == file["sha256"]
    assert client.get("/api/tasks").json() == [task] and len(client.get("/api/files").json()) == 1


def test_nondefault_nmr_model_and_hints(sample):
    client, _, _, _ = sample
    file = upload(client, "1D3Z.cif")
    report = client.get(f"/api/files/{file['id']}/structure").json()
    state = make_state(file, report, model_index=1)
    state["camera"]["mode"] = "orthographic"
    state["display"].update(representation="ball-and-stick", color="element-symbol", polymer_fallback=True, waters=True)
    state["selection"]["chain_key"] = next(item["key"] for item in report["chains"] if item["model_id"] == "2")
    response = submit(client, state)
    assert response.status_code == 201, response.text
    assert full(client, response.json()).json()["state"] == state
    state["capture_id"] = str(uuid4())
    state["selection"]["chain_key"] = report["chains"][0]["key"]
    assert submit(client, state).status_code == 422


@pytest.mark.parametrize("path,value", [
    ("schema_version", "2"), ("app_version", "0.5.0"), ("molstar_version", "5.13.0"), ("capture_id", "arbitrary"),
    ("created_at", "2026-11-15"), ("created_at", "2026-11-15T09:00:00"), ("script", "alert(1)"),
    ("source.name", "fake.pdb"), ("source.format", "cif"), ("source.sha256", "0" * 64),
    ("source.original_sha256", "0" * 64), ("source.result_id", str(uuid4())),
    ("model.id", "missing"), ("model.index", 1), ("model.index", False), ("model.atom_count", 326), ("model.atom_count", 100001),
    ("display.representation", "script"), ("display.color", "arbitrary"), ("display.waters", 1), ("display.background", "#FF0000"),
    ("selection.index_semantics", "parser"), ("selection.count", 5), ("selection.atom_indices", [0, 0, 1]),
    ("selection.atom_indices", [2, 1, 0]), ("selection.atom_indices", [-1, 2, 4]), ("selection.atom_indices", [0, 2, 327]),
    ("selection.atom_indices", [False, 2, 4]), ("selection.chain_key", "missing"), ("selection.residue_key", "missing"),
    ("camera.position", [1, 2]), ("camera.position", [1, 2, 3]), ("camera.up", [0, 0, 0]),
    ("camera.radius", -1), ("camera.fov", 0), ("camera.fov", "0.7"), ("camera.fov", True),
    ("camera.minNear", float("inf")), ("camera.fog", float("nan")), ("camera.extra", 1),
    ("image.width", 255), ("image.width", 4097), ("image.width", "256"), ("image.mime_type", "image/svg+xml"),
    ("image.sha256", "0" * 64), ("image.transparent", 0)
])
def test_strict_state_and_source_claim_rejections(sample, path, value):
    client, _, _, state = sample
    target = state
    parts = path.split(".")
    for part in parts[:-1]:
        target = target[part]
    target[parts[-1]] = value
    result = submit(client, state)
    assert result.status_code == 422, (path, result.text)
    assert_empty(client)


@pytest.mark.parametrize("title", ["", "   ", "x" * 121, "bad\x00title"])
def test_invalid_titles(sample, title):
    client, _, _, state = sample
    assert submit(client, state, title=title).status_code == 422
    assert_empty(client)


def test_duplicate_json_keys_unknown_form_fields_and_malformed_json(sample):
    client, _, _, state = sample
    for text in ('{"schema_version":"1","schema_version":"1"}', "{", "[" * 2000):
        result = client.post("/api/view-exports", data={"project_id": state["source"]["project_id"], "title": "x", "state": text}, files={"image": ("x.png", PNG)})
        assert result.status_code == 422, result.text
    assert submit(client, state, extra="bad").status_code == 422
    assert_empty(client)


def test_idempotent_concurrent_save_and_changed_content_conflict(sample):
    client, _, _, state = sample
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: submit(client, state), range(4)))
    assert sorted(item.status_code for item in results) == [200, 200, 200, 201]
    assert len({item.json()["id"] for item in results}) == 1
    assert all(item.json() == results[0].json() for item in results)
    assert submit(client, state, title="changed").status_code == 409
    changed = deepcopy(state)
    changed["camera"]["position"][0] = 12
    assert submit(client, changed).status_code == 409
    changed = deepcopy(state)
    image = png(raw=(b"\0" + b"\xff\0\0\xff" * 256) * 256)
    changed["image"]["sha256"] = hashlib.sha256(image).hexdigest()
    assert submit(client, changed, image).status_code == 409
    assert len(list(client.app.state.store.view_artifacts.iterdir())) == 3


def test_cross_project_reads_sources_and_unknown_ids(sample):
    client, file, _, state = sample
    view = submit(client, state).json()
    other = client.post("/api/projects", json={"name": "Other"}).json()["id"]
    assert client.get(f"/api/view-exports/{view['id']}", params={"project_id": other}).status_code == 404
    url, params = artifact_url(view, "view.png")
    assert client.get(url, params={**params, "project_id": other}).status_code == 404
    assert client.get("/api/view-exports", params={"project_id": other}).json() == []
    assert submit(client, state, project_id=other).status_code == 404
    state["source"]["project_id"] = other
    assert submit(client, state).status_code == 404
    state["source"]["project_id"] = file["project_id"]
    state["source"]["file_id"] = str(uuid4())
    assert submit(client, state).status_code == 404
    assert client.get(f"/api/view-exports/{uuid4()}", params=params).status_code == 404
    assert client.get(f"/api/view-exports/{view['id']}/artifacts/evil", params=params).status_code == 404


@pytest.mark.parametrize("mutation", ["wrong_tool", "wrong_name", "wrong_task", "wrong_original", "incomplete", "foreign_project", "task_sha"])
def test_forged_or_ineligible_prepared_results(sample, mutation):
    client, file, _, _ = sample
    state, task = prepared_state(client, file)
    store = client.app.state.store
    with store.connect() as db:
        if mutation == "wrong_tool":
            db.execute("UPDATE tasks SET tool_id='usalign_pairwise' WHERE id=?", (task["id"],))
        elif mutation == "wrong_name":
            db.execute("UPDATE results SET name='overlay.cif' WHERE id=?", (state["source"]["result_id"],))
        elif mutation == "wrong_task":
            state["source"]["task_id"] = str(uuid4())
        elif mutation == "wrong_original":
            other_file = upload(client)
            state["source"]["file_id"] = other_file["id"]
        elif mutation == "incomplete":
            db.execute("UPDATE tasks SET status='running' WHERE id=?", (task["id"],))
        elif mutation == "foreign_project":
            other = client.post("/api/projects", json={"name": "Other"}).json()["id"]
            db.execute("UPDATE tasks SET project_id=? WHERE id=?", (other, task["id"]))
        elif mutation == "task_sha":
            db.execute("UPDATE tasks SET input_sha256=? WHERE id=?", ("0" * 64, task["id"]))
    expected = 404 if mutation in {"incomplete", "foreign_project"} else 409 if mutation == "task_sha" else 422
    assert submit(client, state).status_code == expected
    assert_empty(client)


@pytest.mark.parametrize("source_kind,missing", [("original", False), ("original", True), ("prepared", False), ("prepared", True)])
def test_corrupt_or_missing_source_and_archived_png(sample, source_kind, missing):
    client, file, _, state = sample
    if source_kind == "prepared":
        state, _ = prepared_state(client, file)
    view = submit(client, state).json()
    store = client.app.state.store
    path = store.path(file["id"]) if source_kind == "original" else store.result_path(state["source"]["result_id"])
    if missing:
        path.unlink()
    else:
        path.write_bytes(b"tampered")
    assert full(client, view).status_code == 409
    state["capture_id"] = str(uuid4())
    assert submit(client, state).status_code == 409
    url, params = artifact_url(view, "view.png")
    assert client.get(url, params=params).content == PNG


@pytest.mark.parametrize("name,missing", [(name, missing) for name in ("view.png", "view-state.json", "provenance.json") for missing in (False, True)])
def test_corrupt_missing_artifact_or_state_blocks_read_and_retry(sample, name, missing):
    client, _, _, state = sample
    view = submit(client, state).json()
    store = client.app.state.store
    with store.connect() as db:
        item = db.execute("SELECT * FROM view_export_artifacts WHERE view_export_id=? AND name=?", (view["id"], name)).fetchone()
    path = store.view_artifact_path(item["id"])
    if missing:
        path.unlink()
    else:
        path.write_bytes(b"corrupt")
    url, params = artifact_url(view, name)
    assert client.get(url, params=params).status_code == 409
    assert full(client, view).status_code == 409
    assert submit(client, state).status_code == 409


def test_database_state_tampering_and_pagination(sample):
    client, file, _, state = sample
    first = submit(client, state).json()
    state["capture_id"] = str(uuid4())
    second = submit(client, state).json()
    assert client.get("/api/view-exports", params={"project_id": file["project_id"], "limit": 1}).json()[0]["id"] == second["id"]
    assert client.get("/api/view-exports", params={"project_id": file["project_id"], "offset": 1, "limit": 1}).json()[0]["id"] == first["id"]
    for value in ({"limit": 101}, {"limit": 0}, {"offset": -1}):
        assert client.get("/api/view-exports", params={"project_id": file["project_id"], **value}).status_code == 422
    with client.app.state.store.connect() as db:
        db.execute("UPDATE view_exports SET state='{}' WHERE id=?", (first["id"],))
    assert full(client, first).status_code == 409


def test_same_verified_byte_snapshot_even_when_original_changes_during_parse(sample, monkeypatch):
    client, file, _, state = sample
    original = parser.parse_structure
    def replaced(path, format):
        assert Path(path) != client.app.state.store.path(file["id"])
        client.app.state.store.path(file["id"]).write_bytes(b"external concurrent edit")
        return original(path, format)
    monkeypatch.setattr(parser, "parse_structure", replaced)
    result = submit(client, state)
    assert result.status_code == 201, result.text
    assert full(client, result.json()).status_code == 409
    assert list(client.app.state.store.scratch.iterdir()) == []


@pytest.mark.parametrize("failure", ["write", "database"])
def test_publication_failure_has_no_record_or_owned_files(sample, monkeypatch, failure):
    client, _, _, state = sample
    store = client.app.state.store
    if failure == "write":
        original_write = view_api._write_artifact
        calls = 0
        def fail(path, content, created):
            nonlocal calls
            original_write(path, content, created)
            calls += 1
            if calls == 2:
                raise OSError("simulated storage failure")
        monkeypatch.setattr(view_api, "_write_artifact", fail)
    else:
        original_connect = store.connect
        class BrokenPublication:
            def __init__(self, connection):
                self.connection = connection
            def execute(self, sql, *args):
                if sql.startswith("INSERT INTO view_export_artifacts"):
                    raise sqlite3.OperationalError("simulated database failure")
                return self.connection.execute(sql, *args)
        @contextmanager
        def fail_connect():
            with original_connect() as connection:
                yield BrokenPublication(connection)
        monkeypatch.setattr(store, "connect", fail_connect)
    with pytest.raises((OSError, sqlite3.OperationalError)):
        submit(client, state)
    assert_empty(client)


def test_v3_migration_preserves_every_legacy_row_and_file(tmp_path):
    old_tables = ("projects", "files", "tasks", "task_inputs", "task_logs", "results")
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        file = upload(client)
        state, task = prepared_state(client, file)
        store = client.app.state.store
        with store.connect() as db:
            rows = {name: [tuple(row) for row in db.execute(f"SELECT * FROM {name} ORDER BY rowid")] for name in old_tables}
            db.execute("DROP TABLE view_export_artifacts")
            db.execute("DROP TABLE view_exports")
            db.execute("PRAGMA user_version=3")
        originals = {path.name: path.read_bytes() for path in store.originals.iterdir()}
        results = {path.name: path.read_bytes() for path in store.results.iterdir()}
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        store = client.app.state.store
        with store.connect() as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 6
            assert {name: [tuple(row) for row in db.execute(f"SELECT * FROM {name} ORDER BY rowid")] for name in old_tables} == rows
        assert {path.name: path.read_bytes() for path in store.originals.iterdir()} == originals
        assert {path.name: path.read_bytes() for path in store.results.iterdir()} == results
        assert client.get(f"/api/tasks/{task['id']}").json() == task
        assert submit(client, state).status_code == 201


@pytest.mark.parametrize("image", [
    b"not PNG", PNG[:-1], PNG + b"trailing", PNG[:40] + bytes([PNG[40] ^ 1]) + PNG[41:],
    png(middle=chunk(b"acTL", struct.pack(">II", 1, 0))),
    png(raw=b"too short"), png(raw=(b"\0" + b"a" * 1024) * 257), png(raw=(b"\5" + b"a" * 1024) * 256),
    png(color=7), png(depth=7), png(color=3, raw=(b"\0" + b"\0" * 256) * 256),
    png(color=3, raw=(b"\0" + b"\xff" * 256) * 256, middle=chunk(b"PLTE", b"\xff\0\0")),
    png(color=3, raw=(b"\1" + b"\1" * 256) * 256, middle=chunk(b"PLTE", b"\xff\0\0\0\xff\0")),
    png(middle=chunk(b"ABCD", b"unknown critical")),
    PNG[:33] + chunk(b"IDAT", b"not zlib") + chunk(b"IEND"),
    PNG[:33] + chunk(b"IDAT", zlib.compress((b"\0" + b"a" * 1024) * 256) + b"suffix") + chunk(b"IEND"),
    PNG[:33] + chunk(b"IEND"), PNG[:33] + PNG[8:33] + PNG[33:],
])
def test_png_structural_rejections_before_publication(sample, image):
    client, _, _, state = sample
    state["image"]["sha256"] = hashlib.sha256(image).hexdigest()
    assert submit(client, state, image).status_code == 422
    assert_empty(client)


def test_png_palette_and_adam7_valid_container(sample):
    client, _, _, state = sample
    palette = png(color=3, raw=(b"\0" + b"\0\1" * 128) * 256, middle=chunk(b"PLTE", b"\xff\0\0\0\xff\0"))
    adam7_rows = []
    for x, y, dx, dy in [(0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)]:
        w, h = (256 - x + dx - 1) // dx, (256 - y + dy - 1) // dy
        adam7_rows.append((b"\0" + b"\x40\x80\xc0\xff" * w) * h)
    for image in [palette, png(raw=b"".join(adam7_rows), interlace=1)]:
        state["capture_id"] = str(uuid4())
        state["image"]["sha256"] = hashlib.sha256(image).hexdigest()
        result = submit(client, state, image)
        assert result.status_code == 201, result.text


@pytest.mark.parametrize("filtering", [0, 1, 2, 3, 4])
def test_indexed_png_filters_restore_palette_values(sample, filtering):
    client, _, _, state = sample
    pixels = []
    previous = [0] * 256
    for _ in range(256):
        row = [index % 2 for index in range(256)]
        encoded = bytearray([filtering])
        for x, value in enumerate(row):
            left, above, upper_left = row[x - 1] if x else 0, previous[x], previous[x - 1] if x else 0
            if filtering == 0:
                predictor = 0
            elif filtering == 1:
                predictor = left
            elif filtering == 2:
                predictor = above
            elif filtering == 3:
                predictor = (left + above) // 2
            else:
                estimate = left + above - upper_left
                candidates = [left, above, upper_left]
                predictor = min(candidates, key=lambda candidate: abs(estimate - candidate))
            encoded.append((value - predictor) % 256)
        previous = row
        pixels.append(bytes(encoded))
    image = png(color=3, raw=b"".join(pixels), middle=chunk(b"PLTE", b"\xff\0\0\0\xff\0"))
    state["image"]["sha256"] = hashlib.sha256(image).hexdigest()
    result = submit(client, state, image)
    assert result.status_code == 201, result.text


def test_png_dimensions_and_pixel_bound(sample):
    client, _, _, state = sample
    state["image"].update(width=257)
    assert submit(client, state).status_code == 422
    state["image"].update(width=4096, height=4096)
    assert submit(client, state).status_code == 422
    assert_empty(client)


def test_upload_size_bounds_including_chunked_and_large_state(sample):
    client, _, _, state = sample
    assert submit(client, state, b"x" * (MAX_PNG_BYTES + 1)).status_code == 413
    result = client.post("/api/view-exports", data={"project_id": state["source"]["project_id"], "title": "x", "state": " " * (MAX_STATE_BYTES + 1)}, files={"image": ("x.png", PNG)})
    assert result.status_code == 413, result.text
    # Large but valid JSON whitespace must fit the advertised 2 MiB part limit.
    text = json.dumps(state) + " " * (1024 * 1024 + 1)
    result = client.post("/api/view-exports", data={"project_id": state["source"]["project_id"], "title": "x", "state": text}, files={"image": ("x.png", PNG)})
    assert result.status_code == 201, result.text
    assert client.post("/api/view-exports", headers={"content-length": str(MAX_VIEW_REQUEST_BYTES + 1)}).status_code == 413
    boundary = "limits-test"
    def stream():
        yield f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="x.png"\r\nContent-Type: image/png\r\n\r\n'.encode()
        for _ in range(11):
            yield b"x" * 1024 * 1024
        yield f"\r\n--{boundary}--\r\n".encode()
    assert client.post("/api/view-exports", content=stream(), headers={"content-type": f"multipart/form-data; boundary={boundary}"}).status_code == 413
