"""Rehearse the authentic r6/r7 program → 1.0 cold-copy → rollback with synthetic files.

Copies only hash-verified executable/source/assets into a NEW QA directory. Never
reads legacy project databases or .env. Starts/stops only the resulting copies.
Both use the original fixed loopback port; the test refuses an occupied port.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import socket
import subprocess
import sys
from urllib.request import build_opener, ProxyHandler
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.verify_desktop import inspect, sha, choose_port
from scripts.check_release import verify
from apps.api.release_info import BUILD, DEFAULT_PORT

LEGACY_PORT=8766
MANIFEST_R6="60e8ca189c01a7b833aa1fbb5a46e20316a62c38358c347edf871c2724ee4042"
STORE_SHA={"0.7.0-r6":"d9fb543cb40403867e32d59786be3f6cdb2e560e9325d16cd94867a3e61c0552",
           "0.7.0-r7":"bbc66803bc0eb922cdd67435229062d0465d11ebad58f5c176a8fb1bb9594a91"}
REQUIREMENTS_SHA="1983bc0ba76a01378faed6396a140d06631fe6baFA31ea3a2eb027DAF6387f71".lower()


def stage_legacy(source, target, expected):
    if source.resolve()==target.resolve() or target.exists():
        raise ValueError("Choose new isolated legacy QA folder")
    raw=source / "RELEASE.json"
    info=json.loads(raw.read_text("utf-8-sig"))
    if info["build_id"]!=expected or (expected=="0.7.0-r6" and sha(raw)!=MANIFEST_R6):
        raise ValueError("Unexpected legacy build")
    target.mkdir()
    allow={"apps","engines","scripts","notices","release-web"}
    material=[]
    roots={"Setup-StructuraLab.cmd","Start-StructuraLab.cmd","Stop-StructuraLab.cmd",
           "Verify-StructuraLab.cmd","requirements.txt","README.md"}
    for row in info["files"]:
        name=row["path"]
        relative=PurePosixPath(name)
        if (not relative.parts or relative.is_absolute() or ":" in name or "\\" in name
                or relative.as_posix()!=name or ".." in relative.parts):
            raise ValueError("Invalid legacy package path")
        if ("__pycache__" in relative.parts or not (name in roots or relative.parts[0] in allow)):
            continue
        original=source / relative
        # The checked source stays untouched. A redirected member is not eligible.
        if original.resolve(strict=True)!=source.resolve(strict=True)/relative:
            raise ValueError("Linked legacy input")
        if original.stat().st_size!=row["bytes"] or sha(original)!=row["sha256"]:
            raise ValueError("Legacy member differs from its original manifest: "+name)
        out=target / relative
        out.parent.mkdir(parents=True,exist_ok=True)
        if out.exists(): raise ValueError("Duplicate legacy member")
        shutil.copyfile(original,out)
        material.append(row)
    if (sha(target/"apps/api/store.py")!=STORE_SHA[expected] or
            sha(target/"requirements.txt")!=REQUIREMENTS_SHA):
        raise ValueError("Legacy storage and dependency fingerprint disagree")
    # Preserve metadata, but the ephemeral installation must not list data or settings
    # from the old machine. Legacy entrypoint and product assets are byte-identical.
    (target/"RELEASE.json").write_text(json.dumps({**info,"files":material},indent=2),encoding="utf-8")
    return {"legacy_build":expected,"verified_app_members":len(material),"original_manifest_sha256":sha(raw),
            "store_sha256":sha(target/"apps/api/store.py"),"omitted_paths_count":len(info["files"])-len(material)}


def occupied(port):
    with socket.socket() as probe:
        probe.settimeout(.5)
        return probe.connect_ex(("127.0.0.1",port))==0


def data_hashes(path):
    return {p.relative_to(path).as_posix():sha(p) for p in path.rglob("*") if p.is_file()}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--zip",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--r6",type=Path,required=True)
    p.add_argument("--r7",type=Path,required=True)
    p.add_argument("--legacy-wheels",type=Path,required=True,help="Verified prior lock wheelhouse (all 27)")
    p.add_argument("--versions",choices=["both","r6","r7"],default="both")
    args=p.parse_args()
    if (sys.platform!="win32" or sys.version_info[:2]!=(3,12) or not __debug__):
        raise SystemExit("Use unoptimized Windows x64 CPython 3.12")
    stage=args.output.resolve()
    if stage.exists() or stage.is_relative_to(ROOT) or occupied(LEGACY_PORT):
        raise SystemExit("Need a new isolated QA folder and an unoccupied legacy port. No existing process changed.")
    manifest=inspect(args.zip)
    assert manifest["build_id"]==BUILD
    stage.mkdir(parents=True)
    driver=ROOT/"apps/web/scripts/verify-desktop.cjs"
    node=shutil.which("node")
    if node is None:raise SystemExit("Install Playwright development dependencies first")
    system=Path(os.environ["SystemRoot"])/"System32"
    browser_env={k:v for k,v in os.environ.items() if not k.upper().startswith("STRUCTURALAB_")}
    env={k:v for k,v in browser_env.items() if k.upper() not in {"PATH","PYTHONPATH","VIRTUAL_ENV","PYTHONHOME"} and not k.upper().endswith("_PROXY")}
    env.update(PATH=os.pathsep.join(map(str,[system,system.parent,system/"WindowsPowerShell/v1.0"])),
               STRUCTURALAB_PYTHON=sys.executable,PYTHONDONTWRITEBYTECODE="1",PYTHONUTF8="1")
    web=build_opener(ProxyHandler({}))
    log_dir=stage
    report={"new_build":BUILD,"package_sha256":sha(args.zip),"pass":False,"checks":[],"versions":{}}

    def record(label):
        report["checks"].append(label)
        print(label,flush=True)

    def run(label,cmd,*,cwd=stage,test_env=env,expected=0,timeout=140):
        path=log_dir/(label+".log")
        with path.open("xb") as f:
            proc=subprocess.run(cmd,cwd=cwd,env=test_env,timeout=timeout,stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
        content=path.read_text("utf-8",errors="replace")
        if proc.returncode!=expected:
            raise AssertionError(f"{label} exit {proc.returncode}, expected {expected}: {content[-1400:]}")
        record(label)
        return content

    def cmd(app, action, *args, label="", expected=0):
        return run(action+label,[str(system/"cmd.exe"),"/d","/c",action+"-StructuraLab.cmd",*args,"--batch"],cwd=app,expected=expected)

    def gui(phase,port,build):
        run(phase,[node,str(driver),f"http://127.0.0.1:{port}",str(log_dir),phase,build],
            cwd=ROOT/"apps/web",test_env=browser_env,timeout=200)

    def check_port(port,build):
        with web.open(f"http://127.0.0.1:{port}/api/health",timeout=10) as res:
            obj=json.load(res)
        assert obj["build_id"]==build and obj["worker"]=="running",obj

    @contextmanager
    def legacy(app, label, build):
        if occupied(LEGACY_PORT):
            raise RuntimeError("Legacy port became occupied; no existing process changed.")
        command=[str(old_python),"-B","-X","utf8","scripts/manage.py"]
        try:
            run(label+"-legacy-start",command+["start"],cwd=app)
            check_port(LEGACY_PORT,build)
            yield
        finally:
            run(label+"-legacy-stop",command+["stop"],cwd=app)
            assert not occupied(LEGACY_PORT)

    try:
        runtime=stage/"legacy-python"
        run("legacy-dev-venv",[sys.executable,"-I","-B","-m","venv",str(runtime)])
        old_python=runtime/"Scripts/python.exe"
        command=[str(old_python),"-I","-B","-m","pip","--isolated","install","--disable-pip-version-check",
                 "--no-input","--no-cache-dir","--no-index","--require-hashes","--only-binary=:all:","--find-links",str(args.legacy_wheels.resolve())]
        run("legacy-no-index-deps",command+["-r",str(ROOT/"requirements-win-x64.lock"),"-r",str(ROOT/"requirements-dev-win-x64.lock")])
        for legacy_name,source in (("r6",args.r6),("r7",args.r7)):
            if args.versions not in ("both",legacy_name):continue
            old_build="0.7.0-"+legacy_name
            parent=stage/legacy_name
            parent.mkdir()
            log_dir=parent/"evidence"
            log_dir.mkdir()
            old_app=parent/("旧版 "+legacy_name)
            app=parent/"新版本 1.0"
            data=old_app/"data"
            receipt=stage_legacy(source.resolve(strict=True),old_app,old_build)
            report["versions"][legacy_name]=receipt
            assert not any((old_app/n).exists() for n in (".env","data",".venv",".runtime"))
            with legacy(old_app,"initial",old_build):
                gui("legacy-seed",LEGACY_PORT,old_build)
            initial=data_hashes(data)
            assert "structuralab.sqlite3" in initial and not any(x.startswith("structuralab.sqlite3-") for x in initial)
            app.mkdir()
            with zipfile.ZipFile(args.zip) as z:z.extractall(app)
            assert verify(app)==(BUILD,len(manifest["files"]))
            chosen=DEFAULT_PORT if not occupied(DEFAULT_PORT) else choose_port()
            env["STRUCTURALAB_PORT"]=str(chosen)
            assert "Offline wheelhouse detected" in cmd(app,"Setup")
            cmd(app,"Verify")
            with legacy(old_app,"busy-source",old_build):
                rejected=cmd(app,"Migrate",str(data),expected=1,label="-refuse-live-source")
                assert "source may be in use" in rejected.lower() and not (app/"data").exists()
            # Normal open/close may touch legacy SQLite housekeeping only.
            for name,digest in initial.items():
                if name.startswith(("originals/","results/","view_artifacts/")):
                    assert sha(data/name)==digest
            initial=data_hashes(data)
            log=cmd(app,"Migrate",str(data))
            copy=json.loads(log.strip().splitlines()[-1])
            state=json.loads((log_dir/"fixture.json").read_text("utf-8"))
            assert copy["artifacts"]==len(state["files"])+len(state["task"]["results"])+len(state["view"]["artifacts"])
            assert copy["source_db_sha256"]==initial["structuralab.sqlite3"]
            assert copy["source_db_sha256"]==sha(app/"data/structuralab.sqlite3")
            assert data_hashes(data)==initial
            before=data_hashes(app/"data")
            assert "new" in cmd(app,"Migrate",str(data),label="-refuse-existing",expected=1).lower()
            assert data_hashes(app/"data")==before
            try:
                cmd(app,"Start")
                check_port(chosen,BUILD)
                gui("migrated",chosen,BUILD)
            finally:
                cmd(app,"Stop")
                assert not occupied(chosen)
            assert data_hashes(data)==initial
            resumed=data_hashes(app/"data")
            assert resumed["structuralab.sqlite3"]!=initial["structuralab.sqlite3"]
            with legacy(old_app,"rollback",old_build):
                gui("legacy-rollback",LEGACY_PORT,old_build)
            for name,digest in initial.items():
                if name.startswith(("originals/","results/","view_artifacts/")):
                    assert sha(data/name)==digest
            receipt.update(copied_artifacts=copy["artifacts"],source_data_unchanged_through_migration=True,
                           independent_history_after_new_write=True,rollback_success=True)
        report["pass"]=True
    finally:
        (stage/"migration-report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
        print(json.dumps(report,ensure_ascii=True),flush=True)


if __name__=="__main__":
    main()

