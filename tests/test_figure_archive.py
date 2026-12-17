"""Figure archive tests use only synthetic software fixtures."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import json
from threading import Event, Lock
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from apps.api import view_api
from apps.api.main import create_app
from test_view_exports_api import make_state, PNG, submit

PDB = (
    "HEADER    SOFTWARE TEST FIXTURE\n"
    "ATOM      1  N   GLY A   1       0.000   0.000   0.000  1.00 20.00           N  \n"
    "ATOM      2  CA  GLY A   1       1.100   0.000   0.000  1.00 20.00           C  \n"
    "ATOM      3  C   GLY A   1       2.000   0.500   0.000  1.00 20.00           C  \n"
    "ATOM      4  O   GLY A   1       2.000   1.000   0.000  1.00 20.00           O  \n"
    "ATOM      5  N   GLY A   2       3.000   0.000   0.000  1.00 20.00           N  \n"
    "ATOM      6  CA  GLY A   2       4.000   0.000   0.000  1.00 20.00           C  \n"
    "ATOM      7  C   GLY A   2       5.000   1.000   0.000  1.00 20.00           C  \n"
    "ATOM      8  O   GLY A   2       5.000   2.000   0.000  1.00 20.00           O  \n"
    "TER\nEND\n"
).encode("ascii")


@pytest.fixture
def model(tmp_path):
    with TestClient(create_app(tmp_path,start_worker=False)) as client:
        project=client.get("/api/projects").json()[0]["id"]
        response=client.post("/api/files",data={"project_id":project},files={"file":("synthetic.pdb",PDB)})
        assert response.status_code==201,response.text
        original=response.json()
        report=client.get("/api/files/"+original["id"]+"/structure").json()
        state=make_state(original,report)
        response=submit(client,state,image=PNG,title="合成文件核验")
        assert response.status_code==201,response.text
        yield client,original,response.json()


def request_archive(client,view,project=None,ident=None):
    return client.get("/api/view-exports/"+(ident or view["id"])+"/archive",params={"project_id":project or view["project_id"]})


def test_bundle_is_deterministic_complete_and_limited_to_original_three_artifacts(model):
    client, original, view=model
    store=client.app.state.store
    with store.connect() as db:
        before=tuple(db.iterdump())
    first=request_archive(client,view)
    assert first.status_code==200,first.text
    second=request_archive(client,view)
    assert first.content==second.content
    assert first.headers["content-type"]=="application/zip"
    assert first.headers["x-content-sha256"]==sha256(first.content).hexdigest()
    assert first.headers["content-disposition"].startswith('attachment; filename="StructuraLab-view-')
    expected={x["name"]:x for x in view["artifacts"]}
    with ZipFile(BytesIO(first.content)) as z:
        assert z.testzip() is None
        assert z.namelist()==sorted(["manifest.json",*expected])
        catalog=json.loads(z.read("manifest.json"))
        assert catalog["format"]=="structuralab/figure-archive/v1"
        assert catalog["includes_source_coordinates_file"] is False
        assert catalog["artifacts"]==[expected[k] for k in sorted(expected)]
        for name, item in expected.items():
            payload=z.read(name)
            direct=client.get("/api/view-exports/"+view["id"]+"/artifacts/"+name,params={"project_id":view["project_id"]})
            assert direct.status_code==200
            assert payload==direct.content and sha256(payload).hexdigest()==item["sha256"]
            assert PDB not in payload
        assert json.loads(z.read("view-state.json"))==view["state"]
    with store.connect() as db:
        assert tuple(db.iterdump())==before
    assert client.get(f"/api/files/{original['id']}/download").content==PDB


@pytest.mark.parametrize("damage",["missing-image","bad-state","missing-provenance","bad-source","missing-row"])
def test_failed_integrity_never_returns_partial_zip(model,damage):
    client,original,view=model
    store=client.app.state.store
    with store.connect() as db:
        ids={r["name"]:r["id"] for r in db.execute("SELECT id,name FROM view_export_artifacts WHERE view_export_id=?",(view["id"],))}
        if damage=="missing-row":
            db.execute("DELETE FROM view_export_artifacts WHERE id=?",(ids["view.png"],))
    if damage=="bad-source":
        store.path(original["id"]).write_bytes(b"X"+PDB[1:])
    elif damage=="bad-state":
        file=store.view_artifact_path(ids["view-state.json"])
        content=file.read_bytes()
        file.write_bytes(b"X"+content[1:])
    elif damage in {"missing-image","missing-provenance"}:
        name="view.png" if damage=="missing-image" else "provenance.json"
        old=store.view_artifact_path(ids[name])
        old.rename(old.with_suffix(".synthetic-missing"))
    result=request_archive(client,view)
    assert result.status_code==409,result.text
    assert "content-disposition" not in result.headers and result.headers["content-type"]=="application/json"
    assert not result.content.startswith(b"PK")


def test_archive_requires_the_correct_project_and_view(model):
    client,_,view=model
    second=client.post("/api/projects",json={"name":"其他测试项目"}).json()["id"]
    assert request_archive(client,view,project=second).status_code==404
    assert request_archive(client,view,ident="unknown").status_code==404
    assert client.get("/api/view-exports/"+view["id"]+"/archive").status_code==422


def test_concurrent_archives_bounded_without_poisoning_subsequent_downloads(model,monkeypatch):
    client,_,view=model
    entered=0
    lock=Lock()
    both=Event()
    release=Event()
    original=view_api.verified_view_bytes

    def slow(store,item):
        nonlocal entered
        if item["name"]=="provenance.json":
            with lock:
                entered+=1
                if entered==2:both.set()
            assert release.wait(6)
        return original(store,item)

    monkeypatch.setattr(view_api,"verified_view_bytes",slow)
    with ThreadPoolExecutor(2) as pool:
        one=pool.submit(request_archive,client,view)
        two=pool.submit(request_archive,client,view)
        try:
            assert both.wait(5)
            assert request_archive(client,view).status_code==503
            assert client.get("/api/health").status_code==200
        finally:
            release.set()
        assert one.result().content==two.result().content
    assert request_archive(client,view).status_code==200

