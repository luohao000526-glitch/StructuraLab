"""Check the shipped payload without importing dependencies or touching project data."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat

ROOT = Path(__file__).resolve().parents[1]


def verify(root):
    root = Path(root).resolve()
    manifest = json.loads((root / "RELEASE.json").read_text(encoding="utf-8-sig"))
    if manifest.get("schema") != 1 or manifest.get("product") != "StructuraLab":
        raise ValueError("Unrecognized release manifest")
    entries = manifest["files"]
    if not isinstance(entries, list) or not entries:
        raise ValueError("Release manifest has no file inventory")
    seen = set()
    for item in entries:
        name = item["path"]
        relative = PurePosixPath(name)
        if (not relative.parts or relative.is_absolute() or relative.as_posix() != name
                or ".." in relative.parts or ":" in name or "\\" in name or name.casefold() in seen):
            raise ValueError(f"Invalid or duplicate inventory entry: {name}")
        seen.add(name.casefold())
        path = root / relative
        for part in (path, *path.parents):
            if part == root:
                break
            if part.is_symlink() or getattr(part.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f"Linked release member: {name}")
        path = path.resolve(strict=True)
        if root not in path.parents or not path.is_file() or path.stat().st_size != item["bytes"]:
            raise ValueError(f"Missing or changed file: {name}")
        expected = item["sha256"]
        with path.open("rb") as source:
            if not re.fullmatch(r"[0-9a-f]{64}", expected) or hashlib.file_digest(source, "sha256").hexdigest() != expected:
                raise ValueError(f"Hash mismatch: {name}")
    for required in ("release-web/index.html", "scripts/manage.py", "apps/api/release_web.py", "requirements.txt"):
        if required not in seen:
            raise ValueError(f"Required file absent from inventory: {required}")
    # Exclude preferences, working data and virtual environments. Runtime imports and UI
    # must not silently combine files from different installations.
    for directory in ("release-web", "apps", "scripts", "engines", "wheelhouse"):
        tree = root / directory
        if tree.exists():
            if tree.is_symlink() or getattr(tree.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f"Linked release directory: {directory}")
            for path in tree.rglob("*"):
                if path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise ValueError(f"Linked release member: {path.name}")
                if not path.is_file() or (path.parent.name == "__pycache__" and path.suffix == ".pyc"):
                    continue
                relative = path.relative_to(root).as_posix()
                if relative.casefold() not in seen:
                    raise ValueError(f"Unlisted release member: {relative}")
    return manifest["build_id"], len(seen)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    try:
        build, count = verify(parser.parse_args().root)
        print(f"StructuraLab {build}: verified size and SHA-256 of {count} packaged files.")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SystemExit(f"Release verification failed: {exc}")
