"""Synthetic local release regression tests. No network, external tools or user data."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import sqlite3
from threading import Event
import zipfile

import pytest
from fastapi.testclient import TestClient

from apps.api import local_health
from apps.api.inventory import Artifact
from apps.api.main import create_app
from apps.api.release_info import BUILD, DEFAULT_PORT, desktop_port
from apps.api.workspace_lock import workspace_lock
from scripts import workspace_backup as backup


DATA = b">synthetic software test only\nABCDXYZ\n"


def upload(c, p, n="case.fa"):
    res = c.post("/api/files", data={"project_id":p}, files={"file":(n,DATA)})
    assert res.status_code==201, res.text
    return res.json()


@pytest.fixture
def workspace(tmp_path):
    root=tmp_path/"space"
    with TestClient(create_app(root,start_worker=False,build_id=BUILD)) as c:
        pid=c.get("/api/projects").json()[0]["id"]
        item=upload(c,pid)
    return root,pid,item


def test_two_projects_duplicate_names_versions_and_private_diagnostics(workspace):
    root, pid, item = workspace
    with TestClient(create_app(root,start_worker=False,build_id=BUILD)) as c:
        other=c.post("/api/projects",json={"name":"private project name"}).json()["id"]
        assert upload(c,pid)["version"]==2
        unrelated=upload(c,other,"private-other.fa")
        (root/"originals"/unrelated["id"]).write_bytes(b"other")
        report=c.post(f"/api/projects/{pid}/integrity").json()
        assert (report["checked"],report["matched"],report["failed"])==(2,2,0)
        assert report["groups"]["originals"]["bytes_verified"]==2*len(DATA)
        assert report["issues"]==[] and report["algorithm"]=="sha256"
        assert c.post(f"/api/projects/{other}/integrity").json()["failed"]==1
        assert c.post("/api/projects/unknown/integrity").status_code==404
        status=c.get("/api/local/status").json()
        assert status["build"]==BUILD and status["data_schema"]==6
        assert set(status)=={"schema","python","worker","sqlite","build","checked_at","optional_tools","data_schema"}
        assert all(type(v) is bool for v in status["optional_tools"].values())
        for sensitive in (pid,other,item["name"],str(root),item["sha256"],"private project name"):
            assert sensitive not in json.dumps(status)


@pytest.mark.parametrize("damage",["missing","size","sha256"])
def test_audit_catches_damage_without_repair_or_partial_backup(workspace,damage):
    root,pid,item=workspace
    case=root/"originals"/item["id"]
    if damage=="missing":
        case.rename(root/"synthetic-relocated")
    elif damage=="size":
        case.write_bytes(DATA+b"?")
    else:
        case.write_bytes(DATA[:-1]+b"?")
    with TestClient(create_app(root,start_worker=False)) as c:
        report=c.post(f"/api/projects/{pid}/integrity").json()
        assert report["checked"]==report["failed"]==1 and report["matched"]==0
        assert report["issues"]==[{"name":"case.fa","version":1,"bucket":"originals","reason":damage}]
    target=root.parent/"failed.slab.zip"
    with pytest.raises((ValueError,OSError)):
        backup.create(root,target)
    assert not target.exists()
    assert not case.exists() or case.read_bytes()!=DATA


def test_issue_list_bounded_and_counts_exact(workspace):
    root,pid,_=workspace
    with TestClient(create_app(root,start_worker=False)) as c:
        for i in range(11):
            record=upload(c,pid,f"toy{i}.fa")
            (root/"originals"/record["id"]).write_bytes(b"")
        report=c.post(f"/api/projects/{pid}/integrity").json()
    assert report["checked"]==12 and report["failed"]==11 and report["matched"]==1
    assert len(report["issues"])==10 and report["truncated"]


def test_only_one_scan_active_and_status_remains_responsive(workspace,monkeypatch):
    root,pid,_=workspace
    entered,release=Event(),Event()
    original=local_health.project_audit
    def held(*args):
        entered.set()
        assert release.wait(5)
        return original(*args)
    monkeypatch.setattr(local_health,"project_audit",held)
    with TestClient(create_app(root,start_worker=False)) as c, ThreadPoolExecutor(1) as pool:
        url=f"/api/projects/{pid}/integrity"
        first=pool.submit(c.post,url)
        try:
            assert entered.wait(4)
            assert c.post(url).status_code==409
            assert c.get("/api/health").status_code==200
        finally:
            release.set()
        assert first.result().status_code==200
        assert c.post(url).status_code==200


def test_workspace_lock_excludes_backup_and_second_writer_then_releases(workspace):
    root,_,_=workspace
    archive=root.parent/"lock.slab.zip"
    with workspace_lock(root):
        with pytest.raises(RuntimeError,match="in use"):
            with workspace_lock(root):
                pytest.fail("second writer entered")
        with pytest.raises(RuntimeError,match="in use"):
            backup.create(root,archive)
        assert not archive.exists()
    assert backup.create(root,archive)["artifacts"]==1


def test_roundtrip_excludes_scratch_existing_destinations_and_preserves_originals(workspace):
    root,pid,record=workspace
    (root/"scratch"/"ignored.tmp").write_text("scratch")
    (root/"private-notes.txt").write_text("not a tracked artifact")
    archive=root.parent/"workspace.slab.zip"
    stats=backup.create(root,archive)
    assert stats["artifacts"]==1
    with zipfile.ZipFile(archive) as z:
        assert set(z.namelist())=={backup.DB, backup.META, "originals/"+record["id"]}
    old_sha=sha256(archive.read_bytes()).digest()
    for bad in (root,root/"scratch",root/"originals"):
        with pytest.raises(ValueError,match="NEW"):
            backup.restore(archive,bad)
    for bad in (archive,root/"bad.slab.zip"):
        with pytest.raises(ValueError):
            backup.create(root,bad)
    assert sha256(archive.read_bytes()).digest()==old_sha
    new=root.parent/"副本 copy"
    assert backup.restore(archive,new)==stats
    with TestClient(create_app(new,start_worker=False)) as c:
        assert c.get(f"/api/files/{record['id']}/download").content==DATA
        assert c.post(f"/api/projects/{pid}/integrity").json()["matched"]==1
    assert (root/"originals"/record["id"]).read_bytes()==DATA


@pytest.mark.parametrize("corruption", ["bad-db","bad-artifact","extra","missing","bad-version"])
def test_backup_inconsistency_never_creates_destination(workspace,corruption):
    root,_,_=workspace
    archive=root.parent/"one.slab.zip"
    backup.create(root,archive)
    with zipfile.ZipFile(archive) as z:
        items={k:z.read(k) for k in z.namelist()}
    item=next(k for k in items if k.startswith("originals/"))
    if corruption=="bad-db":
        items[backup.DB]=bytes(len(items[backup.DB]))
    elif corruption=="bad-artifact":
        items[item]=bytes(len(items[item]))
    elif corruption=="missing":
        items.pop(item)
    elif corruption=="bad-version":
        items[backup.META]=b'{"format":"unknown"}'
    else:
        items["other.txt"]=b"not registered"
    damaged=root.parent/"damaged.slab.zip"
    with zipfile.ZipFile(damaged,"x") as z:
        for name,content in items.items():
            z.writestr(name,content)
    target=root.parent/"no-restore"
    with pytest.raises(ValueError):
        backup.restore(damaged,target)
    assert not target.exists()


def test_interrupted_queue_or_unknown_schema_never_backed_up(workspace):
    root,_,item=workspace
    target=root.parent/"pending.slab.zip"
    with TestClient(create_app(root,start_worker=False)) as c:
        res=c.post("/api/tasks",json={"tool_id":"sequence_summary","file_id":item["id"]})
        assert res.status_code==202,res.text
    with pytest.raises(ValueError,match="Unfinished"):
        backup.create(root,target)
    with sqlite3.connect(root/backup.DB) as db:
        db.execute("PRAGMA user_version=999")
    db.close()
    with pytest.raises(ValueError,match="Unsupported"):
        backup.create(root,target)
    assert not target.exists()


def test_artifacts_only_use_canonical_opaque_ids():
    for key in ("", "example.fa", "0"*36, "INVALID", "12345678-1234-1234-1234-1234567890AB"):
        with pytest.raises(ValueError):
            Artifact("originals",key,0,"a"*64,"sample",1).validate()


@pytest.mark.parametrize("bad",["0","1","1023","65536","8.5","abc"," 6060","+8080","９０００"])
def test_desktop_port_defaults_validates_user_local_option(bad):
    assert desktop_port({})==DEFAULT_PORT
    assert desktop_port({"STRUCTURALAB_PORT":"18003"})==18003
    with pytest.raises(ValueError):
        desktop_port({"STRUCTURALAB_PORT":bad})
