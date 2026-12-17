"""Windows release test using real .cmd launchers and two pristine package copies.

Use this developer-side script, not an existing installation. No existing data,
network configuration, browser profiles or system packages are needed or modified.
The QA output directory must not exist. Keep the output outside the checkout.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import socket
import subprocess
import sys
import time
from urllib.request import build_opener, ProxyHandler, Request
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from apps.api.release_info import BUILD
from scripts.check_release import verify


def sha(path):
    with path.open("rb") as inp:
        return hashlib.file_digest(inp, "sha256").hexdigest()


def inspect(archive):
    expected = archive.parent / "SHA256SUMS.txt"
    if not expected.is_file() or f"{sha(archive)}  {archive.name}" not in expected.read_text("utf-8-sig").splitlines():
        raise ValueError("Supply the original local offline release with its companion SHA256SUMS.txt")
    with ZipFile(archive) as package:
        manifest = json.loads(package.read("RELEASE.json"))
        allowed = {x["path"] for x in manifest["files"]} | {"RELEASE.json"}
        if (manifest["build_id"] != BUILD or allowed != set(package.namelist())
                or len(allowed) != len(package.namelist())
                or not any(x.startswith("wheelhouse/") for x in allowed)):
            raise ValueError("Expected a complete offline release")
        for name in allowed:
            path = PurePosixPath(name)
            if (path.is_absolute() or ".." in path.parts or path.as_posix()!=name
                    or ":" in name or "\\" in name or path.parts[0].casefold() in {"data",".env",".runtime",".venv"}):
                raise ValueError("Invalid release path")
    return manifest


def choose_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        return sock.getsockname()[1]


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--zip", type=Path, required=True)
    args.add_argument("--output", type=Path, required=True)
    args.add_argument("--setup-only", action="store_true", help="Install and verify a single pristine profile")
    args.add_argument("--api-only", action="store_true", help="Basic launch/backup/restore checks only, no browser")
    opts=args.parse_args()
    if sys.platform!="win32" or sys.version_info[:2]!=(3,12) or not __debug__:
        raise SystemExit("Use unoptimized Windows x64 CPython 3.12")
    archive=opts.zip.resolve(strict=True)
    output=opts.output.resolve()
    if output.is_relative_to(ROOT) or output.exists():
        raise SystemExit("Use a fresh, nonexistent evidence folder outside the checkout")
    manifest=inspect(archive)
    output.mkdir(parents=True)
    node=shutil.which("node")
    if not opts.api_only and not opts.setup_only and not node:
        raise SystemExit("Use the developer environment with Node and Playwright installed")
    driver=ROOT/"apps/web/scripts/verify-desktop.cjs"
    report={"build":BUILD,"archive_bytes":archive.stat().st_size,"sha256":sha(archive),
            "manifest_entries":len(manifest["files"]),"started_utc":datetime.now(timezone.utc).isoformat(),
            "checks":[],"browser":not (opts.api_only or opts.setup_only),"status":"failed"}
    browser_env={k:v for k,v in os.environ.items() if not k.upper().startswith("STRUCTURALAB_")}
    env=browser_env.copy()
    # Child processes only. Do not rely on developer tools, globally installed
    # aligners or virtual environments. No OS-level or network setting changes.
    system=Path(os.environ['SystemRoot'])/"System32"
    env.update(PATH=os.pathsep.join(map(str,(system,system.parent,system/"WindowsPowerShell/v1.0"))),
               STRUCTURALAB_PYTHON=sys.executable, PYTHONUTF8="1",PYTHONDONTWRITEBYTECODE="1")
    for key in ("VIRTUAL_ENV","PYTHONPATH","PYTHONHOME"):
        env.pop(key,None)
    env.pop("Path",None)
    web=build_opener(ProxyHandler({}))
    records=output/"evidence"
    records.mkdir()

    def note(label):
        report["checks"].append(label)
        print(label,flush=True)

    def run(label,command,*,expected=0,browser=False,timeout=170):
        log=records/(label+".log")
        with log.open("xb") as out:
            proc=subprocess.run(command,cwd=ROOT/"apps/web" if browser else app,
                                env=browser_env if browser else env,stdin=subprocess.DEVNULL,
                                stdout=out,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW,
                                timeout=timeout)
        if proc.returncode!=expected:
            raise AssertionError(f"{label} exit={proc.returncode}, expected={expected}\n"+log.read_text("utf-8",errors="replace")[-1400:])
        note(label)
        return log.read_text("utf-8",errors="replace")

    def cmd(action,*args,expected=0,tag=""):
        return run(f"{stage}-{action}{tag}",[str(system/"cmd.exe"),"/d","/c",action+"-StructuraLab.cmd",*args,"--batch"],expected=expected)

    def api(route,method="GET"):
        with web.open(Request(base+route,method=method),timeout=12) as resp:
            return json.load(resp)

    def gui(phase):
        run(phase,[node,str(driver),base,str(records),phase,BUILD],browser=True,timeout=210)

    def check_initial_health():
        health=api("/api/health")
        tools=api("/api/local/status")
        assert health["build_id"]==BUILD and health["worker"]=="running"
        assert set(tools["optional_tools"].values())=={False} and tools["data_schema"]==6
        note(stage+"-ready-no-optional-tools")

    def archive_receipt(stage):
        file=records/(stage+"-figure.zip")
        state=json.loads((records/"fixture.json").read_text("utf-8"))
        expected={item["name"]:item for item in state["view"]["artifacts"]}
        with ZipFile(file) as zipout:
            assert zipout.testzip() is None
            assert zipout.namelist()==sorted(["manifest.json",*expected])
            catalog=json.loads(zipout.read("manifest.json"))
            assert catalog["format"]=="structuralab/figure-archive/v1" and catalog["includes_source_coordinates_file"] is False
            assert catalog["artifacts"]==[expected[key] for key in sorted(expected)]
            for name,item in expected.items():
                data=zipout.read(name)
                assert len(data)==item["size"] and hashlib.sha256(data).hexdigest()==item["sha256"]
        digest=sha(file)
        if stage=="fresh":
            report["figure_zip_sha256"]=digest
        else:
            assert report["figure_zip_sha256"]==digest
        note(stage+"-one-action-figure-bundle-with-verified-members")
 
    archive_copy=None
    try:
        for stage in ("fresh","restored"):
            app=output/(stage+" 测试")
            app.mkdir()
            with ZipFile(archive) as z:
                z.extractall(app)
            assert verify(app)==(BUILD,len(manifest["files"]))
            assert not any((app/x).exists() for x in ("data",".env",".venv",".runtime"))
            note(stage+"-clean-extract")
            port=choose_port()
            env["STRUCTURALAB_PORT"]=str(port)
            base=f"http://127.0.0.1:{port}"
            install=cmd("Setup")
            assert "Offline wheelhouse detected" in install and "No broken requirements found" in install
            cmd("Verify")
            assert not (app/"data").exists()
            note(stage+"-no-index-install-no-project-writes")
            if opts.setup_only:
                break
            if stage=="restored":
                restored=app/"Round trip.slab.zip"
                shutil.copyfile(archive_copy,restored)
                assert sha(restored)==report["backup_sha256"]
                cmd("Restore",restored.name)
                existing=sha(app/"data/structuralab.sqlite3")
                assert "new" in cmd("Restore",restored.name,expected=1,tag="-refuse-existing").lower()
                assert sha(app/"data/structuralab.sqlite3")==existing
                note("existing-workspace-unchanged")
            started=False
            try:
                started=True
                cmd("Start")
                check_initial_health()
                assert "in use" in cmd("Backup",expected=1,tag="-refuse-running").lower()
                if stage=="fresh":
                    cmd("Start",tag="-idempotent")
                if not opts.api_only:
                    gui(stage)
                    archive_receipt(stage)
                    if stage=="restored":
                        gui("no-webgl")
                if stage=="restored" and not opts.api_only:
                    state=json.loads((records/"fixture.json").read_text("utf-8"))
                    f=state["files"][0]
                    original=app/"data/originals"/f["id"]
                    assert len(f["id"])==36 and original.resolve().parent==app.resolve()/"data/originals"
                    assert sha(original)==f["sha256"]
                    before=original.read_bytes()
                    try:
                        original.write_bytes(bytes([before[0]^1])+before[1:])
                        failed=api("/api/projects/"+state["project_id"]+"/integrity","POST")
                        assert failed["failed"]==1 and failed["issues"][0]["reason"]=="sha256"
                        gui("damaged")
                    finally:
                        original.write_bytes(before)
                    assert api("/api/projects/"+state["project_id"]+"/integrity","POST")["failed"]==0
                    note("isolated-same-size-corruption-detected-and-reverted")
                    gui("pagination")
            finally:
                if started:
                    cmd("Stop")
                    with socket.socket() as sock:
                        sock.settimeout(0.6)
                        assert sock.connect_ex(("127.0.0.1",port))!=0
                    note(stage+"-stopped")
            if stage=="fresh":
                cmd("Backup")
                [archive_copy]=(app/"backups").glob("*.slab.zip")
                report["backup_sha256"]=sha(archive_copy)
                verify_text=run("backup-verify",[str(app/".venv/Scripts/python.exe"),"-I","-B","-X","utf8",
                            "scripts/workspace_backup.py","verify",str(archive_copy)])
                report["backup"]=json.loads(verify_text.strip().splitlines()[-1])
        report["status"]="passed"
    finally:
        report["finished_utc"]=datetime.now(timezone.utc).isoformat()
        (records/"acceptance.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
        print(json.dumps(report,ensure_ascii=True),flush=True)


if __name__=="__main__":
    main()
