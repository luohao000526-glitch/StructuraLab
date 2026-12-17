"""One publication boundary for uploads and verified remote originals."""
from __future__ import annotations

import hashlib
import json
import os
from uuid import uuid4

from .analysis import verified_bytes
from .store import now


class ImportConflict(ValueError):
    pass


def imported_request(store, project_id: str, request_id: str, canonical_id: str):
    with store.connect() as connection:
        row = connection.execute("SELECT files.*,file_import_sources.canonical_id AS request_canonical_id FROM file_import_sources JOIN files ON files.id=file_import_sources.file_id WHERE file_import_sources.project_id=? AND request_id=?", (project_id, request_id)).fetchone()
    if row is None:
        return None
    record = dict(row)
    if record.pop("request_canonical_id") != canonical_id:
        raise ImportConflict("此请求 ID 已用于另一个 PDB 条目，请为新导入创建新的请求 ID。")
    record = store.file_record(record)
    verified_bytes(store, record)
    return record


def publish_file(store, *, project_id, name, content, fmt, validation, source_type="unknown", import_source=None, request_id=None):
    record = {"id": str(uuid4()), "project_id": project_id, "name": name, "format": fmt,
              "size": len(content), "sha256": hashlib.sha256(content).hexdigest(), "created_at": now(),
              "source_type": source_type, "validation": json.dumps(validation, ensure_ascii=False)}
    path = store.path(record["id"])
    created = False
    try:
        with store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if import_source is not None:
                # Recheck inside the version-allocation transaction: simultaneous
                # retries may both have downloaded before one publishes.
                existing = imported_request(store, project_id, request_id, import_source["canonical_id"])
                if existing is not None:
                    return existing, False
            record["version"] = connection.execute("SELECT COALESCE(MAX(version),0)+1 FROM files WHERE project_id=? AND name=?", (project_id, name)).fetchone()[0]
            with path.open("xb") as stream:
                created = True
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            connection.execute("INSERT INTO files (id,project_id,name,format,size,sha256,created_at,version,source_type,validation) VALUES (:id,:project_id,:name,:format,:size,:sha256,:created_at,:version,:source_type,:validation)", record)
            if import_source is not None:
                source = {**import_source, "file_id": record["id"], "project_id": project_id, "request_id": request_id,
                          "sha256": record["sha256"], "size": record["size"]}
                connection.execute("INSERT INTO file_import_sources(file_id,project_id,request_id,provider,requested_id,canonical_id,entry_id,url,retrieved_at,sha256,size,etag,last_modified) VALUES (:file_id,:project_id,:request_id,:provider,:requested_id,:canonical_id,:entry_id,:url,:retrieved_at,:sha256,:size,:etag,:last_modified)", source)
    except BaseException:
        if created:
            path.unlink(missing_ok=True)
        raise
    return store.file_record(record), True
