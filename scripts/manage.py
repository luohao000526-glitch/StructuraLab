"""Local supervisor; terminates only child processes created by this run."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".runtime"
STATE = RUNTIME / "server.json"
STOP = RUNTIME / "stop-request.json"
PACKAGED = (ROOT / "RELEASE.json").is_file()
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
from apps.api.release_info import BUILD, desktop_port


def config():
    env = os.environ.copy()
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                if key.strip().startswith("STRUCTURALAB_"):
                    env.setdefault(key.strip(), value.strip().strip("\"'"))
    env.setdefault("NEXT_TELEMETRY_DISABLED", "1")
    data = Path(env.get("STRUCTURALAB_DATA_DIR", str(ROOT / "data")))
    env["STRUCTURALAB_DATA_DIR"] = str(data if data.is_absolute() else ROOT / data)
    return env


PORTS = (desktop_port(config()),) if PACKAGED else (3000, 8000)
URL = f"http://127.0.0.1:{PORTS[0]}" if PACKAGED else "http://localhost:3000"


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(value):
    temporary = STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(STATE)


def health(url):
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=2) as response:
            return json.load(response)
    except Exception:
        return None


def ready():
    if PACKAGED:
        endpoint = health(URL + "/api/health")
        return bool(endpoint and endpoint.get("app") == "StructuraLab" and endpoint.get("status") == "ok"
                    and endpoint.get("build_id") == BUILD and endpoint.get("worker") == "running")
    h = health("http://127.0.0.1:8000/api/health")
    proxy = health("http://localhost:3000/api/health")
    return bool(h and proxy and h.get("app") == "StructuraLab" and proxy.get("app") == "StructuraLab" and h.get("status") == "ok" and proxy.get("status") == "ok")


def port_busy(port):
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def acquire_supervisor_lock(path):
    """Return the open lock handle, or None if another process holds it."""
    import errno
    handle = path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0, os.SEEK_END)
            if not handle.tell():
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle
    except OSError as error:
        handle.close()
        if error.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
            return None
        raise


def supervisor_active():
    path = RUNTIME / "supervisor.lock"
    if not path.exists():
        return False
    probe = acquire_supervisor_lock(path)
    if probe is None:
        return True
    probe.close()
    return False


def serve(run_id):
    RUNTIME.mkdir(exist_ok=True)
    lock = acquire_supervisor_lock(RUNTIME / "supervisor.lock")
    if lock is None:
        print("Another StructuraLab supervisor is already running.", flush=True)
        return 1
    children, streams = [], []
    state = {"run_id": run_id, "root": str(ROOT), "supervisor_pid": os.getpid(),
             "status": "starting", "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "url": URL}
    try:
        if any(port_busy(port) for port in PORTS):
            raise RuntimeError(f"Required port occupied ({PORTS}). Existing services have not been stopped.")
        env = config()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONUTF8"] = "1"
        if PACKAGED:
            commands = [("api", [sys.executable, "-m", "uvicorn", "apps.api.release_web:release_app",
                                 "--factory", "--host", "127.0.0.1", "--port", str(PORTS[0])], ROOT)]
        else:
            node = shutil.which("node")
            if not node:
                raise RuntimeError("Node.js was not found on PATH.")
            commands = [
                ("api", [sys.executable, "-m", "uvicorn", "apps.api.main:app", "--host", "127.0.0.1", "--port", "8000"], ROOT),
                ("web", [node, str(ROOT / "apps/web/node_modules/next/dist/bin/next"), "start", "--hostname", "127.0.0.1", "--port", "3000"], ROOT / "apps/web"),
            ]
        for name, command, cwd in commands:
            log_path = RUNTIME / f"{run_id}-{name}.log"
            stream = log_path.open("ab", buffering=0)
            streams.append(stream)
            child = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                stdout=stream, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            children.append(child)
            state[name + "_pid"], state[name + "_log"] = child.pid, str(log_path)
        write_state(state)
        deadline = time.monotonic() + 60
        while True:
            if read_json(STOP).get("run_id") == run_id:
                state["status"] = "stopping"
                break
            if any(child.poll() is not None for child in children):
                raise RuntimeError("A service exited. See the api_log and web_log in server.json.")
            if state["status"] == "starting":
                if ready():
                    state["status"] = "running"
                    write_state(state)
                elif time.monotonic() > deadline:
                    raise RuntimeError("Services did not become ready within 60 seconds.")
            time.sleep(0.4)
        return 0
    except Exception as exc:
        state.update(status="failed", error=str(exc))
        print(str(exc), flush=True)
        return 1
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
        for child in reversed(children):
            try:
                child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=3)
        for stream in streams:
            stream.close()
        if state["status"] != "failed":
            state["status"] = "stopped"
        state["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        write_state(state)
        lock.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["start", "stop", "status", "serve"])
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--run-id")
    args = parser.parse_args()
    if args.action == "serve":
        return serve(args.run_id or uuid.uuid4().hex)
    if args.action == "status":
        print(json.dumps({"services_ready": ready(), "supervisor_active": supervisor_active(), "runtime": read_json(STATE)}, indent=2))
        return 0
    if args.action == "stop":
        current = read_json(STATE)
        if current.get("status") not in {"running", "starting"} or not supervisor_active():
            print("No active StructuraLab supervisor. No processes were changed.")
            return 0
        STOP.write_text(json.dumps({"run_id": current["run_id"]}), encoding="utf-8")
        for _ in range(80):
            if read_json(STATE).get("status") in {"stopped", "failed"}:
                print("StructuraLab stopped. All project data has been preserved.")
                return 0
            time.sleep(0.25)
        print("Stop requested; no acknowledgment. No unrelated processes were stopped.")
        return 1
    if supervisor_active() and ready():
        print("StructuraLab is already running: " + URL)
        if args.open:
            webbrowser.open(URL)
        return 0
    if PACKAGED:
        from scripts.check_release import verify
        try:
            current_build, _ = verify(ROOT)
            if current_build != BUILD:
                raise ValueError("Wrong build ID")
        except (ValueError, OSError, KeyError, TypeError) as exc:
            print(f"Release integrity check failed; no service was started: {exc}")
            return 1
    marker = "release-web/index.html" if PACKAGED else "apps/web/.next/BUILD_ID"
    if not (ROOT / marker).is_file():
        print("Frontend build missing. Re-extract the release or run Setup-StructuraLab.cmd in a source checkout.")
        return 1
    if any(port_busy(port) for port in PORTS):
        print(f"Required port occupied ({PORTS}); this copy did not start or open another instance.")
        return 1
    RUNTIME.mkdir(exist_ok=True)
    run_id = uuid.uuid4().hex
    with (RUNTIME / f"{run_id}-supervisor.log").open("ab") as out:
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "serve", "--run-id", run_id],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            start_new_session=os.name != "nt")
    for _ in range(150):
        state = read_json(STATE)
        if state.get("run_id") == run_id:
            if state.get("status") == "running":
                print("StructuraLab ready: " + URL)
                if not PACKAGED:
                    print("API docs: http://127.0.0.1:8000/docs")
                if args.open:
                    webbrowser.open(URL)
                return 0
            if state.get("status") == "failed":
                print(state.get("error"))
                return 1
        time.sleep(0.5)
    print("Startup pending. Check .runtime/server.json and its log paths.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
