"""Durable local registry and one cooperative worker. Queued tasks recover;
abandoned running tasks become interrupted. Parser calls are not preempted.
"""
from __future__ import annotations

import csv
import hashlib
import importlib.metadata
import io
import json
import math
import os
import platform
import threading
import tempfile
from pathlib import Path
from uuid import uuid4

from .analysis import parse_file, verified_bytes
from .store import now
from .registry import APP_VERSION, FORMATS, TOOL_VERSIONS, normalized_parameters, tool_definitions
from . import registry

TERMINAL = {"completed", "failed", "cancelled", "interrupted"}
MAPPING_COLUMNS = ["model_id", "auth_asym_id", "label_asym_id", "auth_seq_id", "label_seq_id", "insertion_code", "comp_id", "kind", "observed_sequence_index"]


def artifact_format(name: str) -> str:
    extension = Path(name).suffix.lower().lstrip(".")
    return "cif" if extension == "mmcif" else extension or "bin"


def artifact_media_type(name: str) -> str:
    return {"json": "application/json", "csv": "text/csv", "txt": "text/plain", "fasta": "text/plain", "pdb": "chemical/x-pdb", "cif": "chemical/x-mmcif"}.get(artifact_format(name), "application/octet-stream")


def runtime_versions() -> dict:
    return {"python": platform.python_version(), "gemmi": importlib.metadata.version("gemmi"), "biopython": importlib.metadata.version("biopython"), "structuralab": APP_VERSION}


def log(connection, task_id: str, message: str, level="info"):
    connection.execute("INSERT INTO task_logs(task_id,timestamp,level,message) VALUES (?,?,?,?)", (task_id, now(), level, message))


def task_record(store, task_id: str) -> dict | None:
    with store.connect() as connection:
        connection.execute("BEGIN")
        row = connection.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row is None:
            return None
        task = dict(row)
        task["parameters"] = json.loads(task["parameters"])
        task["inputs"] = [dict(item) for item in connection.execute("SELECT task_inputs.role,task_inputs.file_id,task_inputs.sha256,files.name,files.format,files.version FROM task_inputs JOIN files ON files.id=task_inputs.file_id WHERE task_id=? ORDER BY CASE role WHEN 'primary' THEN 0 WHEN 'mobile' THEN 0 ELSE 1 END", (task_id,))]
        if not task["inputs"]:
            source = connection.execute("SELECT id AS file_id,name,format,version FROM files WHERE id=?", (task["file_id"],)).fetchone()
            if source:
                task["inputs"] = [{"role": "primary", "sha256": task["input_sha256"], **dict(source)}]
        task["reference_file_id"] = next((item["file_id"] for item in task["inputs"] if item["role"] == "reference"), None)
        task["logs"] = [dict(item) for item in connection.execute("SELECT timestamp,level,message FROM task_logs WHERE task_id=? ORDER BY id", (task_id,))]
        task["results"] = [{**dict(item), "media_type": item["media_type"] or artifact_media_type(item["name"]), "format": artifact_format(item["name"]), "download_url": f"/api/results/{item['id']}/download", "raw_url": f"/api/results/{item['id']}/raw"} for item in connection.execute("SELECT id,name,size,sha256,kind,media_type FROM results WHERE task_id=? ORDER BY created_at,id", (task_id,))]
        from .reuse import reuse_details
        reuse = reuse_details(store, task_id)
        if reuse is not None:
            task["reuse"] = reuse
        return task


class TaskWorker:
    def __init__(self, store):
        self.store = store
        self.stop_event = threading.Event()
        self.wake_event = threading.Event()
        self.thread = None
        self.last_error = None

    @property
    def status(self):
        if self.thread is None:
            return "disabled"
        return "running" if self.thread.is_alive() and not self.stop_event.is_set() else "stopped"

    def recover(self):
        with self.store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            abandoned = connection.execute("SELECT id FROM tasks WHERE status IN ('running','cancelling')").fetchall()
            for row in abandoned:
                connection.execute("UPDATE tasks SET status='interrupted',finished_at=?,error=? WHERE id=?", (now(), "上次进程在任务完成前停止；请重新提交任务。", row["id"]))
                log(connection, row["id"], "服务重启：未完成的运行任务已标记 interrupted。", "warning")
            for task in connection.execute("SELECT id,tool_id,tool_version FROM tasks WHERE status='queued'").fetchall():
                if TOOL_VERSIONS.get(task["tool_id"]) != task["tool_version"]:
                    message = "注册工具版本与提交时不同；任务未执行，请按当前版本重新提交。"
                    connection.execute("UPDATE tasks SET status='interrupted',finished_at=?,error=? WHERE id=?", (now(), message, task["id"]))
                    log(connection, task["id"], message, "warning")

    def start(self):
        self.recover()
        self.thread = threading.Thread(target=self._loop, name="StructuraLab-worker", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.wake_event.set()
        if self.thread is not None:
            self.thread.join(timeout=3)
        with self.store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            active = connection.execute("SELECT id FROM tasks WHERE status IN ('running','cancelling')").fetchall()
            for row in active:
                connection.execute("UPDATE tasks SET status='interrupted',finished_at=?,error=? WHERE id=?", (now(), "服务停止，计算未发布；可重新提交任务。", row["id"]))
                log(connection, row["id"], "服务停止；未完成计算不会发布结果。", "warning")

    def _claim(self):
        with self.store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            task = connection.execute("SELECT * FROM tasks WHERE status='queued' ORDER BY created_at,id LIMIT 1").fetchone()
            if task is None:
                return None
            started = now()
            connection.execute("UPDATE tasks SET status='running',started_at=? WHERE id=? AND status='queued'", (started, task["id"]))
            log(connection, task["id"], "Worker 已领取任务；开始校验原始文件 SHA-256。")
            return {**dict(task), "status": "running", "started_at": started, "parameters": json.loads(task["parameters"])}

    def _checkpoint(self, task_id):
        with self.store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None or row["status"] in TERMINAL:
                return False
            if row["status"] == "cancelling":
                connection.execute("UPDATE tasks SET status='cancelled',finished_at=? WHERE id=?", (now(), task_id))
                log(connection, task_id, "已在计算阶段之间取消，未发布结果。")
                return False
            if self.stop_event.is_set():
                connection.execute("UPDATE tasks SET status='interrupted',finished_at=?,error=? WHERE id=?", (now(), "服务停止，计算未发布。", task_id))
                log(connection, task_id, "服务停止；计算已在检查点中断。", "warning")
                return False
            return row["status"] == "running"

    def _cancel_requested(self, task_id):
        if self.stop_event.is_set():
            return True
        with self.store.connect() as connection:
            row = connection.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()
        return row is None or row["status"] != "running"

    def _input_records(self, task):
        with self.store.connect() as connection:
            rows = connection.execute("SELECT files.*,task_inputs.role,task_inputs.sha256 AS expected_sha256 FROM task_inputs JOIN files ON files.id=task_inputs.file_id WHERE task_id=? ORDER BY CASE role WHEN 'primary' THEN 0 WHEN 'mobile' THEN 0 ELSE 1 END", (task["id"],)).fetchall()
            if not rows and task["tool_id"] != "usalign_pairwise":
                source = connection.execute("SELECT * FROM files WHERE id=?", (task["file_id"],)).fetchone()
                if source:
                    rows = [{**dict(source), "role": "primary", "expected_sha256": task["input_sha256"]}]
        records = [self.store.file_record(row) for row in rows]
        roles = [record["role"] for record in records]
        if roles != (["mobile", "reference"] if task["tool_id"] == "usalign_pairwise" else ["primary"]):
            raise ValueError("任务输入记录缺失或角色不正确。")
        if records[0]["id"] != task["file_id"] or records[0]["expected_sha256"] != task["input_sha256"]:
            raise ValueError("任务主输入记录不一致。")
        for record in records:
            if record["sha256"] != record.pop("expected_sha256"):
                raise ValueError("任务输入 SHA-256 与文件记录不一致。")
            if record["project_id"] != task["project_id"] or record["format"] not in FORMATS[task["tool_id"]]:
                raise ValueError("任务输入项目或格式不符合注册定义。")
        return records

    def _execute(self, task):
        if TOOL_VERSIONS.get(task["tool_id"]) != task["tool_version"]:
            with self.store.connect() as connection:
                message = "注册工具版本与提交时不同；任务未执行，请重新提交。"
                connection.execute("UPDATE tasks SET status='interrupted',finished_at=?,error=? WHERE id=? AND status='running'", (now(), message, task["id"]))
                log(connection, task["id"], message, "warning")
            self._checkpoint(task["id"])
            return
        task["parameters"] = normalized_parameters(task["tool_id"], task["parameters"])
        records = self._input_records(task)
        parsed_inputs = {}
        input_content = None
        for record in records:
            if task["tool_id"] == "mafft_msa":
                from engines.msa.mafft import validate_input
                input_content = verified_bytes(self.store, record)
                validate_input(input_content, task["parameters"])
                # The structure/sequence-summary parser uppercases letters;
                # this tool validates and consumes the original bytes instead.
                parsed_inputs[record["role"]] = {"parser_version": None}
            elif task["tool_id"] == "structure_prepare":
                from engines.preparation.prepare import validate_input
                input_content = verified_bytes(self.store, record)
                validate_input(input_content, record["format"], task["parameters"])
                parsed_inputs[record["role"]] = {"parser_version": None}
            elif task["tool_id"] == "atom_distance":
                from engines.geometry.distance import validate_input
                input_content = verified_bytes(self.store, record)
                validate_input(input_content, record["format"], task["parameters"])
                parsed_inputs[record["role"]] = {"parser_version": None}
            else:
                parsed_inputs[record["role"]] = parse_file(self.store, record)
            if not self._checkpoint(task["id"]):
                return
            with self.store.connect() as connection:
                log(connection, task["id"], f"{record['role']} 输入 SHA-256 校验与解析完成。")
        primary = records[0]
        parsed = parsed_inputs[primary["role"]]
        inputs = [{"role": record["role"], "file_id": record["id"], **{key: record[key] for key in ("id", "project_id", "name", "format", "size", "sha256", "version", "source_type")},
                   **({"import_source": record["import_source"]} if record.get("import_source") is not None else {})} for record in records]
        provenance = {"schema_version": "1", "task_id": task["id"], "tool_id": task["tool_id"], "tool_version": task["tool_version"],
                      "input": inputs[0], "inputs": inputs, "parameters": task["parameters"], "created_at": task["created_at"], "started_at": task["started_at"],
                      "runtime_versions": runtime_versions(), "parser_version": parsed.get("parser_version", "not-reported"),
                      "parser_versions": {role: value.get("parser_version", "not-reported") for role, value in parsed_inputs.items()},
                      "method": ("FASTA record parsing and sequence length counting; no alignment or functional inference." if task["tool_id"] == "sequence_summary" else "Source coordinate records; no biological assembly expansion; all source models and alternate locations included."),
                      "limitations": ["结构统计不等于结构质量、活性或功能验证。", "观测序列序号不等于全长序列或 MSA 位置。"]}
        from .reuse import reuse_details
        reuse = reuse_details(self.store, task["id"])
        if reuse is not None:
            provenance["reuse"] = reuse
        if task["tool_id"] == "usalign_pairwise":
            status = registry.alignment_status()
            if not status["available"]:
                raise RuntimeError(status.get("reason") or "US-align 不可用。")
            from engines.alignment.usalign import align_structures
            with self.store.connect() as connection:
                log(connection, task["id"], "开始 US-align 蛋白质单链 Cα 刚体比对；外部进程受超时与取消控制。")
            with tempfile.TemporaryDirectory(prefix="usalign-", dir=self.store.scratch) as work_dir:
                output = align_structures(parsed_inputs["mobile"], parsed_inputs["reference"], task["parameters"], Path(work_dir), cancelled=lambda: self._cancel_requested(task["id"]))
            if not self._checkpoint(task["id"]):
                return
            expected_artifacts = {"alignment.json", "residue_pairs.csv", "usalign_stdout.txt", "transform.json", "overlay.cif"}
            engine_artifacts = output["artifacts"]
            if len(engine_artifacts) != len(expected_artifacts) or {item["name"] for item in engine_artifacts} != expected_artifacts:
                raise ValueError("US-align 未返回完整的报告、编号映射、标准输出、矩阵和叠合文件。")
            if any(not isinstance(item["content"], bytes) or not isinstance(item.get("media_type"), str) for item in engine_artifacts):
                raise ValueError("US-align 结果内容或媒体类型不符合注册定义。")
            report = output["report"]
            provenance.update(method=report["method"], tool=report["tool"], execution=report.get("execution"), selection_policy=report.get("selection_policy"), limitations=report.get("limitations", []))
            artifacts = [{**artifact, "kind": "result"} for artifact in engine_artifacts]
        elif task["tool_id"] == "mafft_msa":
            status = registry.mafft_status()
            if not status["available"]:
                raise RuntimeError(status.get("reason") or "MAFFT 不可用。")
            from engines.msa.mafft import align_fasta
            with self.store.connect() as connection:
                log(connection, task["id"], "开始 MAFFT 多序列比对（请求 FFT-NS-2、单线程）；保留字符大小写、源记录顺序与重复 ID，实际策略见结果。")
            with tempfile.TemporaryDirectory(prefix="mafft-", dir=self.store.scratch) as work_dir:
                output = align_fasta(input_content, task["parameters"], Path(work_dir), cancelled=lambda: self._cancel_requested(task["id"]))
            if not self._checkpoint(task["id"]):
                return
            expected_artifacts = {"msa.json": "application/json", "alignment.fasta": "text/plain", "position_mapping.csv": "text/csv", "sequence_metadata.csv": "text/csv", "mafft_stderr.txt": "text/plain"}
            engine_artifacts = output["artifacts"]
            if len(engine_artifacts) != len(expected_artifacts) or {item["name"] for item in engine_artifacts} != set(expected_artifacts):
                raise ValueError("MAFFT 未返回完整的报告、比对序列、位置映射、源记录元信息和运行日志。")
            if any(not isinstance(item["content"], bytes) or item.get("media_type") != expected_artifacts[item["name"]] for item in engine_artifacts):
                raise ValueError("MAFFT 结果内容或媒体类型不符合注册定义。")
            report = output["report"]
            source = report["input"]
            if source.get("sha256") != primary["sha256"] or source.get("file_id", primary["id"]) != primary["id"]:
                raise ValueError("MAFFT 报告的原始输入 SHA-256 或文件 ID 与任务不一致。")
            if report.get("parameters") != task["parameters"]:
                raise ValueError("MAFFT 报告参数与任务的规范参数不一致。")
            report = {**report, "input": {**source, "file_id": primary["id"]}}
            encoded = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
            artifacts = [{**artifact, "kind": "result", "content": encoded if artifact["name"] == "msa.json" else artifact["content"]} for artifact in engine_artifacts]
            provenance.update(method=report["method"], tool=report["tool"], execution=report["execution"], policy=report["policy"], limitations=report.get("limitations", []))
        elif task["tool_id"] == "structure_prepare":
            status = registry.preparation_status()
            if not status["available"]:
                raise RuntimeError(status.get("reason") or "结构准备引擎不可用。")
            from engines.preparation.prepare import prepare_structure
            with self.store.connect() as connection:
                log(connection, task["id"], "开始保留源坐标的结构准备；按显式筛选条件生成独立 mmCIF，不添加或修复原子。")
            with tempfile.TemporaryDirectory(prefix="preparation-", dir=self.store.scratch) as work_dir:
                output = prepare_structure(input_content, primary["format"], task["parameters"], Path(work_dir), cancelled=lambda: self._cancel_requested(task["id"]))
            if not self._checkpoint(task["id"]):
                return
            expected_artifacts = {"prepared.cif": "chemical/x-mmcif", "preparation.json": "application/json", "atom_changes.csv": "text/csv"}
            engine_artifacts = output["artifacts"]
            if len(engine_artifacts) != len(expected_artifacts) or {item["name"] for item in engine_artifacts} != set(expected_artifacts):
                raise ValueError("结构准备未返回完整的 mmCIF、报告和逐原子修改清单。")
            if any(not isinstance(item["content"], bytes) or item.get("media_type") != expected_artifacts[item["name"]] or len(item["content"]) > 100000000 for item in engine_artifacts):
                raise ValueError("结构准备结果内容、媒体类型或大小不符合注册定义。")
            report = output["report"]
            source = report["input"]
            if source.get("sha256") != primary["sha256"] or source.get("file_id", primary["id"]) != primary["id"] or source.get("format") != primary["format"]:
                raise ValueError("结构准备报告的原始输入记录与任务不一致。")
            if report.get("parameters") != task["parameters"] or report["tool"].get("version") != task["tool_version"]:
                raise ValueError("结构准备报告的参数或工具版本与任务不一致。")
            prepared_bytes = next(item["content"] for item in engine_artifacts if item["name"] == "prepared.cif")
            claimed_output = report.get("output")
            if not isinstance(claimed_output, dict) or claimed_output.get("format") != "cif" or claimed_output.get("sha256") != hashlib.sha256(prepared_bytes).hexdigest() or type(claimed_output.get("atom_count")) is not int or claimed_output["atom_count"] <= 0 or claimed_output["atom_count"] != report["metrics"]["output_atoms"]:
                raise ValueError("结构准备报告的输出 SHA-256、格式或原子数量缺失或与产物记录不一致。")
            try:
                from gemmi import cif
                derived_count = len(cif.read_string(prepared_bytes.decode("utf-8"), check_level=2).sole_block().find_mmcif_category("_atom_site."))
            except (ValueError, RuntimeError) as exc:
                raise ValueError("结构准备的 prepared.cif 不能作为有效 mmCIF 重新读取。") from exc
            if derived_count != claimed_output["atom_count"] or derived_count > 100000:
                raise ValueError("结构准备报告的输出原子数量与 prepared.cif 实际行数不一致或超过限制。")
            report = {**report, "input": {**source, "file_id": primary["id"]}}
            encoded = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
            if len(encoded) > 100000000:
                raise ValueError("结构准备报告超过结果大小限制。")
            artifacts = [{**artifact, "kind": "result", "content": encoded if artifact["name"] == "preparation.json" else artifact["content"]} for artifact in engine_artifacts]
            provenance.update(method=report.get("method", "Coordinate-preserving atom selection and derived mmCIF; no coordinate repair, added atoms or biological assembly expansion."),
                              tool=report["tool"], conformer_decisions=report["conformer_decisions"], annotations=report["annotations"],
                              warnings=report["warnings"], limitations=report["limitations"])
        elif task["tool_id"] == "atom_distance":
            status = registry.distance_status()
            if not status["available"]:
                raise RuntimeError(status.get("reason") or "测距引擎不可用。")
            from engines.geometry.distance import measure_distance
            with self.store.connect() as connection:
                log(connection, task["id"], "开始原始坐标两原子测距；精确核查源原子序号与同一模型，不应用叠合、对称或周期变换。")
            with tempfile.TemporaryDirectory(prefix="distance-", dir=self.store.scratch) as work_dir:
                output = measure_distance(input_content, primary["format"], task["parameters"], Path(work_dir), cancelled=lambda: self._cancel_requested(task["id"]))
            if not self._checkpoint(task["id"]):
                return
            expected_artifacts = {"distance.json": "application/json", "selected_atoms.csv": "text/csv"}
            engine_artifacts = output["artifacts"]
            if len(engine_artifacts) != len(expected_artifacts) or {item["name"] for item in engine_artifacts} != set(expected_artifacts):
                raise ValueError("测距引擎未返回完整 JSON 和逐原子 CSV。")
            if any(not isinstance(item["content"], bytes) or item.get("media_type") != expected_artifacts[item["name"]] or len(item["content"]) > 100000000 for item in engine_artifacts):
                raise ValueError("测距结果内容、媒体类型或大小不符合注册定义。")
            report = output["report"]
            source = report["input"]
            if source.get("sha256") != primary["sha256"] or source.get("file_id", primary["id"]) != primary["id"] or source.get("format") != primary["format"]:
                raise ValueError("测距报告的原始输入记录与任务不一致。")
            if report.get("parameters") != task["parameters"] or report["tool"].get("version") != task["tool_version"] or report["tool"].get("id") != "atom_distance":
                raise ValueError("测距报告的参数或工具版本与任务不一致。")
            for endpoint in ("a", "b"):
                atom = report["atom_" + endpoint]
                if atom.get("source_atom_index") != task["parameters"]["atom_" + endpoint + "_index"] or atom.get("model_id") != task["parameters"]["model_id"]:
                    raise ValueError("测距报告的源原子或模型与任务参数不一致。")
            distance = report.get("distance_angstrom")
            recomputed = math.dist([report["atom_a"][axis] for axis in "xyz"], [report["atom_b"][axis] for axis in "xyz"])
            if type(distance) not in (int, float) or not math.isfinite(distance) or distance < 0 or distance != recomputed:
                raise ValueError("测距报告与所保存原子坐标的距离不一致。")
            report = {**report, "task_id": task["id"], "input": {**source, "file_id": primary["id"]}}
            encoded = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
            artifacts = [{**artifact, "kind": "result", "content": encoded if artifact["name"] == "distance.json" else artifact["content"]} for artifact in engine_artifacts]
            provenance.update(method=report["method"], tool=report["tool"], parser_version=report["parser_version"],
                              parser_versions={"primary": report["parser_version"]}, warnings=report["warnings"], limitations=report["limitations"],
                              selection={"source_index_basis": report["source_index_basis"], "atom_a": report["atom_a"], "atom_b": report["atom_b"]},
                              distance_angstrom=distance)
        elif task["tool_id"] == "residue_mapping":
            from engines.structure.mapping import residue_mapping
            buffer = io.StringIO(newline="")
            writer = csv.DictWriter(buffer, fieldnames=MAPPING_COLUMNS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(residue_mapping(parsed))
            artifacts = [{"name": "residue_mapping.csv", "content": buffer.getvalue().encode("utf-8-sig"), "kind": "result", "media_type": "text/csv"}]
        else:
            # Keep the first three tools' JSON envelope compatible with v0.2.
            artifacts = [{"name": f"{task['tool_id']}.json", "content": b"", "kind": "result", "media_type": "application/json"}]
        finish_time = now()
        provenance["finished_at"] = finish_time
        if task["tool_id"] in {"structure_summary", "sequence_summary"}:
            artifacts[0]["content"] = json.dumps({**parsed, "provenance": provenance}, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
        provenance["artifacts"] = [{"name": item["name"], "sha256": hashlib.sha256(item["content"]).hexdigest(), "size": len(item["content"]), "media_type": item["media_type"]} for item in artifacts]
        provenance["artifact"] = provenance["artifacts"][0]
        sidecar = json.dumps(provenance, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
        artifacts.append({"name": "provenance.json", "content": sidecar, "kind": "provenance", "media_type": "application/json"})
        self._publish(task, artifacts, finish_time)

    def _publish(self, task, artifacts, finish_time):
        created = []
        try:
            with self.store.connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                state = connection.execute("SELECT status FROM tasks WHERE id=?", (task["id"],)).fetchone()
                if self.stop_event.is_set() or state is None or state["status"] != "running":
                    return
                for artifact in artifacts:
                    name, content, kind = artifact["name"], artifact["content"], artifact["kind"]
                    result_id = str(uuid4())
                    path = self.store.result_path(result_id)
                    with path.open("xb") as stream:
                        created.append(path)
                        stream.write(content)
                        stream.flush()
                        os.fsync(stream.fileno())
                    connection.execute("INSERT INTO results(id,task_id,name,size,sha256,kind,created_at,media_type) VALUES (?,?,?,?,?,?,?,?)", (result_id, task["id"], name, len(content), hashlib.sha256(content).hexdigest(), kind, finish_time, artifact["media_type"]))
                connection.execute("UPDATE tasks SET status='completed',finished_at=?,error=NULL WHERE id=?", (finish_time, task["id"]))
                log(connection, task["id"], "任务完成：结果与 provenance 已独立保存，并记录 SHA-256。")
        except BaseException:
            for path in created:
                path.unlink(missing_ok=True)
            raise
        finally:
            self._checkpoint(task["id"])

    def _fail(self, task_id, error):
        if not self._checkpoint(task_id):
            return
        message = f"{type(error).__name__}: {error}"
        with self.store.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            state = connection.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()
            if state and state["status"] == "running":
                connection.execute("UPDATE tasks SET status='failed',finished_at=?,error=? WHERE id=?", (now(), message[:2000], task_id))
                log(connection, task_id, message[:2000], "error")
        self._checkpoint(task_id)

    def _loop(self):
        while not self.stop_event.is_set():
            try:
                task = self._claim()
                self.last_error = None
                if task:
                    try:
                        if self._checkpoint(task["id"]):
                            self._execute(task)
                    except Exception as exc:
                        self._fail(task["id"], exc)
                else:
                    self.wake_event.wait(0.25)
                    self.wake_event.clear()
            except Exception as exc:
                self.last_error = str(exc)
                self.stop_event.wait(0.5)
