"""Actual offline package and Edge, synthetic source; never an independent clean OS."""
from __future__ import annotations
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.check_release import verify
from scripts.verify_desktop import inspect, choose_port

def seed(folder, emitted):
    sys.path.insert(0,str(ROOT/"tests"))
    from fastapi.testclient import TestClient
    from apps.api.main import create_app
    from lab_fixture import raw_pdb, seed_pair, upload_bytes, TOY
    assert not folder.exists(), "never seed an existing data directory"
    with TestClient(create_app(folder,start_worker=False)) as client:
        result=client.post("/api/projects",json={"name":"合成四功能验收 · 无真实研究数据"})
        assert result.status_code==201
        project=result.json()["id"]
        state=seed_pair(client,project)
        # Upload's minimal coordinates grammar passes. Full parsing must report
        # the absent atom/residue identities in this toy record, not inferred data.
        state["bad"]=upload_bytes(client,project,"SYNTHETIC missing identities.cif",
                                  b"data_software_test\nloop_\n_atom_site.Cartn_x\n_atom_site.Cartn_y\n_atom_site.Cartn_z\n1 2 3\n")
        state["formula"]=upload_bytes(client,project,"=SYNTHETIC formula text.pdb",raw_pdb(TOY,"SYNTHETIC CSV TEST"))
    emitted.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding="utf8")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--zip",type=Path)
    p.add_argument("--output",type=Path)
    p.add_argument("--qa-python",type=Path,help="Existing project-scoped test Python for synthetic seed only")
    p.add_argument("--seed",type=Path)
    p.add_argument("--receipt",type=Path)
    args=p.parse_args()
    if args.seed:
        assert args.receipt and args.seed.parent.is_dir() and args.seed.name=="data"
        seed(args.seed,args.receipt); return
    if sys.platform!="win32" or sys.version_info[:2]!=(3,12) or not __debug__:
        raise SystemExit("Use Windows x64 CPython 3.12")
    raw=args.zip.resolve(strict=True)
    out=args.output.resolve()
    manifest=inspect(raw)
    digest=sha256(raw.read_bytes()).hexdigest()
    assert not out.exists() and not out.is_relative_to(ROOT)
    out.mkdir(parents=True)
    evidence=out/"evidence"; evidence.mkdir()
    program=evidence/"synthetic-seed.json"
    system=Path(os.environ["SystemRoot"])/"System32"
    clean={k:v for k,v in os.environ.items() if not k.upper().startswith("STRUCTURALAB_")}
    env={k:v for k,v in clean.items() if k.upper() not in {"PATH","VIRTUAL_ENV","PYTHONPATH","PYTHONHOME"}}
    env.update(STRUCTURALAB_PYTHON=sys.executable,PYTHONUTF8="1",PYTHONDONTWRITEBYTECODE="1",
               PATH=os.pathsep.join(map(str,(system,system.parent,system/"WindowsPowerShell/v1.0"))))
    node=shutil.which("node")
    assert node and args.qa_python.is_file()
    checks=[]
    def run(name,command,*,cwd,process_env=env,timeout=180):
        with (evidence/(name+".log")).open("xb") as log:
            p=subprocess.run(command,cwd=cwd,env=process_env,stdin=subprocess.DEVNULL,stdout=log,
                             stderr=subprocess.STDOUT,timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW)
        log=(evidence/(name+".log")).read_text("utf8",errors="replace")
        if p.returncode:
            raise SystemExit(f"{name} failed: {log[-3400:]}")
        print(name,flush=True); checks.append(name)
        return log
    def install(app):
        app.mkdir()
        with zipfile.ZipFile(raw) as z:
            z.extractall(app) # exact paths were checked by inspect()
        assert verify(app)==(manifest["build_id"],len(manifest["files"]))
        assert not any((app/x).exists() for x in (".env",".venv","data",".runtime"))
    def cmd(app,phase,verb,*rest):
        return run(phase+"-"+verb,[str(system/"cmd.exe"),"/d","/c",verb+"-StructuraLab.cmd",*map(str,rest),"--batch"],cwd=app)
    a=out/"新配置 Stage A"; install(a)
    env["STRUCTURALAB_PORT"]=str(choose_port())
    assert "Offline wheelhouse detected" in cmd(a,"initial","Setup")
    cmd(a,"initial","Verify")
    run("seed",[str(args.qa_python),"-B","-X","utf8",str(Path(__file__).resolve()),
                "--seed",str(a/"data"),"--receipt",str(program)],cwd=ROOT,process_env=clean)
    try:
        cmd(a,"initial","Start")
        run("Edge-original",[node,str(ROOT/"apps/web/scripts/verify-lab.cjs"),"http://127.0.0.1:"+env["STRUCTURALAB_PORT"],
                            str(evidence),"original"],cwd=ROOT/"apps/web",process_env=clean,timeout=280)
    finally:
        cmd(a,"initial","Stop")
    cmd(a,"initial","Backup")
    [archive]=(a/"backups").glob("*.slab.zip")
    b=out/"独立 Stage B"; install(b)
    env["STRUCTURALAB_PORT"]=str(choose_port())
    assert "Offline wheelhouse detected" in cmd(b,"restored","Setup")
    cmd(b,"restored","Restore",archive)
    try:
        cmd(b,"restored","Start")
        run("Edge-restored",[node,str(ROOT/"apps/web/scripts/verify-lab.cjs"),"http://127.0.0.1:"+env["STRUCTURALAB_PORT"],
                            str(evidence),"restored"],cwd=ROOT/"apps/web",process_env=clean,timeout=200)
    finally:
        cmd(b,"restored","Stop")
    (evidence/"artifact.json").write_text(json.dumps({"scope":"same Windows host, two isolated executable installations and Edge profiles, no machine or browser config changed","build":manifest["build_id"],"sha256":digest,"checks":checks,"members":len(manifest["files"])+1},indent=2)+"\n",encoding="utf8")

if __name__=="__main__":
    main()

