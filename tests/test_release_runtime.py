import hashlib
import json

from fastapi.testclient import TestClient
import pytest

from apps.api.release_web import release_app, PORT
from scripts import check_release, manage


def make_release(path):
    site = path / "release-web"
    static = site / "_next/static"
    static.mkdir(parents=True)
    (static / "asset.js").write_text("ok")
    (site / "index.html").write_text("<html>release</html>")
    for name in ("scripts/manage.py", "apps/api/release_web.py", "requirements.txt"):
        source = path / name
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("fixture")
    entries = [{"path": p.relative_to(path).as_posix(), "bytes": p.stat().st_size,
                "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in path.rglob("*") if p.is_file()]
    manifest = {"schema": 1, "product": "StructuraLab", "build_id": "test-local", "files": entries}
    (path / "RELEASE.json").write_text(json.dumps(manifest))
    return site


def test_release_routes_and_same_origin_writes(tmp_path):
    site = make_release(tmp_path)
    with TestClient(release_app(site, data_dir=tmp_path / "data", start_worker=False)) as c:
        assert c.get("/").text == "<html>release</html>"
        assert c.get("/_next/static/asset.js").text == "ok"
        assert c.get("/api/health").json()["build_id"] == "test-local"
        for url in ("/RELEASE.json", "/data/structuralab.sqlite3", "/scripts/manage.py", "/api/no-such-endpoint"):
            assert c.get(url).status_code == 404
        assert c.post("/api/projects", headers={"origin":f"http://127.0.0.1:{PORT}"}, json={"name":"local"}).status_code == 201
        assert c.post("/api/projects", headers={"origin":"http://127.0.0.1:8765"}, json={"name":"older-release"}).status_code == 403
        assert c.post("/api/projects", headers={"origin":"http://localhost:3000"}, json={"name":"other"}).status_code == 403


def test_release_verify_ignores_user_files_and_detects_changed_assets(tmp_path):
    site = make_release(tmp_path)
    (tmp_path / ".env").write_text("custom")
    assert check_release.verify(tmp_path) == ("test-local", 5)
    (site / "_next/static/asset.js").write_text("xx")
    with pytest.raises(ValueError, match="Hash mismatch"):
        check_release.verify(tmp_path)


def test_start_does_not_open_a_different_install_that_occupies_the_port(tmp_path, monkeypatch):
    make_release(tmp_path)
    monkeypatch.setattr(manage, "BUILD", "test-local")
    monkeypatch.setattr(manage, "ROOT", tmp_path)
    monkeypatch.setattr(manage, "PACKAGED", True)
    monkeypatch.setattr(manage.sys, "argv", ["manage.py", "start", "--open"])
    monkeypatch.setattr(manage, "supervisor_active", lambda: False)
    monkeypatch.setattr(manage, "ready", lambda: True)
    monkeypatch.setattr(manage, "port_busy", lambda port: True)
    monkeypatch.setattr(manage.webbrowser, "open", lambda url: pytest.fail("Opened another installation"))
    assert manage.main() == 1
