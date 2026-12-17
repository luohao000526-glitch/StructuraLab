"""Basic upload format validation, deliberately not structural analysis."""
from __future__ import annotations

import math
from pathlib import PurePosixPath

from gemmi import cif

EXTENSIONS = {".pdb": "pdb", ".ent": "pdb", ".cif": "cif", ".mmcif": "cif",
              ".fasta": "fasta", ".fa": "fasta", ".faa": "fasta", ".fna": "fasta"}
NOTICE = "仅完成文件格式校验；尚未检查结构质量、完整性或科学有效性。"


class ValidationError(ValueError):
    pass


def safe_filename(value: str | None) -> str:
    if not value:
        raise ValidationError("请选择有文件名的文件。")
    # Treat both Windows and POSIX separators as untrusted regardless of host OS.
    name = PurePosixPath(value.replace("\\", "/")).name.strip()
    if not name or name in {".", ".."} or len(name) > 200:
        raise ValidationError("文件名无效或超过 200 个字符。")
    if any(ord(c) < 32 or c in '<>:"|?*' for c in name):
        raise ValidationError("文件名包含不支持的字符。")
    return name


def _finite(value: str | float, context: str) -> None:
    try:
        valid = math.isfinite(float(value))
    except (ValueError, OverflowError):
        valid = False
    if not valid:
        raise ValidationError(f"{context} 需要有限数值坐标。")


def _pdb(text: str) -> list[str]:
    count = 0
    for number, line in enumerate(text.splitlines(), 1):
        if line[:6] in {"ATOM  ", "HETATM"}:
            if len(line) < 54:
                raise ValidationError(f"PDB 第 {number} 行的坐标记录不完整。")
            for start in (30, 38, 46):
                _finite(line[start:start + 8].strip(), f"PDB 第 {number} 行")
            count += 1
    if not count:
        raise ValidationError("PDB 必须包含至少一条有效 ATOM 或 HETATM 坐标记录。")
    return ["PDB 坐标记录存在", "坐标列均为有限数值"]


def _cif(text: str) -> list[str]:
    try:
        # Gemmi validates CIF grammar only here; no molecular structure object
        # is constructed. Strict mode rejects dangling values, duplicate tags,
        # incomplete/empty loops and empty block names, while preserving quotes.
        document = cif.read_string(text, check_level=2)
    except Exception as exc:
        raise ValidationError("mmCIF 语法无效：请检查重复标签、缺失值、表格行和引号。") from exc
    if not len(document):
        raise ValidationError("mmCIF 缺少 data_ 数据块。")
    coordinates = ["_atom_site.cartn_x", "_atom_site.cartn_y", "_atom_site.cartn_z"]
    coordinate_loop = False
    for block in document:
        columns = [block.find_values(key) for key in coordinates]
        if not any(columns):
            continue
        if not all(columns):
            raise ValidationError("mmCIF 缺少 _atom_site.Cartn_x/y/z 坐标列。")
        loop = columns[0].get_loop()
        if loop is None or not set(coordinates).issubset({tag.casefold() for tag in loop.tags}):
            raise ValidationError("mmCIF 坐标列必须位于同一原子坐标 loop_ 表。")
        coordinate_loop = True
        for key, column in zip(coordinates, columns):
            for value in column:
                _finite(cif.as_number(cif.as_string(value)), f"mmCIF {key}")
    if not coordinate_loop:
        raise ValidationError("mmCIF 缺少原子坐标 loop_ 表。")
    return ["mmCIF 文本语法与表格完整性有效", "原子坐标列位于同一表格", "坐标列均为有限数值"]


def _fasta(text: str) -> list[str]:
    records = 0
    has_sequence = False
    seen_header = False
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith(">"):
            if not line[1:].strip():
                raise ValidationError(f"FASTA 第 {number} 行标题不能为空。")
            if seen_header and not has_sequence:
                raise ValidationError("FASTA 存在没有序列的记录。")
            records += 1
            seen_header = True
            has_sequence = False
        else:
            if not seen_header:
                raise ValidationError("FASTA 必须以 > 标题开始。")
            if not line.isascii() or not line.isalpha():
                raise ValidationError(f"FASTA 第 {number} 行只能包含序列字母；暂不接受比对缺口或终止符。")
            has_sequence = True
    if not records or not has_sequence:
        raise ValidationError("FASTA 必须包含非空标题和非空序列。")
    return ["FASTA 标题与序列记录完整", "序列仅包含 ASCII 字母（含模糊与非标准蛋白质代码）"]


def validate_upload(name: str, content: bytes) -> tuple[str, dict]:
    extension = PurePosixPath(name).suffix.lower()
    fmt = EXTENSIONS.get(extension)
    if not fmt:
        raise ValidationError("仅支持 PDB、mmCIF 和 FASTA 文件。")
    if not content:
        raise ValidationError("文件不能为空。")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValidationError("文件必须是 UTF-8 或 ASCII 文本。") from exc
    if any(ord(c) < 32 and c not in "\t\r\n" for c in text):
        raise ValidationError("文件包含二进制或控制字符。")
    checks = {"pdb": _pdb, "cif": _cif, "fasta": _fasta}[fmt](text)
    return fmt, {"status": "valid", "checks": ["扩展名受支持", "UTF-8 / ASCII 文本", *checks], "warnings": [NOTICE]}
