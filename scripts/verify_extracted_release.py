"""Exercise a freshly installed, unused ZIP extraction using only its own server.

Run from the developer checkout. The extraction, QA database and output folder
must be inside its .runtime subtree. The supplied ZIP and formal data stay intact.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from apps.api.release_info import BUILD, DEFAULT_PORT
BASE = f"http://127.0.0.1:{DEFAULT_PORT}"
NATIVE = {"mafft_msa", "usalign_pairwise"}
CORE = {"structure_summary", "sequence_summary", "residue_mapping", "structure_prepare", "atom_distance"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--isolated-port", type=int, help="Test an extracted server without occupying the user's release port")
    args = parser.parse_args()
    port = args.isolated_port if args.isolated_port is not None else DEFAULT_PORT
    if not 1024 <= port <= 65535 or args.isolated_port == DEFAULT_PORT:
        parser.error("Use a separate unprivileged port for isolated acceptance")
    transport = f"http://127.0.0.1:{port}"
    install, out = args.install.resolve(), args.output.resolve()
    if not all((ROOT / ".runtime") in path.parents for path in (install, out)) or install == out:
        raise SystemExit("Use a fresh isolated QA extraction and evidence folder")
    manifest = json.loads((install / "RELEASE.json").read_text(encoding="utf-8"))
    py = install / ".venv/Scripts/python.exe"
    if manifest["build_id"] != BUILD or not py.exists() or any((install / name).exists() for name in (".env", "data")):
        raise SystemExit("Expected unused installed release, without configuration or prior service data")
    if digest((install / "apps/api/samples/1CRN.cif").read_bytes()) != digest((ROOT / "tests/fixtures/1CRN.cif").read_bytes()):
        raise SystemExit("Bundled 1CRN coordinates differ from the reference fixture")
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            raise SystemExit("Release port in use; nothing changed")
    out.mkdir(exist_ok=False, parents=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("STRUCTURALAB_")}
    env["STRUCTURALAB_DATA_DIR"] = str(out / "qa-data")
    report = {"build": BUILD, "web_build": manifest["frontend_build_id"], "status": "failed", "checks": [], "jobs": []}
    files, expected_results = {}, {}
    client = httpx.Client(base_url=transport, trust_env=False, timeout=50)
    running = False
    server = None

    def action(name):
        nonlocal running, server
        if args.isolated_port is None:
            subprocess.run([py, "scripts/manage.py", name], cwd=install, env=env, check=True, timeout=100)
        elif name == "start":
            with (out / "server.log").open("ab") as log:
                server = subprocess.Popen([py, "-m", "uvicorn", "apps.api.release_web:release_app", "--factory",
                                           "--host", "127.0.0.1", "--port", str(port)],
                                          cwd=install, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            running = True
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    raise RuntimeError("Isolated server exited; see server.log")
                try:
                    if get("/api/health").json()["build_id"] == BUILD:
                        break
                except httpx.TransportError:
                    time.sleep(.15)
            else:
                raise TimeoutError("Isolated server did not become ready")
        else:
            server.terminate()
            server.wait(timeout=15)
            server = None
        running = name == "start"

    def get(url):
        response = client.get(url)
        response.raise_for_status()
        return response

    def post(url, **kwargs):
        response = client.post(url, **kwargs)
        response.raise_for_status()
        return response.json()

    def available():
        tools = get("/api/tools").json()
        assert len(tools) == 7
        return {t["tool_id"] for t in tools if t["available"]}

    def upload(name, data):
        row = post("/api/files", data={"project_id": project}, files={"file": (name, data)})
        assert len(data) == row["size"] and digest(data) == row["sha256"]
        files[row["id"]] = row["sha256"]
        return row["id"]

    def job(tool, file, parameters=None, **kwargs):
        submitted = post("/api/tasks", json={"tool_id": tool, "file_id": file, "parameters": parameters or {}, **kwargs})
        task_id = submitted["id"]
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            row = get("/api/tasks/" + task_id).json()
            if row["status"] not in {"queued", "running", "cancelling"}:
                break
            time.sleep(.12)
        assert row["status"] == "completed", (tool, row["status"], row.get("error"))
        result = {}
        for entry in row["results"]:
            blob = get(entry["download_url"]).content
            assert digest(blob) == entry["sha256"]
            expected_results[entry["download_url"]] = entry["sha256"]
            result[entry["name"]] = blob
        assert "provenance.json" in result and row["logs"]
        report["jobs"].append({"tool": tool, "task_id": task_id, "artifacts": len(result)})
        return result

    try:
        action("start")
        assert get("/api/health").json()["build_id"] == BUILD and get("/api/stats").json()["file_count"] == 0
        assert available() == CORE
        project = post("/api/projects", json={"name": "RELEASE-QA-SMOKE"})["id"]
        pdb = upload("1CRN.pdb", (ROOT / "tests/fixtures/1CRN.pdb").read_bytes())
        fasta = upload("release-test.fasta", b">a\nACGTACGT\n>b\nACGACGT\n")
        summary = json.loads(job("structure_summary", pdb)["structure_summary.json"])
        assert summary["summary"]["atom_count"] == 327
        assert json.loads(job("sequence_summary", fasta)["sequence_summary.json"])["summary"] == {"record_count": 2, "residue_count": 15}
        assert len(job("residue_mapping", pdb)["residue_mapping.csv"].splitlines()) == 47
        assert b"_atom_site." in job("structure_prepare", pdb)["prepared.cif"]
        dist = json.loads(job("atom_distance", pdb, {"model_id": "1", "atom_a_index": 1, "atom_b_index": 2})["distance.json"])["distance_angstrom"]
        assert abs(dist - math.dist((17.047, 14.099, 3.625), (16.967, 12.784, 4.338))) < 1e-5
        report["checks"].append("Five built-in tools completed with validated artifacts; two external tools correctly unavailable")
        subprocess.run([shutil.which("node"), str(ROOT / "apps/web/scripts/verify-release-ui.mjs"),
                        "--base", BASE, "--transport", transport, "--out", str(out / "browser")], check=True, timeout=180)
        report["checks"].append("Edge UI, local lazy-loaded Mol*, source selection, PNG and build label")
        action("stop")
        # Simulate a user opting in to already trusted engines without installing them in the delivered ZIP.
        (install / ".env").write_text(f"STRUCTURALAB_TOOLS_DIR={ROOT / 'tools'}\n", encoding="utf-8")
        if args.isolated_port is not None:
            env["STRUCTURALAB_TOOLS_DIR"] = str(ROOT / "tools")
        action("start")
        assert available() == CORE | NATIVE
        ref = upload("1CRN.cif", (ROOT / "tests/fixtures/1CRN.cif").read_bytes())
        ali = json.loads(job("usalign_pairwise", pdb, {"mobile_model_id": "1", "mobile_auth_asym_id": "A", "reference_model_id": "1", "reference_auth_asym_id": "A", "atom_selection": "CA", "alignment_mode": "rigid", "altloc_policy": "highest_occupancy"}, reference_file_id=ref)["alignment.json"])
        assert ali["metrics"]["aligned_length"] == 46 and ali["metrics"]["tm_score_mobile"] > .999
        msa = json.loads(job("mafft_msa", fasta, {"sequence_type": "dna"})["msa.json"])
        assert [r["aligned_sequence"].replace("-", "") for r in msa["records"]] == ["ACGTACGT", "ACGACGT"]
        report["checks"].append("Two separately configured native engines completed tasks (46 aligned residues; both DNA records round-tripped)")
        action("stop")
        action("start")
        for file, sha in files.items():
            assert digest(get(f"/api/files/{file}/download").content) == sha
        for url, sha in expected_results.items():
            assert digest(get(url).content) == sha
        for row in report["jobs"]:
            assert get("/api/tasks/" + row["task_id"]).json()["status"] == "completed"
        report.update(status="passed", verified_originals=len(files), verified_task_artifacts=len(expected_results))
        report["checks"].append("All originals, completed jobs and result bytes retained after service restart")
    except BaseException as exc:
        report["error"] = repr(exc)
        raise
    finally:
        client.close()
        try:
            if running:
                action("stop")
        finally:
            (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
