"""Cold copy contract with generated text/metadata only; no user data."""
from hashlib import sha256
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
import pytest

from apps.api.main import create_app
from scripts.workspace_backup import DB
from scripts.workspace_migrate import copy_workspace, SIDECARS

pytestmark = pytest.mark.skipif(__import__("os").name != "nt", reason="Windows local-volume contract")


def hashes(root):
    return {x.relative_to(root).as_posix():sha256(x.read_bytes()).hexdigest()
            for x in root.rglob("*") if x.is_file()}


@pytest.fixture()
def synthetic(tmp_path):
    source = tmp_path / "旧版 source"
    with TestClient(create_app(source, start_worker=False)) as c:
        pid=c.get("/api/projects").json()[0]["id"]
        f=c.post("/api/files",data={"project_id":pid},files={"file":("toy.fasta",b">software-only\nABCDXYZ\n")})
        assert f.status_code==201
        file=f.json()
    (source/"scratch"/"ignored.tmp").write_text("synthetic scratch")
    (source/"ignored.txt").write_text("not indexed")
    return source,pid,file


def test_cold_copy_preserves_bytes_and_records_excludes_scratch(synthetic,tmp_path):
    source,pid,file=synthetic
    before=hashes(source)
    target=tmp_path/"新副本"
    receipt=copy_workspace(source,target)
    assert receipt["artifacts"]==1 and receipt["projects"]==1
    assert before==hashes(source)
    assert hashes(target)=={DB:before[DB],"originals/"+file["id"]:file["sha256"]}
    with TestClient(create_app(target,start_worker=False)) as c:
        assert c.post(f"/api/projects/{pid}/integrity").json()["matched"]==1
        assert c.patch(f"/api/projects/{pid}",json={"name":"only new copy"}).status_code==200
    assert before==hashes(source)


@pytest.mark.parametrize("damage",["wal","shm","journal","wrong-size","same-size","missing","schema","active"])
def test_failures_never_publish_target_or_modify_source(synthetic,tmp_path,damage):
    src,pid,file=synthetic
    f=src/"originals"/file["id"]
    if damage in {"wal","shm","journal"}:
        (src/next(n for n in SIDECARS if n.endswith("-"+damage))).write_bytes(b"dummy marker")
    elif damage=="wrong-size":
        f.write_bytes(b"changed length")
    elif damage=="same-size":
        f.write_bytes(bytes(len(f.read_bytes())))
    elif damage=="missing":
        f.rename(src/"removed-from-inventory-fixture")
    elif damage=="schema":
        with sqlite3.connect(src/DB) as db:
            db.execute("PRAGMA user_version=99")
        db.close()
    else:
        with TestClient(create_app(src,start_worker=False)) as c:
            assert c.post("/api/tasks",json={"tool_id":"sequence_summary","file_id":file["id"]}).status_code==202
    before=hashes(src)
    target=tmp_path/"not created"
    with pytest.raises((OSError,ValueError,sqlite3.Error)):
        copy_workspace(src,target)
    assert not target.exists()
    assert hashes(src)==before


def test_nesting_and_existing_destinations_refused(synthetic,tmp_path):
    src,_,_=synthetic
    target=tmp_path/"existing"
    target.mkdir()
    (target/"sentinel").write_text("keep")
    before=hashes(src)
    for invalid in (target,src,src/"nested"):
        with pytest.raises(ValueError):
            copy_workspace(src,invalid)
    assert list(target.iterdir())==[target/"sentinel"]
    assert (target/"sentinel").read_text()=="keep"
    assert before==hashes(src)

