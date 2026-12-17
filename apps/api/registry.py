"""Tool-specific schemas and versions; application releases do not relabel tools."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .release_info import BUILD as APP_VERSION
TOOL_VERSIONS = {"structure_summary": "0.2.0", "residue_mapping": "0.2.0", "sequence_summary": "0.2.0", "usalign_pairwise": "0.1.0", "mafft_msa": "0.1.0", "structure_prepare": "0.1.0", "atom_distance": "0.1.0"}
FORMATS = {"structure_summary": {"pdb", "cif"}, "residue_mapping": {"pdb", "cif"}, "sequence_summary": {"fasta"}, "usalign_pairwise": {"pdb", "cif"}, "mafft_msa": {"fasta"}, "structure_prepare": {"pdb", "cif"}, "atom_distance": {"pdb", "cif"}}


class DistanceParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    model_id: str = Field(min_length=1, max_length=200)
    atom_a_index: int = Field(ge=1, le=100000)
    atom_b_index: int = Field(ge=1, le=100000)

    @model_validator(mode="after")
    def different_records(self):
        if self.atom_a_index == self.atom_b_index:
            raise ValueError("请选择两个不同的源原子记录。")
        return self


class AlignmentParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mobile_model_id: str = Field(min_length=1, max_length=200)
    mobile_auth_asym_id: str = Field(max_length=200)
    reference_model_id: str = Field(min_length=1, max_length=200)
    reference_auth_asym_id: str = Field(max_length=200)
    atom_selection: Literal["CA"] = "CA"
    alignment_mode: Literal["rigid"] = "rigid"
    altloc_policy: Literal["highest_occupancy"] = "highest_occupancy"


class MafftParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sequence_type: Literal["protein", "dna", "rna"]
    strategy: Literal["fft-ns-2"] = "fft-ns-2"
    threads: int = Field(default=1, ge=1, le=1)
    preserve_case: Literal[True] = True

    @field_validator("preserve_case", mode="before")
    @classmethod
    def explicit_boolean(cls, value):
        # Literal[True] alone also accepts integer 1 in Pydantic.
        if type(value) is not bool:
            raise ValueError("preserve_case 必须为布尔值 true。")
        return value


class PreparationParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    model_ids: list[Annotated[str, Field(min_length=1, max_length=200)]] | None = Field(default=None, min_length=1, max_length=1000)
    chain_keys: list[Annotated[str, Field(min_length=1, max_length=2048)]] | None = Field(default=None, min_length=1, max_length=5000)
    component_kinds: list[Literal["polymer", "ligand", "metal", "water"]] = Field(default_factory=lambda: ["polymer", "ligand", "metal", "water"], min_length=1, max_length=4)
    comp_ids: list[Annotated[str, Field(min_length=1, max_length=200)]] | None = Field(default=None, min_length=1, max_length=2000)
    altloc_policy: Literal["all", "highest_occupancy", "label"] = "all"
    altloc_label: str | None = Field(default=None, min_length=1, max_length=200)

    @field_validator("model_ids", "chain_keys", "component_kinds", "comp_ids")
    @classmethod
    def unique_identifiers(cls, values):
        if values is not None and len(set(values)) != len(values):
            raise ValueError("选择列表不能包含重复标识符。")
        return values

    @model_validator(mode="after")
    def label_matches_policy(self):
        if self.altloc_policy == "label":
            if self.altloc_label is None or not self.altloc_label.strip() or self.altloc_label in {".", "?"}:
                raise ValueError("label 模式必须指定非空、非 null 标记的替代构象标签。")
        elif self.altloc_label is not None:
            raise ValueError("仅 label 模式可以指定 altloc_label。")
        return self


def normalized_parameters(tool_id: str, parameters: dict) -> dict:
    if tool_id == "atom_distance":
        return DistanceParameters.model_validate(parameters).model_dump()
    if tool_id == "usalign_pairwise":
        return AlignmentParameters.model_validate(parameters).model_dump()
    if tool_id == "mafft_msa":
        return MafftParameters.model_validate(parameters).model_dump()
    if tool_id == "structure_prepare":
        return PreparationParameters.model_validate(parameters).model_dump()
    if tool_id not in TOOL_VERSIONS:
        raise ValueError("工具未注册。")
    if parameters:
        raise ValueError("此版本工具不接受额外参数。")
    return {}


def alignment_status() -> dict:
    try:
        from engines.alignment.usalign import TOOL_VERSION, tool_status
        if TOOL_VERSION != TOOL_VERSIONS["usalign_pairwise"]:
            return {"available": False, "reason": "US-align 包装器版本与注册版本不一致。"}
        status = tool_status()
        return {**status, "available": bool(status.get("available")), "reason": status.get("reason")}
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        return {"available": False, "reason": f"US-align 本地运行环境不可用：{exc}"}


def mafft_status() -> dict:
    try:
        from engines.msa.mafft import TOOL_VERSION, tool_status
        if TOOL_VERSION != TOOL_VERSIONS["mafft_msa"]:
            return {"available": False, "reason": "MAFFT 包装器版本与注册版本不一致。"}
        status = tool_status()
        return {**status, "available": bool(status.get("available")), "reason": status.get("reason")}
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        return {"available": False, "reason": f"MAFFT 本地运行环境不可用：{exc}"}


def preparation_status() -> dict:
    try:
        from engines.preparation.prepare import TOOL_VERSION, inspect_structure, validate_input, prepare_structure
        if TOOL_VERSION != TOOL_VERSIONS["structure_prepare"]:
            return {"available": False, "reason": "结构准备引擎版本与注册版本不一致。"}
        if not all(callable(function) for function in (inspect_structure, validate_input, prepare_structure)):
            return {"available": False, "reason": "结构准备引擎接口不完整。"}
        return {"available": True, "reason": None, "version": TOOL_VERSION}
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        return {"available": False, "reason": f"结构准备引擎不可用：{exc}"}


def distance_status() -> dict:
    try:
        from engines.geometry.distance import TOOL_VERSION, inspect_structure, validate_input, measure_distance
        if TOOL_VERSION != TOOL_VERSIONS["atom_distance"] or not all(callable(function) for function in (inspect_structure, validate_input, measure_distance)):
            return {"available": False, "reason": "测距引擎接口或版本与注册定义不一致。"}
        return {"available": True, "reason": None, "version": TOOL_VERSION}
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        return {"available": False, "reason": f"测距引擎不可用：{exc}"}


def tool_definitions() -> list[dict]:
    definitions = [
        ("structure_summary", "结构信息报告", "structure", "解析坐标模型、链、残基、配体、水、金属和原始元信息。所有模型与替代构象分别保留。", "json"),
        ("residue_mapping", "残基编号映射", "structure", "导出 auth/label 编号、插入码及观测聚合物序号；观测序号不是 MSA 位置。", "csv"),
        ("sequence_summary", "FASTA 序列报告", "sequence", "读取 FASTA 记录与序列长度，不执行比对或功能预测。", "json"),
        ("usalign_pairwise", "US-align 双结构比对", "alignment", "明确选择两个蛋白质模型与作者链，执行 Cα 刚体比对，保存双向 TM-score、RMSD、编号对应和 Cα 叠合。", "json"),
        ("mafft_msa", "MAFFT 多序列比对", "sequence", "明确选择蛋白质、DNA 或 RNA，请求 FFT-NS-2 并记录实际策略；保留大小写、重复 ID 和原始记录顺序，保存逐位置映射。", "json"),
        ("structure_prepare", "保留源坐标的结构准备", "structure", "明确选择模型、链、组分和替代构象，生成新的 mmCIF、逐原子修改清单与来源记录；默认全部保留，不添加或修复坐标。", "cif"),
        ("atom_distance", "两原子测距", "structure", "在同一原始文件的同一模型中明确选择两个源原子，以原始坐标计算欧氏距离（Å）；保存精确身份与来源，不推断化学键或相互作用。", "json"),
    ]
    result = []
    for tool_id, name, category, description, artifact in definitions:
        alignment = tool_id == "usalign_pairwise"
        msa = tool_id == "mafft_msa"
        preparation = tool_id == "structure_prepare"
        distance = tool_id == "atom_distance"
        properties = {"file_id": {"type": "string", "format": "uuid"}}
        if alignment:
            properties["reference_file_id"] = {"type": "string", "format": "uuid"}
        status = alignment_status() if alignment else mafft_status() if msa else preparation_status() if preparation else distance_status() if distance else {"available": True, "reason": None}
        result.append({"tool_id": tool_id, "name": name, "version": TOOL_VERSIONS[tool_id], "category": category, "description": description,
                       "input_schema": {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False, "supported_formats": sorted(FORMATS[tool_id])},
                       "parameter_schema": AlignmentParameters.model_json_schema() if alignment else MafftParameters.model_json_schema() if msa else PreparationParameters.model_json_schema() if preparation else DistanceParameters.model_json_schema() if distance else {"type": "object", "properties": {}, "additionalProperties": False},
                       "output_schema": {"type": "object", "artifact_format": artifact, "provenance_sidecar": True},
                       "execution_backend": "local-subprocess" if alignment or msa else "local-python-thread", "container_image": None,
                       "resource_requirements": {"cpu": 1, "gpu": 0, **({"timeout_seconds": 60, "max_ca_per_chain": 5000} if alignment else {"timeout_seconds": 120, "min_records": 2, "max_records": 100, "max_symbols_per_record": 5000, "max_total_symbols": 50000, "max_header_characters": 1000, "max_alignment_cells": 1000000} if msa else {"max_atom_rows": 100000, "max_artifact_bytes": 100000000, "max_input_mb": "configured upload limit"} if preparation else {"max_atom_rows": 100000, "max_input_bytes": 26214400} if distance else {"max_input_mb": "configured upload limit"})},
                       "license_metadata": {"project": "See project licensing information in README.md", "dependencies": {"Gemmi": "MPL-2.0", "Biopython": "Biopython License or BSD-3-Clause"}, **({"US-align": "Installed separately under its upstream terms"} if alignment else {"MAFFT": "Installed separately under its upstream terms"} if msa else {})},
                       "available": status["available"], "unavailable_reason": None if status["available"] else status.get("reason"),
                       **({"runtime": status} if alignment or msa or preparation or distance else {})})
    return result
