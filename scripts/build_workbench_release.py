"""Assemble the Windows single-process workbench from an existing production build.

Usage: python scripts/build_workbench_release.py --output <new sibling directory>
Does not install dependencies, start services or read a research data directory.
"""
from __future__ import annotations

import argparse
import hashlib
import io
from html.parser import HTMLParser
import json
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import tempfile
from urllib.parse import urlsplit
import zipfile

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "apps/web"
sys.path.insert(0, str(ROOT))
from apps.api.release_info import BUILD, DEFAULT_PORT
ROOT_FILES = ("scripts/setup_desktop.py","Migrate-StructuraLab.cmd","scripts/workspace_migrate.py", "Backup-StructuraLab.cmd", "Restore-StructuraLab.cmd", "scripts/workspace_backup.py",
              "requirements-win-x64.lock", "Setup-StructuraLab.cmd", "Start-StructuraLab.cmd", "Stop-StructuraLab.cmd", "Verify-StructuraLab.cmd",
              "scripts/setup.ps1", "scripts/manage.py", "scripts/check_release.py", "requirements.txt",
              "apps/api/samples/1CRN.cif")
LICENSE = re.compile(r"^(?:LICEN[SC]ES?|COPYING|COPYRIGHT|NOTICES?)(?:[-. _].*)?$", re.I)
PUBLIC_EXT = {".js", ".css", ".woff", ".woff2", ".svg", ".png", ".jpg", ".webp", ".avif", ".wasm"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(obj):
    return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode()


def safe_source(path):
    if not path.is_relative_to(ROOT) or ".." in path.parts:
        raise ValueError(f"Source path outside allowlist: {path}")
    probe = path
    while probe != ROOT:
        if probe.is_symlink() or getattr(probe.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"Linked source is not eligible: {probe}")
        probe = probe.parent
    if not path.is_file():
        raise ValueError(f"Not a file: {path}")
    return path.read_bytes()


def member_name(name):
    path = PurePosixPath(name)
    if not name or name != path.as_posix() or name.startswith("/") or ".." in path.parts or "\\" in name or ":" in name:
        raise ValueError(f"Unsafe member name: {name}")
    return name


def ensure_portable(name, data):
    # The final ZIP is a strictly selected text-based product, not a snapshot.
    # Refuse a leaked build-root/profile path even in JSON/URL-escaped code.
    normalized = data.lower().replace(b"\\", b"/").replace(b"%3a", b":").replace(b"%5c", b"/").replace(b"%2f", b"/")
    normalized = re.sub(b"/{2,}", b"/", normalized)
    private_paths = (ROOT.parent.as_posix(), Path.home().as_posix())
    if any(len(path) > 3 and path.lower().encode() + b"/" in normalized for path in private_paths):
        raise ValueError(f"Machine-specific path in packaged member: {name}")


class AssetLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.assets = set()

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "script" or tag == "link" and values.get("rel") in {"stylesheet", "preload", "modulepreload"}:
            value = values.get("src" if tag == "script" else "href")
            if value:
                link = urlsplit(value)
                if link.netloc or link.scheme or not link.path.startswith("/_next/static/"):
                    raise ValueError(f"Unexpected external or server-only asset: {value}")
                self.assets.add("release-web" + link.path)


def collect(wheelhouse):
    members = {}
    folded = set()

    def add(name, data):
        name = member_name(name)
        if name.casefold() in folded:
            raise ValueError(f"Duplicate package member: {name}")
        folded.add(name.casefold())
        ensure_portable(name, data)
        members[name] = data

    version = json.loads(safe_source(WEB / "package.json"))["version"]
    if BUILD != version or safe_source(WEB / "app/app-version.ts").decode().strip() != f'export const APP_VERSION = "{version}" as const;':
        raise ValueError("Source and release series disagree")
    for name in ROOT_FILES:
        add(name, safe_source(ROOT / name))
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        if (ROOT / name).is_file():
            add(name, safe_source(ROOT / name))
    # Only executable backend source is part of the product, never development
    # docs, fixtures, test results, build workspaces or downloaded solver payloads.
    for directory in ("apps/api", "engines"):
        for path in sorted((ROOT / directory).rglob("*.py")):
            if "__pycache__" not in path.parts:
                add(path.relative_to(ROOT).as_posix(), safe_source(path))
    readme = safe_source(ROOT / "packaging/windows/README.zh-CN.md").decode("utf8")
    if "{{BUILD}}" not in readme or "{{PORT}}" not in readme:
        raise ValueError("README requires build and port placeholders")
    add("README.md", readme.replace("{{BUILD}}", BUILD).replace("{{PORT}}", str(DEFAULT_PORT)).encode("utf8"))
    requirements = sorted(safe_source(ROOT / "requirements.txt").decode().splitlines())
    locked = [line for line in safe_source(ROOT / "requirements-win-x64.lock").decode().splitlines() if line and not line.startswith("#")]
    if (sorted(row.split()[0] for row in locked) != requirements
            or not all(re.fullmatch(r"[A-Za-z0-9_.-]+==[A-Za-z0-9_.+-]+ --hash=sha256:[0-9a-f]{64}", x) for x in locked)):
        raise ValueError("Windows dependency lock differs from requirements")
    if wheelhouse is not None:
        expected = {line.rsplit(":", 1)[1]: line.split()[0] for line in locked}
        notices = []
        wheelhouse = Path(wheelhouse)
        if not wheelhouse.is_dir() or wheelhouse.is_symlink() or getattr(wheelhouse.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Wheelhouse must be a local directory")
        for path in sorted(wheelhouse.glob("*.whl")):
            if (not re.fullmatch(r"[a-zA-Z0-9_.+-]+[.]whl", path.name) or not path.is_file()
                    or path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError("Unexpected wheel path")
            data = path.read_bytes()
            digest = sha(data)
            requirement = expected.pop(digest, None)
            if not requirement:
                raise ValueError("Extra, duplicate or mismatched wheel: " + path.name)
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if archive.testzip() is not None:
                    raise ValueError("Invalid wheel: " + path.name)
                license_files = [name for name in archive.namelist()
                                 if "/licenses/" in name.lower() or LICENSE.match(PurePosixPath(name).name)]
            notices.append({"requirement": requirement, "file": path.name, "sha256": digest,
                            "bytes": len(data), "notice_paths_inside_wheel": license_files})
            # Exact, release-file-locked binary, not a local text or user file.
            name = member_name("wheelhouse/" + path.name)
            if name.casefold() in folded:
                raise ValueError("Duplicate wheel filename")
            folded.add(name.casefold())
            members[name] = data
        if expected or len(notices) != len(locked):
            raise ValueError("The wheelhouse is incomplete")
        add("notices/python-wheels.json", json_bytes({"scope": "Exact Windows x64 CPython 3.12 wheels. Notices remain inside each original wheel. Not redistribution clearance.", "packages": notices}))
    else:
        raise ValueError("A formal desktop package must be installable without a package index")
    add("notices/THIRD_PARTY_NOTICES.md", safe_source(ROOT / "packaging/windows/THIRD_PARTY_NOTICES.md"))
    nextdir = WEB / ".next"
    frontend_id = safe_source(nextdir / "BUILD_ID").decode().strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", frontend_id):
        raise ValueError("Invalid Next production build identifier")
    html = safe_source(nextdir / "server/app/index.html")
    add("release-web/index.html", html)
    static = nextdir / "static"
    for path in sorted(static.rglob("*")):
        if not path.is_file() or path.suffix == ".map":
            continue
        relative = path.relative_to(static).as_posix()
        if path.suffix.lower() not in PUBLIC_EXT:
            raise ValueError(f"Unexpected frontend artifact requires review: {relative}")
        add("release-web/_next/static/" + relative, safe_source(path))
    links = AssetLinks()
    links.feed(html.decode())
    if not links.assets or not links.assets <= members.keys() or not any(p.startswith(f"release-web/_next/static/{frontend_id}/") for p in members):
        raise ValueError("Homepage references missing resources or inconsistent production build")
    if any(p.startswith("release-web/") and p.endswith(".js") and b"sourceMappingURL=data:" in b for p, b in members.items()):
        raise ValueError("Inline JavaScript source map is not eligible")

    # Retain the license/notice texts of installed production dependencies, a
    # conservative superset of code in the browser bundle, and Next's vendored notices.
    lock = json.loads(safe_source(WEB / "package-lock.json"))
    notices = []
    for rel, meta in sorted(lock["packages"].items()):
        if not rel or meta.get("dev"):
            continue
        member_name(rel)
        if not rel.startswith("node_modules/"):
            raise ValueError(f"Unsupported npm source: {rel}")
        folder = WEB / rel
        if not folder.is_dir():  # Optional dependencies for other platforms.
            continue
        pkg = json.loads(safe_source(folder / "package.json"))
        if pkg["version"] != meta["version"]:
            raise ValueError(f"Installed package differs from production lock: {rel}")
        license_files = []
        def notice(path):
            target = "notices/npm/" + rel.removeprefix("node_modules/").replace("/node_modules/", "/nested/") + "/" + path.relative_to(folder).as_posix()
            add(target, safe_source(path))
            license_files.append(target)
        for path in sorted(folder.iterdir()):
            if path.is_file() and LICENSE.match(path.name):
                notice(path)
        if rel == "node_modules/next":
            for path in sorted((folder / "dist/compiled").rglob("*")):
                if path.is_file() and LICENSE.match(path.name):
                    notice(path)
        notices.append({"name": pkg["name"], "version": pkg["version"], "declared_license": meta.get("license"),
                        "installed_path": rel, "notice_files": license_files})
    if not {"next", "molstar", "react", "react-dom", "lucide-react"} <= {n["name"] for n in notices if n["notice_files"]}:
        raise ValueError("Missing required frontend license text")
    add("notices/frontend-inventory.json", json_bytes({
        "scope": "Installed production npm dependencies and available notices, including Next vendored notices; a superset of browser code. No npm runtime or native solvers included. Not a public redistribution clearance.",
        "lock_sha256": sha(safe_source(WEB / "package-lock.json")), "packages": notices}))
    rows = [{"path": key, "bytes": len(data), "sha256": sha(data)} for key, data in sorted(members.items())]
    manifest = {"schema": 1, "product": "StructuraLab", "version": version, "build_id": BUILD,
                "platform": "Windows x64", "audience": "internal-workbench-preview", "default_port": DEFAULT_PORT, "frontend_build_id": frontend_id,
                "optional_external_tools": ["MAFFT", "US-align"], "files": rows}
    add("RELEASE.json", json_bytes(manifest))
    return manifest, members


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New, nonexistent release directory outside the source tree")
    parser.add_argument("--wheelhouse", type=Path, required=True, help="Include the exact pinned wheels for offline Setup")
    args = parser.parse_args()
    out = args.output.resolve()
    if out.exists() or out == ROOT or out.is_relative_to(ROOT) or not out.parent.is_dir():
        parser.error("Choose a new directory outside the working tree, inside an existing parent")
    manifest, members = collect(args.wheelhouse)
    kind = "-offline" if args.wheelhouse else ""
    name = f"StructuraLab-{BUILD}-windows-x64{kind}.zip"
    with tempfile.TemporaryDirectory(prefix=".structuralab-release-", dir=out.parent) as scratch:
        stage = Path(scratch) / "verified"
        stage.mkdir()
        archive = stage / name
        with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for key, data in sorted(members.items()):
                info = zipfile.ZipInfo(key, (2020, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                z.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        with zipfile.ZipFile(archive) as z:
            if z.namelist() != sorted(members) or z.testzip() is not None:
                raise RuntimeError("Archive verification failed")
            for item in manifest["files"]:
                data = z.read(item["path"])
                if len(data) != item["bytes"] or sha(data) != item["sha256"]:
                    raise RuntimeError(f"Integrity mismatch: {item['path']}")
        digest = sha(archive.read_bytes())
        (stage / "RELEASE.json").write_bytes(members["RELEASE.json"])
        (stage / "SHA256SUMS.txt").write_bytes(f"{digest}  {name}\n".encode())
        stage.rename(out)
    print(json.dumps({"archive": name, "bytes": (out / name).stat().st_size, "members": len(members), "sha256": digest}))


if __name__ == "__main__":
    main()
