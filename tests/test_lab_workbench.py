"""Four connected lab workbench workflows, using only toy files and fake history."""
from copy import deepcopy
import hashlib
from io import BytesIO
import json
import sqlite3
from uuid import uuid4
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest

from apps.api.main import create_app
from apps.api import file_workbench
from scripts.workspace_backup import create as backup_workspace, restore as restore_workspace
from scripts.workspace_migrate import copy_workspace
from lab_fixture import raw_pdb, seed_pair, upload_bytes, TOY, SHIFT
from test_view_exports_api import make_state, submit, PNG

@pytest.fixture
def demo(tmp_path):
    with TestClient(create_app(tmp_path/"source",start_worker=False)) as client:
        project=client.get("/api/projects").json()[0]["id"]
        pair=seed_pair(client,project)
        path="/api/projects/"+project
        report=client.get(f"/api/files/{pair['mobile']['id']}/structure").json()
        state=make_state(pair["mobile"],report)
        scene={"task_id":pair["task"],"title":"TOY two traces","molstar_version":"5.13.1","camera":state["camera"],"image":state["image"],
               "show_mobile":True,"show_reference":False,"pair_index":1}
        view=submit(client,state,title="TOY first PNG")
        assert view.status_code==201,view.text
        yield client,pair,path,scene,view.json()

def save_scene(client,path,draft,content=PNG):
    return client.post(path+"/lab-comparisons",data={"state":json.dumps(draft)},files={"image":("toy.png",content,"image/png")})

def save_plate(client,path,view,**kwargs):
    draft={"template":"1x2","title":"TOY <&> plate","slots":[{"label":"A & B","view_id":view["id"]},{"label":"B","view_id":view["id"]}],**kwargs}
    return client.post(path+"/lab-plates",json=draft)

def snapshot(store):
    with store.connect() as db:
        names=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        tables={n:[tuple(r) for r in db.execute('SELECT * FROM "'+n+'" ORDER BY rowid')] for n in names}
    files={str(p.relative_to(store.root)):hashlib.sha256(p.read_bytes()).hexdigest() for bucket in (store.originals,store.results,store.view_artifacts) for p in bucket.iterdir() if p.is_file()}
    return tables,files

def test_ledger_exact_version_both_roles_and_read_only(demo):
    client,pair,path,_,view=demo
    before=snapshot(client.app.state.store)
    ledger=lambda file: client.get(path+"/files/"+file["id"]+"/ledger")
    mobile=ledger(pair["mobile"]).json()
    reference=ledger(pair["reference"]).json()
    assert mobile["file"]["sha256"]==pair["mobile"]["sha256"] and mobile["file"]["version"]==1
    assert {x["id"] for x in mobile["entries"]}=={pair["task"],view["id"]}
    assert {x["id"] for x in reference["entries"]}=={pair["task"]}
    assert ledger(pair["newer"]).json()["entries"]==[] and pair["newer"]["version"]==2
    task=next(x for x in mobile["entries"] if x["kind"]=="task")
    assert {(x["role"],x["sha256"]) for x in task["inputs"]}=={("mobile",pair["mobile"]["sha256"]),("reference",pair["reference"]["sha256"])}
    assert task["parameters_complete"] and task["parameters"]["atom_selection"]=="CA"
    assert {x["name"] for x in task["results"]}==set(pair["results"])
    assert not any(token in json.dumps(mobile) for token in ("runtime_path","execution","Cartn_x","GGGGGG",str(client.app.state.store.root)))
    other=client.post("/api/projects",json={"name":"TOY other"}).json()["id"]
    assert client.get("/api/projects/"+other+"/files/"+pair["mobile"]["id"]+"/ledger").status_code==404
    after=snapshot(client.app.state.store)
    assert after[1]==before[1] and {k:v for k,v in after[0].items() if k!="projects"}=={k:v for k,v in before[0].items() if k!="projects"}

def test_batch_qc_nonblocking_isolation_and_rows(demo,monkeypatch):
    client,pair,path,_,_=demo
    project=pair["project"]
    good=pair["mobile"]
    bad=pair["reference"]
    changed=pair["newer"]
    seq=upload_bytes(client,project,"TOY fixture.fa",b">synthetic\nACGT\n")
    new_parser=file_workbench.parse_file
    def parse(store, row):
        if row["id"]==bad["id"]: raise ValueError("SYNTHETIC parser exception must not leak")
        return new_parser(store,row)
    monkeypatch.setattr(file_workbench,"parse_file",parse)
    client.app.state.store.path(changed["id"]).write_bytes(b"altered synthetic bytes")
    before=snapshot(client.app.state.store)
    url=path+"/intake-qc"
    response=client.post(url,json={"file_ids":[x["id"] for x in [bad,good,changed,seq]]})
    assert response.status_code==200,response.text
    rows=response.json()["rows"]
    assert [r["status"] for r in rows]==["parse_error","parsed","integrity_error","unsupported_format"]
    assert "SYNTHETIC parser exception" not in response.text
    assert rows[1]["model_count"]==1 and rows[1]["atom_record_count"]==len(TOY)
    assert rows[1]["chains"][0]["auth_asym_id"]=="A" and "label_asym_ids" in rows[1]["chains"][0]
    assert rows[1]["source_declared_missing_rows"] is None
    assert snapshot(client.app.state.store)==before
    assert client.post(url,json={"file_ids":[good["id"],good["id"]]}).status_code==422
    assert client.post(url,json={"file_ids":[good["id"],str(uuid4())]}).status_code==404
    assert client.post(url,json={"file_ids":[str(uuid4()) for _ in range(13)]}).status_code==422

def test_batch_qc_bounds_and_author_label_do_not_merge(demo,monkeypatch):
    client,pair,path,*_=demo
    original=file_workbench.parse_file
    def synthetic_label(store, row):
        result=original(store,row)
        template={**result["chains"][0],"auth_asym_id":"AUTHOR-B","label_asym_ids":["LABEL-D","LABEL-E"]}
        result["chains"]=[{**template,"key":"chain-"+str(i)} for i in range(204)]
        return result
    monkeypatch.setattr(file_workbench,"parse_file",synthetic_label)
    monkeypatch.setattr(file_workbench,"QC_TOTAL_BYTES",pair["mobile"]["size"])
    rows=client.post(path+"/intake-qc",json={"file_ids":[pair["mobile"]["id"],pair["reference"]["id"]]}).json()["rows"]
    assert rows[0]["chain_records_total"]==204 and len(rows[0]["chains"])==200 and rows[0]["chain_preview_truncated"]
    assert rows[0]["chains"][0]["auth_asym_id"]=="AUTHOR-B" and rows[0]["chains"][0]["label_asym_ids"]==["LABEL-D","LABEL-E"]
    assert rows[1]["status"]=="budget_exceeded"

def test_comparison_state_archive_no_execution_and_tamper(demo):
    client,pair,path,scene,_=demo
    before=snapshot(client.app.state.store)
    saved=save_scene(client,path,scene)
    assert saved.status_code==201,saved.text
    result=saved.json()
    assert result["descriptor"]["capture"]==scene
    binding=result["descriptor"]["binding"]
    assert binding["sources"]["mobile"]["sha256"]==pair["mobile"]["sha256"]
    assert binding["sources"]["reference"]["sha256"]==pair["reference"]["sha256"]
    assert binding["transform"]["translation"]==SHIFT and binding["atom_scope"]=="derived_ca_trace_only"
    assert binding["selected_pair"]["reference"]["auth_seq_id"]=="2"
    href=path+"/lab-records/"+result["id"]
    assert client.get(href).json()==result
    assert any(x["id"]==result["id"] and x["kind"]=="comparison" for x in client.get(path+"/files/"+pair["reference"]["id"]+"/ledger").json()["entries"])
    assert client.get(href+"/image").content==PNG
    one=client.get(href+"/archive"); two=client.get(href+"/archive")
    assert one.status_code==200 and one.content==two.content
    assert one.headers["x-content-sha256"]==hashlib.sha256(one.content).hexdigest()
    with ZipFile(BytesIO(one.content)) as z:
        assert z.namelist()==["comparison.json","derived-ca-overlay.png"]
        assert json.loads(z.read("comparison.json"))["binding"]==binding
        assert z.read("derived-ca-overlay.png")==PNG
    after=snapshot(client.app.state.store)
    assert before[1]==after[1] and {k:v for k,v in before[0].items() if k!="lab_records"}=={k:v for k,v in after[0].items() if k!="lab_records"}
    assert client.get(path+"/lab-records?kind=comparison").json()["records"][0]["id"]==result["id"]
    assert save_scene(client,path,{**scene,"pair_index":500}).status_code==409
    assert save_scene(client,path,{**scene,"show_mobile":False}).status_code==422
    assert save_scene(client,path,scene,PNG[:-3]).status_code==422
    assert save_scene(client,path,{**scene,"task_id":str(uuid4())}).status_code==404
    store=client.app.state.store
    store.result_path(pair["results"]["transform.json"]).write_bytes(b"synthetic broken result")
    assert client.get(href).status_code==409 and client.get(href+"/archive").status_code==409

def test_plate_editable_svg_fixed_layout_project_binding_and_tamper(demo):
    client,pair,path,_,view=demo
    stage=save_plate(client,path,view)
    assert stage.status_code==201,stage.text
    saved=stage.json(); href=path+"/lab-records/"+saved["id"]
    data=client.get(href+"/svg")
    assert data.status_code==200 and data.headers["content-type"].startswith("image/svg+xml")
    assert data.content==client.get(href+"/svg?download=false").content
    assert data.headers["x-content-sha256"]==hashlib.sha256(data.content).hexdigest()
    root=ET.fromstring(data.content)
    ns={"s":"http://www.w3.org/2000/svg"}
    assert "TOY <&> plate" in [tag.text for tag in root.findall(".//s:title",ns)]
    assert [tag.text for tag in root.findall(".//s:text",ns)][-2:]==["A & B","B"]
    images=root.findall(".//s:image",ns)
    assert len(images)==2 and all(img.attrib["href"].startswith("data:image/png;base64,") and img.attrib["preserveAspectRatio"]=="xMidYMid meet" for img in images)
    assert b"<script" not in data.content and b"file:///" not in data.content and b"atomic coordinates" not in data.content
    assert client.get(href).json()==saved
    entries=client.get(path+"/files/"+pair["mobile"]["id"]+"/ledger").json()["entries"]
    assert any(x["id"]==saved["id"] and x["kind"]=="plate" for x in entries)
    assert client.get(href+"/archive").status_code==404
    assert save_plate(client,path,view,template="1x3").status_code==422
    assert save_plate(client,path,view,slots=[{"label":"Z","view_id":view["id"]}]*2).status_code==422
    other=client.post("/api/projects",json={"name":"TOY other"}).json()["id"]
    assert save_plate(client,"/api/projects/"+other,view).status_code==404
    assert client.get("/api/projects/"+other+"/lab-records/"+saved["id"]).status_code==404
    store=client.app.state.store
    with store.connect() as db:
        image_id=db.execute("SELECT id FROM view_export_artifacts WHERE view_export_id=? AND name=?",(view["id"],"view.png")).fetchone()[0]
    store.view_artifact_path(image_id).write_bytes(b"invalid PNG")
    assert client.get(href+"/svg").status_code==409

def test_composite_records_backup_restore_with_unmodified_source(tmp_path):
    source=tmp_path/"toy-source"; dest=tmp_path/"toy-destination"; archive=tmp_path/"toy-backup.zip"
    with TestClient(create_app(source,start_worker=False)) as client:
        project=client.get("/api/projects").json()[0]["id"]
        path="/api/projects/"+project
        pair=seed_pair(client,project)
        report=client.get(f"/api/files/{pair['mobile']['id']}/structure").json()
        state=make_state(pair["mobile"],report)
        view=submit(client,state,title="TOY png").json()
        scene={"task_id":pair["task"],"title":"TOY compare","molstar_version":"5.13.1","camera":state["camera"],"image":state["image"],
               "show_mobile":True,"show_reference":True,"pair_index":None}
        compare=save_scene(client,path,scene); plate=save_plate(client,path,view)
        assert [compare.status_code,plate.status_code]==[201,201]
        compare_path=path+"/lab-records/"+compare.json()["id"]+"/archive"
        plate_path=path+"/lab-records/"+plate.json()["id"]+"/svg"
        original=[client.get(url).content for url in (compare_path,plate_path)]
    backup_workspace(source,archive)
    restore_workspace(archive,dest)
    with TestClient(create_app(dest,start_worker=False)) as restored:
        for i,url in enumerate((compare_path,plate_path)):
            response=restored.get(url)
            assert response.status_code==200 and response.content==original[i]

def test_schema5_cold_copy_then_schema6_migration(tmp_path):
    previous=tmp_path/"TOY-prev"; successor=tmp_path/"TOY-next"
    with TestClient(create_app(previous,start_worker=False)) as client:
        project=client.get("/api/projects").json()[0]["id"]
        fixture=seed_pair(client,project)
    db_previous=previous/"structuralab.sqlite3"
    with sqlite3.connect(db_previous) as db:
        db.execute("DROP TABLE lab_records")
        db.execute("PRAGMA user_version=5")
    db.close()
    origin=hashlib.sha256(db_previous.read_bytes()).hexdigest()
    copy_workspace(previous,successor)
    with TestClient(create_app(successor,start_worker=False)) as next_client:
        store=next_client.app.state.store
        with store.connect() as db:
            assert db.execute("PRAGMA user_version").fetchone()[0]==6
            assert db.execute("SELECT count(*) FROM lab_records").fetchone()[0]==0
        assert next_client.get("/api/tasks/"+fixture["task"]).json()["status"]=="completed"
    assert hashlib.sha256(db_previous.read_bytes()).hexdigest()==origin

