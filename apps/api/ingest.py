"""Bounded, fixed-origin RCSB coordinate import; never a compute task."""
from __future__ import annotations

import hashlib
import re
import zlib
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

import anyio
import httpx
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.concurrency import run_in_threadpool
from gemmi import cif

from .analysis import IntegrityError, bytes_snapshot
from .file_storage import ImportConflict, imported_request, publish_file
from .store import now
from .validation import ValidationError, validate_upload

TOTAL_DOWNLOAD_SECONDS = 30
MAX_CONCURRENT_DOWNLOADS = 2


def request_uuid(value):
    return str(UUID(value))


def canonical_pdb_id(value: str) -> str:
    value = value.strip()
    if re.fullmatch(r"[1-9][A-Za-z0-9]{3}", value):
        return "pdb_0000" + value.lower()
    if re.fullmatch(r"pdb_[A-Za-z0-9]{8}", value, re.IGNORECASE):
        return value.lower()
    raise ValueError("请输入四位 PDB ID 或 pdb_ 加八位字母数字的扩展 ID；不接受 URL 或路径。")


class PdbImport(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    project_id: str = Field(min_length=1, max_length=100)
    pdb_id: str = Field(min_length=4, max_length=100)
    request_id: str = Field(min_length=36, max_length=36)

    @field_validator("pdb_id")
    @classmethod
    def valid_id(cls, value):
        canonical_pdb_id(value)
        return value.strip()

    @field_validator("request_id")
    @classmethod
    def valid_request(cls, value):
        return request_uuid(value)


def import_filename(canonical):
    legacy = canonical[8:] if canonical.startswith("pdb_0000") else ""
    return (legacy.upper() if re.fullmatch(r"[1-9][a-z0-9]{3}", legacy) else canonical) + ".cif"


def validate_import(store, content, canonical):
    name = import_filename(canonical)
    fmt, validation = validate_upload(name, content)
    document = cif.read_string(content.decode("utf-8-sig"))
    if len(document) != 1:
        raise ValidationError("PDB 导入要求一个明确的 mmCIF 数据块。")
    block = document.sole_block()
    raw_entry = block.find_value("_entry.id")
    entry_id = cif.as_string(raw_entry) if raw_entry else ""
    try:
        if canonical_pdb_id(entry_id) != canonical or canonical_pdb_id(block.name) != canonical:
            raise ValueError("mismatch")
        accessions = block.find(["_database_2.database_id", "_database_2.pdbx_database_accession"])
        for row in accessions:
            if cif.as_string(row[0]).upper() == "PDB" and row[1] not in {".", "?"}:
                if canonical_pdb_id(cif.as_string(row[1])) != canonical:
                    raise ValueError("mismatch")
    except ValueError as exc:
        raise ValidationError("下载坐标的 entry ID、数据块或 PDB accession 与请求条目不一致。") from exc
    # Successful imports must be usable by the current structure parser; inspect
    # an owned snapshot and preserve the original bytes without serialization.
    from engines.structure.parser import parse_structure
    with bytes_snapshot(store, content, "cif") as path:
        parsed = parse_structure(path, "cif")
    if canonical_pdb_id(parsed["metadata"]["entry_id"]) != canonical:
        raise ValidationError("结构解析得到的条目身份不一致。")
    validation["checks"].append("RCSB 请求 ID 与源 mmCIF 条目身份一致，结构解析通过。")
    return name, fmt, validation, entry_id


def _header(value):
    if value is None:
        return None
    return "".join(c for c in value[:512] if ord(c) >= 32 and ord(c) != 127)


async def download_coordinates(request: Request, url: str, limit: int):
    transport = getattr(request.app.state, "pdb_import_transport", None)
    try:
        with anyio.fail_after(TOTAL_DOWNLOAD_SECONDS):
            async with httpx.AsyncClient(transport=transport, trust_env=False, follow_redirects=False,
                                         timeout=httpx.Timeout(10, connect=5), headers={"Accept-Encoding": "identity", "User-Agent": "StructuraLab controlled PDB import"}) as client:
                async with client.stream("GET", url) as response:
                    if response.status_code in {404, 410}:
                        raise HTTPException(404, "RCSB 当前没有可下载的此 PDB 条目；未导入或替换其他条目。")
                    if response.status_code != 200:
                        raise HTTPException(502, f"RCSB 返回 HTTP {response.status_code}，未保存文件。")
                    encoding = response.headers.get("content-encoding", "identity").lower()
                    if encoding not in {"identity", "gzip"}:
                        raise HTTPException(502, "下载响应使用不支持的压缩编码，未保存文件。")
                    decoder = zlib.decompressobj(31) if encoding == "gzip" else None
                    wire_limit = limit + 65536 if decoder else limit
                    declared = response.headers.get("content-length")
                    if declared is not None:
                        if not declared.isascii() or not declared.isdigit():
                            raise HTTPException(502, "下载响应的文件长度无效。")
                        if int(declared) > wire_limit:
                            raise HTTPException(413, "远端结构超过本地文件大小限制。")
                    chunks = bytearray()
                    wire_size = 0
                    async for chunk in response.aiter_raw():
                        wire_size += len(chunk)
                        if wire_size > wire_limit:
                            raise HTTPException(413, "远端结构超过本地文件大小限制。")
                        if decoder:
                            pending = chunk
                            while pending:
                                try:
                                    decoded = decoder.decompress(pending, limit - len(chunks) + 1)
                                except zlib.error as exc:
                                    raise HTTPException(502, "RCSB gzip 传输损坏，未保存文件。") from exc
                                chunks.extend(decoded)
                                if len(chunks) > limit:
                                    raise HTTPException(413, "解压后的结构超过本地文件大小限制。")
                                if decoder.unused_data:
                                    raise HTTPException(502, "gzip 传输包含多余数据，未保存文件。")
                                pending = decoder.unconsumed_tail
                        else:
                            chunks.extend(chunk)
                            if len(chunks) > limit:
                                raise HTTPException(413, "远端结构超过本地文件大小限制。")
                        if await request.is_disconnected():
                            raise HTTPException(499, "导入请求已断开，未保存文件。")
                    if decoder and not decoder.eof:
                        raise HTTPException(502, "gzip 传输未完整结束，未保存文件。")
                    if declared is not None and wire_size != int(declared):
                        raise HTTPException(502, "下载响应未收到完整文件，未保存文件。")
                    return bytes(chunks), _header(response.headers.get("etag")), _header(response.headers.get("last-modified"))
    except (TimeoutError, httpx.TimeoutException) as exc:
        raise HTTPException(504, "RCSB 下载超时，未保存文件；可用同一请求 ID 重试。") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, "无法完整读取 RCSB 文件，未保存文件；请检查网络后重试。") from exc


def add_import_routes(api, store, get_project):
    @api.post("/api/projects/{project_id}/samples/1crn")
    def import_tutorial_sample(project_id: str, request: Request):
        get_project(project_id)
        # The documented fixture is a fixed archival snapshot. Its retrieval
        # date belongs to the archive, not the date the user starts the guide.
        canonical = canonical_pdb_id("1CRN")
        digest = "23787562c427d7c1abe5420e86d5f1d0a6c7007dec1e8ce85645a6d69c32e8ba"
        request_id = str(uuid5(NAMESPACE_URL, f"structuralab:sample:{project_id}:{digest}"))
        try:
            existing = imported_request(store, project_id, request_id, canonical)
            if existing:
                if existing["sha256"] != digest:
                    raise HTTPException(409, "已有样例的校验值与本版 1CRN 不符。")
                return JSONResponse(existing, status_code=200)
            content = Path(__file__).with_name("samples").joinpath("1CRN.cif").read_bytes()
            if hashlib.sha256(content).hexdigest() != digest:
                raise HTTPException(503, "本地 1CRN 样例校验失败，请重新安装正式包。")
            if len(content) > request.app.state.max_upload_bytes:
                raise HTTPException(413, "样例超过当前文件大小限制。")
            name, fmt, validation, entry = validate_import(store, content, canonical)
            source = dict(provider="rcsb_pdb", requested_id="1CRN", canonical_id=canonical,
                          entry_id=entry, url="https://files.rcsb.org/download/1CRN.cif",
                          retrieved_at="2026-11-13", etag=None, last_modified=None)
            record, created = publish_file(store, project_id=project_id, name=name, content=content,
                                          fmt=fmt, validation=validation, source_type="experimental",
                                          import_source=source, request_id=request_id)
            return JSONResponse(record, status_code=201 if created else 200)
        except OSError as exc:
            raise HTTPException(503, "本地样例或存储不可用，请检查安装与项目目录后重试。") from exc
        except (ImportConflict, IntegrityError) as exc:
            raise HTTPException(409, str(exc)) from exc

    @api.post("/api/files/import-pdb")
    async def import_pdb(payload: PdbImport, request: Request):
        get_project(payload.project_id)
        canonical = canonical_pdb_id(payload.pdb_id)
        try:
            existing = await run_in_threadpool(imported_request, store, payload.project_id, payload.request_id, canonical)
            if existing is not None:
                return JSONResponse(existing, status_code=200)
        except (ImportConflict, IntegrityError) as exc:
            raise HTTPException(409, str(exc)) from exc
        limiter = request.app.state.pdb_import_limiter
        try:
            limiter.acquire_nowait()
        except anyio.WouldBlock as exc:
            raise HTTPException(429, "本地已有两个导入正在进行，请稍后重试。") from exc
        try:
            url = f"https://files.rcsb.org/download/{canonical}.cif"
            content, etag, modified = await download_coordinates(request, url, request.app.state.max_upload_bytes)
            retrieved = now()
            try:
                name, fmt, validation, entry = await run_in_threadpool(validate_import, store, content, canonical)
            except (ValueError, RuntimeError) as exc:
                raise HTTPException(422, f"RCSB 坐标校验失败：{exc}") from exc
            if await request.is_disconnected():
                raise HTTPException(499, "导入请求已断开，未保存文件。")
            source = {"provider": "rcsb_pdb", "requested_id": payload.pdb_id, "canonical_id": canonical,
                      "entry_id": entry, "url": url, "retrieved_at": retrieved,
                      "sha256": hashlib.sha256(content).hexdigest(), "size": len(content), "etag": etag, "last_modified": modified}
            try:
                record, created = await run_in_threadpool(publish_file, store, project_id=payload.project_id, name=name,
                    content=content, fmt=fmt, validation=validation, import_source=source, request_id=payload.request_id)
            except (ImportConflict, IntegrityError) as exc:
                raise HTTPException(409, str(exc)) from exc
            return JSONResponse(record, status_code=201 if created else 200)
        finally:
            limiter.release()
