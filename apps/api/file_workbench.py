"""Read-only, exact-version project ledger and bounded software intake audit."""
from __future__ import annotations

import json
import math
from threading import BoundedSemaphore
from typing import Annotated
from uuid import UUID

from fastapi import HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from .analysis import IntegrityError, parse_file

SCHEMA = "structuralab/file-ledger/v1"
PAGE_SIZE = 60
QC_COUNT = 12
QC_FILE_BYTES = 8 * 1024 * 1024
QC_TOTAL_BYTES = 24 * 1024 * 1024
QC_CHAIN_ROWS = 200
FileKey = Annotated[str, Field(min_length=36, max_length=36)]

# Archive tool options by public schema only: no local paths, command strings,
# raw sequences, coordinates, full reports, or unrecognized third-party fields.
OPTIONS = {
    "structure_summary": set(), "residue_mapping": set(), "sequence_summary": set(),
    "usalign_pairwise": {"mobile_model_id","mobile_auth_asym_id","reference_model_id","reference_auth_asym_id",
                         "atom_selection","alignment_mode","altloc_policy"},
    "atom_distance": {"model_id","atom_a_index","atom_b_index"},
    "mafft_msa": {"strategy","sequence_type","threads","preserve_case"},
    "structure_prepare": {"model_ids","chain_keys","component_kinds","comp_ids","altloc_policy","altloc_label"},
}


def _safe_option(value):
    if value is None or type(value) in (bool, int):
        return True
    if type(value) is float:
        return math.isfinite(value)
    if type(value) is str:
        return len(value) <= 200 and not any(ord(c) < 32 for c in value) and not (
            value.startswith(("/", "\\", "file:")) or len(value) > 2 and value[1:3] in (":/", ":\\"))
    if type(value) is list and len(value) <= 200:
        return all(type(item) is not list and _safe_option(item) for item in value)
    return False


def _parameters(tool_id, text):
    try:
        obj = json.loads(text)
    except (TypeError, ValueError, RecursionError):
        return {}
    return {k: obj[k] for k in sorted(OPTIONS.get(tool_id, ()))
            if isinstance(obj,dict) and k in obj and _safe_option(obj[k])}


def register_file_workbench(api, store, get_project):
    qc_slot = BoundedSemaphore(1)

    @api.get("/api/projects/{project_id}/files/{file_id}/ledger")
    def ledger(project_id: str, file_id: str, offset: int = Query(0, ge=0, le=100000)):
        get_project(project_id)
        with store.connect() as db:
            db.execute("BEGIN")
            found = db.execute("SELECT id,project_id,name,version,format,sha256,size,source_type,created_at FROM files WHERE project_id=? AND id=?",
                               (project_id,file_id)).fetchone()
            if found is None:
                raise HTTPException(404,"当前项目中未找到此文件版本。")
            file = dict(found)
            candidates = db.execute("""
                SELECT 'task' AS kind, t.id, t.created_at
                  FROM tasks t WHERE t.project_id=? AND
                  (EXISTS (SELECT 1 FROM task_inputs i WHERE i.task_id=t.id AND i.file_id=? AND i.sha256=?)
                   OR (t.file_id=? AND t.input_sha256=? AND NOT EXISTS (SELECT 1 FROM task_inputs i WHERE i.task_id=t.id)))
                UNION ALL
                SELECT 'view' AS kind, v.id, v.created_at FROM view_exports v
                  WHERE v.project_id=? AND v.source_file_id=?
                    AND CASE WHEN json_valid(v.state) THEN json_extract(v.state,'$.source.original_sha256') END = ?
                UNION ALL
                SELECT l.kind, l.id, l.created_at FROM lab_records l
                  WHERE l.project_id=? AND CASE WHEN json_valid(l.descriptor) THEN
                    (l.kind='comparison' AND EXISTS (
                       SELECT 1 FROM json_each(l.descriptor,'$.binding.sources') AS src
                        WHERE json_extract(src.value,'$.file_id')=? AND json_extract(src.value,'$.sha256')=?))
                    OR (l.kind='plate' AND EXISTS (
                       SELECT 1 FROM json_each(l.descriptor,'$.panels') AS panel
                        WHERE json_extract(panel.value,'$.source_file_id')=? AND json_extract(panel.value,'$.original_sha256')=?))
                  ELSE 0 END
                ORDER BY created_at DESC, kind, id
                LIMIT ? OFFSET ?
            """,(project_id,file_id,file["sha256"],file_id,file["sha256"],project_id,file_id,file["sha256"],project_id,file_id,file["sha256"],file_id,file["sha256"],PAGE_SIZE+1,offset)).fetchall()
            items=[]
            for item in candidates[:PAGE_SIZE]:
                if item["kind"]=="task":
                    task=dict(db.execute("SELECT id,tool_id,tool_version,status,created_at,finished_at,parameters FROM tasks WHERE id=?",
                                         (item["id"],)).fetchone())
                    task["kind"]="task"
                    raw=task["parameters"]
                    task["parameters"]=_parameters(task["tool_id"],raw)
                    try:
                        task["parameters_complete"]=task["parameters"]==json.loads(raw)
                    except (ValueError,TypeError,RecursionError):
                        task["parameters_complete"]=False
                    task["inputs"]=[dict(line) for line in db.execute("""SELECT i.role,i.file_id,i.sha256, f.name,f.version,f.format
                        FROM task_inputs i JOIN files f ON f.id=i.file_id AND f.sha256=i.sha256
                        WHERE i.task_id=? AND f.project_id=? ORDER BY i.role,i.file_id""",(item["id"],project_id))]
                    if not task["inputs"]:
                        task["inputs"]=[{"role":"primary", "file_id":file_id,
                                         **{k:file[k] for k in ("name","sha256","format","version")}}]
                    task["results"]=[dict(line) for line in db.execute("""SELECT id,name,size,sha256,media_type FROM results
                        WHERE task_id=? ORDER BY name,id""",(item["id"],))]
                    items.append(task)
                elif item["kind"]=="view":
                    view=dict(db.execute("""SELECT id,title,source_kind,source_result_id,created_at,capture_id FROM view_exports
                        WHERE id=?""",(item["id"],)).fetchone())
                    view["kind"]="view"
                    view["artifacts"]=[dict(line) for line in db.execute("""SELECT name,size,sha256,media_type FROM view_export_artifacts
                        WHERE view_export_id=? ORDER BY name""",(item["id"],))]
                    items.append(view)
                else:
                    record=dict(db.execute("""SELECT kind,id,title,created_at,task_id,descriptor_sha256
                        FROM lab_records WHERE project_id=? AND id=?""",(project_id,item["id"])).fetchone())
                    items.append(record)
            origin=db.execute("""SELECT provider,provider_id, retrieved_at FROM (
                 SELECT provider,canonical_id AS provider_id,retrieved_at FROM file_import_sources WHERE file_id=? AND project_id=?
                )""",(file_id,project_id)).fetchone()
        return {"format":SCHEMA,"artifact_scope":"registered_metadata_only","file":file,"origin":dict(origin) if origin else None,
                "entries":items,"next_offset":offset+PAGE_SIZE if len(candidates)>PAGE_SIZE else None}

    @api.post("/api/projects/{project_id}/intake-qc")
    def inspect_uploads(project_id: str, body: BatchRequest):
        get_project(project_id)
        file_ids=body.file_ids
        if any(not _canonical(x) for x in file_ids) or len(set(file_ids))!=len(file_ids):
            raise HTTPException(422,"请选择互不重复的有效文件版本。")
        with store.connect() as db:
            marks=",".join(["?"]*len(file_ids))
            selected={r["id"]:dict(r) for r in db.execute(
                f"SELECT id,project_id,name,version,format,sha256,size,source_type FROM files WHERE project_id=? AND id IN ({marks})",
                (project_id,*file_ids))}
        if selected.keys()!=set(file_ids):
            raise HTTPException(404,"所选文件中有不属于当前项目的版本。")
        if not qc_slot.acquire(blocking=False):
            raise HTTPException(503,"正在进行一批体检，请稍后再试。")
        rows=[]; admitted=0
        try:
            for key in file_ids:
                source=selected[key]
                row={"file":source}
                if source["format"] not in ("pdb","cif"):
                    row.update(status="unsupported_format",message="批量结构体检只接受 PDB 或 mmCIF。")
                elif not 0 < source["size"] <= QC_FILE_BYTES or admitted+source["size"] > QC_TOTAL_BYTES:
                    row.update(status="budget_exceeded",message="本次体检大小超限。请减少选择数量，或用单文件结构报告。")
                else:
                    admitted+=source["size"]
                    try:
                        summary=_inspect_structure(store,source)
                        row.update(status="parsed",**summary)
                    except IntegrityError:
                        row.update(status="integrity_error",message="文件缺失或已偏离原始 SHA-256。")
                    except (TypeError, ValueError, KeyError, RuntimeError, OSError):
                        row.update(status="parse_error",message="解析未完成。原文件未改动；请检查格式和坐标内容。")
                rows.append(row)
        finally:
            qc_slot.release()
        return {"format":"structuralab/intake-qc/v1","rows":rows,"scope":"metadata_and_parse_only",
                "limits":{"files":QC_COUNT,"per_file_bytes":QC_FILE_BYTES,"per_batch_bytes":QC_TOTAL_BYTES,"chain_preview":QC_CHAIN_ROWS}}


class BatchRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    file_ids: list[FileKey]=Field(min_length=1,max_length=QC_COUNT)


def _canonical(value):
    try:
        return str(UUID(value))==value
    except ValueError:
        return False


def _inspect_structure(store,source):
    parsed=parse_file(store,source)
    if parsed["input_sha256"]!=source["sha256"]:
        raise IntegrityError("Parser input identity mismatch")
    summary=parsed["summary"]
    chains=parsed["chains"]
    info=[{k:chain[k] for k in ("key","model_id","auth_asym_id","label_asym_ids","residue_count","atom_count")}
          for chain in chains[:QC_CHAIN_ROWS]]
    declared=parsed["missing_residues"]
    return {"model_count":summary["model_count"],"chain_records_total":len(chains),"atom_record_count":summary["atom_count"],
            "source_declared_missing_rows":len(declared) if declared else None,
            "chain_preview_truncated":len(chains)>QC_CHAIN_ROWS,"chains":info,
            "parser_version":parsed["parser_version"]}

