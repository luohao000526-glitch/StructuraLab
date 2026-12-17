"""Phase 1-3 HTTP/restart smoke check, with an isolated local QA data directory."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import httpx
from manage import port_busy

ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / ".runtime" / ("qa-" + time.strftime("%Y%m%d-%H%M%S"))
ENV = {**os.environ, "STRUCTURALAB_DATA_DIR": str(QA)}
PDB = b"HEADER    SYNTHETIC UPLOAD TEST - NOT A BIOLOGICAL STRUCTURE\nATOM      1  CA  ALA A   1      10.000  11.000  12.000  1.00 20.00           C  \nEND\n"
CIF = b"data_synthetic_upload_test\n#\nloop_\n_atom_site.group_PDB\n_atom_site.id\n_atom_site.type_symbol\n_atom_site.label_atom_id\n_atom_site.label_comp_id\n_atom_site.label_asym_id\n_atom_site.label_seq_id\n_atom_site.Cartn_x\n_atom_site.Cartn_y\n_atom_site.Cartn_z\nATOM 1 C CA ALA A 1 10.0 11.0 12.0\n#\n"
FASTA = b">synthetic_upload_fixture not an experimental sequence\nACDEFGHIKLMNPQRSTVWY\n"


def command(action):
    subprocess.run([sys.executable, str(ROOT / "scripts/manage.py"), action], cwd=ROOT, env=ENV, check=True)


def main():
    if port_busy(3000) or port_busy(8000):
        raise RuntimeError("A service is running. Stop it before isolated QA.")
    QA.mkdir(parents=True, exist_ok=False)
    fixtures = QA / "input-fixtures"
    fixtures.mkdir()
    for filename, content in [("example.pdb", PDB), ("example.cif", CIF), ("example.fasta", FASTA)]:
        (fixtures / filename).write_bytes(content)
    report = {"scope": "Phase1-3 functionality only; synthetic format fixtures, no scientific validation", "qa_data_dir": str(QA), "checks": []}
    command("start")
    try:
        with httpx.Client(base_url="http://localhost:3000/api", timeout=20, trust_env=False) as client:
            assert client.get("/health").json()["app"] == "StructuraLab"
            project = client.post("/projects", json={"name": "QA — 文件持久化", "description": "隔离测试数据"})
            assert project.status_code == 201, project.text
            project_id = project.json()["id"]
            ids = []
            for filename, content, fmt in [("example.pdb", PDB, "pdb"), ("example.cif", CIF, "cif"), ("example.fasta", FASTA, "fasta")]:
                response = client.post("/files", data={"project_id": project_id}, files={"file": (filename, content)})
                assert response.status_code == 201, response.text
                record = response.json()
                digest = hashlib.sha256(content).hexdigest()
                assert record["sha256"] == digest and record["format"] == fmt and record["version"] == 1
                assert client.get(f"/files/{record['id']}/download").content == content
                assert client.get(f"/files/{record['id']}/preview").json()["text"] == content.decode()
                ids.append((record["id"], digest))
            report["checks"].append("Three formats uploaded, previewed, downloaded byte-for-byte with matching SHA256")
            duplicate = client.post("/files", data={"project_id": project_id}, files={"file": ("example.pdb", PDB.replace(b"10.000", b"10.001"))})
            assert duplicate.status_code == 201 and duplicate.json()["version"] == 2
            assert client.get(f"/files/{ids[0][0]}/download").content == PDB
            report["checks"].append("Same-name upload creates version2 while version1 bytes stay unchanged")
            invalid = client.post("/files", data={"project_id": project_id}, files={"file": ("invalid.pdb", b"not coordinates")})
            assert invalid.status_code == 422
            assert len(client.get("/files", params={"project_id": project_id}).json()) == 4
            report["checks"].append("Invalid upload rejected without adding a record")
            caps = {item["id"]: item["status"] for item in client.get("/capabilities").json()}
            assert caps["projects"] == caps["files"] == "available" and caps["analysis"] == "planned"
            report["checks"].append("Available file management and deferred advanced analysis truthfully labelled")
        command("stop")
        command("start")
        with httpx.Client(base_url="http://localhost:3000/api", timeout=20, trust_env=False) as client:
            assert len(client.get("/files", params={"project_id": project_id}).json()) == 4
            for file_id, digest in ids:
                assert hashlib.sha256(client.get(f"/files/{file_id}/download").content).hexdigest() == digest
        report["checks"].append("After real frontend/API restart all4 records persisted; original hashes matched")
        report.update(result="passed", project_id=project_id, file_ids_and_sha256=ids)
    finally:
        command("stop")
        (ROOT / ".runtime/phase1-smoke-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
