"""Serve the prebuilt, same-origin desktop UI. Never mount the install or data root."""
import json
import os
from pathlib import Path

from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .main import ROOT, create_app

from .release_info import desktop_port

PORT = desktop_port(os.environ)


def release_app(site=None, **kwargs):
    site = Path(site) if site is not None else ROOT / "release-web"
    index = site / "index.html"
    if not index.is_file():
        raise RuntimeError("Packaged homepage missing. Extract the complete release ZIP first.")
    manifest = json.loads((site.parent / "RELEASE.json").read_text(encoding="utf-8-sig"))
    app = create_app(desktop=True, build_id=manifest["build_id"], browser_origins=[f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"], **kwargs)
    app.mount("/_next/static", StaticFiles(directory=site / "_next/static"), name="release-assets")

    @app.get("/", include_in_schema=False)
    def homepage():
        return FileResponse(index, media_type="text/html")

    return app
