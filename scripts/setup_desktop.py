"""Desktop bootstrap: no PowerShell, policy changes, global pip or persistent settings."""
from __future__ import annotations

from contextlib import contextmanager
import importlib.metadata
from pathlib import Path
import platform
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.check_release import verify
from apps.api.release_info import BUILD


def compatible():
    if (sys.platform != "win32" or sys.version_info[:2] != (3,12)
            or sys.implementation.name != "cpython" or struct.calcsize("P") != 8
            or platform.machine().lower() not in {"amd64","x86_64"}):
        raise RuntimeError("Windows x64 CPython 3.12 is required.")


def run(python, *args):
    subprocess.run([str(python), "-I", "-B", "-X", "utf8", *args], cwd=ROOT, check=True)


@contextmanager
def idle_copy():
    """Hold the same supervisor lock used by Start, without opening project data."""
    import msvcrt
    folder = ROOT / ".runtime"
    folder.mkdir(exist_ok=True)
    with (folder / "supervisor.lock").open("a+b") as handle:
        handle.seek(0,2)
        if not handle.tell():
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise RuntimeError("Stop this copy of StructuraLab before running Setup.") from None
        yield


def check_pins():
    for row in (ROOT / "requirements-win-x64.lock").read_text("utf-8").splitlines():
        if not row or row.startswith("#"):
            continue
        name, version = row.split()[0].split("==",1)
        if importlib.metadata.version(name) != version:
            raise ValueError("Installed version differs from the lock: "+name)
    print("All pinned dependency versions match.")


def main():
    compatible()
    if sys.argv[1:] == ["--check-versions"]:
        check_pins()
        return
    current, count = verify(ROOT)
    if current != BUILD:
        raise ValueError("Release build differs from the setup script")
    print(f"StructuraLab {current}: verified {count} release files.", flush=True)
    with idle_copy():
        python = ROOT / ".venv/Scripts/python.exe"
        if not python.is_file():
            run(sys.executable,"-m","venv",".venv")
        run(python,"-c","import sys,struct; assert sys.version_info[:2]==(3,12) and struct.calcsize('P')==8 and sys.prefix!=sys.base_prefix")
        install = ["-m","pip","--isolated","install","--disable-pip-version-check","--no-cache-dir","--no-input",
                   "--require-hashes","--only-binary=:all:","-r","requirements-win-x64.lock"]
        if not (ROOT / "wheelhouse").is_dir():
            raise ValueError("Offline wheelhouse missing. Re-extract the complete desktop ZIP.")
        install.extend(["--no-index","--find-links",str(ROOT / "wheelhouse")])
        print("Offline wheelhouse detected. No package index will be used.",flush=True)
        run(python,*install)
        run(python,"-m","pip","--isolated","check")
        run(python,"scripts/setup_desktop.py","--check-versions")
    print("Ready. Run Start-StructuraLab.cmd. No Node.js required. MAFFT and US-align are optional.")


if __name__=="__main__":
    try:
        main()
    except (ValueError, OSError, TypeError, KeyError, RuntimeError, subprocess.CalledProcessError, importlib.metadata.PackageNotFoundError) as exc:
        raise SystemExit(f"Setup stopped: {exc}")

