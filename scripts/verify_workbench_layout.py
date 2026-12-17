"""Measure UI layout in a fresh offline ZIP extraction, baseline or workbench build."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import socket
import subprocess
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.check_release import verify


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip",required=True,type=Path)
    parser.add_argument("--output",required=True,type=Path)
    parser.add_argument("--baseline",action="store_true")
    args=parser.parse_args()
    if sys.platform!="win32" or sys.version_info[:2]!=(3,12) or not __debug__:
        raise SystemExit("Use Windows x64 CPython 3.12")
    raw=args.zip.resolve(strict=True)
    out=args.output.resolve()
    digest=sha256(raw.read_bytes()).hexdigest()
    assert f"{digest}  {raw.name}" in (raw.parent/"SHA256SUMS.txt").read_text("utf-8-sig").splitlines()
    assert not out.exists() and not out.is_relative_to(ROOT)
    out.mkdir(parents=True)
    app=out/"独立 Workbench"
    evidence=out/"evidence"
    app.mkdir()
    evidence.mkdir()
    with zipfile.ZipFile(raw) as z:
        manifest=json.loads(z.read("RELEASE.json"))
        expected={file["path"] for file in manifest["files"]}|{"RELEASE.json"}
        assert set(z.namelist())==expected and len(expected)==len(z.namelist())
        for name in expected:
            p=PurePosixPath(name)
            assert p.as_posix()==name and not p.is_absolute() and ".." not in p.parts
            assert not any(x in p.parts for x in (".env",".venv","data",".runtime")) and "\\" not in name and ":" not in name
        assert any(name.startswith("wheelhouse/") for name in expected)
        z.extractall(app)
    assert verify(app)==(manifest["build_id"],len(manifest["files"]))
    if args.baseline:
        assert manifest["build_id"]=="1.0.0"
    else:
        assert manifest["build_id"].startswith("1.1.0-dev.")
    assert not any((app/x).exists() for x in (".env",".venv","data",".runtime"))
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        port=s.getsockname()[1]
    clean={k:v for k,v in os.environ.items() if not k.upper().startswith("STRUCTURALAB_")}
    system=Path(os.environ["SystemRoot"])/"System32"
    env={k:v for k,v in clean.items() if k.upper() not in {"PATH","VIRTUAL_ENV","PYTHONPATH","PYTHONHOME"}}
    env.update(STRUCTURALAB_PORT=str(port),STRUCTURALAB_PYTHON=sys.executable,PYTHONUTF8="1",
               PATH=os.pathsep.join(map(str,(system,system.parent,system/"WindowsPowerShell/v1.0"))))
    node=shutil.which("node")
    if not node:
        raise SystemExit("Run in the developer environment with Node and Playwright")
    def run(name,command,*,cwd=app,process_env=env,timeout=180):
        log=evidence/(name+".log")
        with log.open("xb") as f:
            p=subprocess.run(command,cwd=cwd,env=process_env,stdin=subprocess.DEVNULL,stdout=f,
                             stderr=subprocess.STDOUT,timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW)
        result=log.read_text("utf-8",errors="replace")
        if p.returncode:
            raise SystemExit(f"{name} failed: {result[-1800:]}")
        print(name,flush=True)
        return result
    def cmd(action):
        return run(action,[str(system/"cmd.exe"),"/d","/c",action+"-StructuraLab.cmd","--batch"])
    assert "Offline wheelhouse detected" in cmd("Setup")
    cmd("Verify")
    assert not (app/"data").exists()
    try:
        cmd("Start")
        run("Edge",[node,str(ROOT/"apps/web/scripts/verify-layout.cjs"),f"http://127.0.0.1:{port}",str(evidence),
                    "baseline" if args.baseline else "candidate"],cwd=ROOT/"apps/web",process_env=clean,timeout=200)
    finally:
        cmd("Stop")
        with socket.socket() as s:
            s.settimeout(.4)
            assert s.connect_ex(("127.0.0.1",port))!=0
    (evidence/"artifact.json").write_text(json.dumps({"build":manifest["build_id"],"sha256":digest,"members":len(expected)},indent=2),encoding="utf8")


if __name__=="__main__":
    main()

