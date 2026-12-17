"""Prevent accidentally dropping whole-file integrity checks or cover provenance."""
from pathlib import Path
import json
import pytest
from fastapi.testclient import TestClient
from apps.api.main import create_app

@pytest.mark.parametrize("damage", ["truncate", "extra", "replace"])
def test_preview_verifies_even_invisible_tail(tmp_path, damage):
    app = create_app(tmp_path, start_worker=False)
    with TestClient(app) as client:
        pid = client.get("/api/projects").json()[0]["id"]
        original = b">SYNTHETIC\n" + b"ABCDEF\n" * 33000
        res = client.post("/api/files", data={"project_id":pid}, files={"file": ("sample.fa", original)})
        assert res.status_code == 201
        fid = res.json()["id"]
        url = f"/api/files/{fid}/preview"
        assert client.get(url).json() == {"text": original[:16384].decode(), "truncated": True, "encoding": "utf-8"}
        assert client.get(url).headers["cache-control"] == "no-store"
        app.state.store.path(fid).write_bytes({"truncate": original[:-1], "extra":original+b"x", "replace":original[:-1]+b"x"}[damage])
        assert client.get(url).status_code == 409

def test_patch_preserves_unspecified_fields(tmp_path):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        pid=client.get("/api/projects").json()[0]["id"]
        url=f"/api/projects/{pid}"
        assert client.patch(url,json={"description":"save this"}).status_code == 200
        saved=client.patch(url,json={"name":"new"}).json()
        assert (saved["name"],saved["description"]) == ("new","save this")
        assert client.patch(url,json={"description":""}).json()["description"] == ""
        assert client.patch("/api/projects/unknown",json={"name":"X"}).status_code == 404

def test_cover_is_derived_from_packaged_coordinates():
    root=Path(__file__).parents[1]/"apps"
    doc=json.loads((root/"web/app/crambin.json").read_text())
    lines=(root/"api/samples/1CRN.cif").read_text().splitlines()
    rows=[line.split() for line in lines if line.startswith("ATOM ")]
    assert len(rows)==doc["atomCount"]==327
    assert float(next(line.split()[1] for line in lines if line.startswith("_refine.ls_d_res_high ")))==doc["resolution"]==1.5
    coords=[[float(i) for i in r[10:13]] for r in rows if r[3]=="CA" and r[6]=="A"]
    assert len(coords) == len(doc["trace"]) == 46
    for a,b in zip(coords,doc["trace"]):
        assert [p-q for p,q in zip(a,b)]==pytest.approx([p-q for p,q in zip(coords[0],doc["trace"][0])], abs=1e-5)
