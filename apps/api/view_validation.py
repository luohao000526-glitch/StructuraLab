"""Bounded view-state and PNG container validation; never a pixel/model attestation."""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import struct
from typing import Annotated, Literal
from uuid import UUID
import zlib

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_PNG_BYTES = 8 * 1024 * 1024
MAX_STATE_BYTES = 2 * 1024 * 1024
MAX_VIEW_REQUEST_BYTES = MAX_PNG_BYTES + MAX_STATE_BYTES + 256 * 1024
MOLSTAR_VERSION = "5.13.1"
SHA = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Identifier = Annotated[str, Field(min_length=1, max_length=200)]
Vector = Annotated[list[float], Field(min_length=3, max_length=3)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


def uuid_string(value: str) -> str:
    if str(UUID(value)) != value:
        raise ValueError("UUID 必须为标准小写格式。")
    return value


class Source(StrictModel):
    kind: Literal["original", "prepared"]
    project_id: str
    file_id: str
    result_id: str | None
    task_id: str | None
    sha256: SHA
    original_sha256: SHA
    format: Literal["pdb", "cif"]
    name: Annotated[str, Field(min_length=1, max_length=255)]

    @field_validator("project_id", "file_id", "result_id", "task_id")
    @classmethod
    def identifiers(cls, value):
        return uuid_string(value) if value is not None else None

    @model_validator(mode="after")
    def source_relationship(self):
        if self.kind == "original":
            if self.result_id is not None or self.task_id is not None or self.sha256 != self.original_sha256:
                raise ValueError("原始结构不能带结果/任务标识，两个来源 SHA 必须一致。")
        elif self.result_id is None or self.task_id is None or self.format != "cif":
            raise ValueError("准备结构必须指定任务、结果以及 cif 格式。")
        return self


class Model(StrictModel):
    id: Identifier
    index: Annotated[int, Field(ge=0)]
    atom_count: Annotated[int, Field(ge=1, le=100000)]


class Display(StrictModel):
    representation: Literal["cartoon", "molecular-surface", "ball-and-stick", "spacefill"]
    color: Literal["chain-id", "element-symbol", "residue-name"]
    waters: bool
    background: Literal["#f3f6fa", "#ffffff", "#0b1220"]
    polymer_fallback: bool


class Selection(StrictModel):
    index_semantics: Literal["molstar-5.13.1-atomic-unit-order"]
    atom_indices: Annotated[list[Annotated[int, Field(ge=0)]], Field(max_length=100000)]
    count: Annotated[int, Field(ge=0, le=100000)]
    chain_key: Annotated[str, Field(min_length=1, max_length=4096)] | None
    residue_key: Annotated[str, Field(min_length=1, max_length=4096)] | None

    @model_validator(mode="after")
    def ordered_indices(self):
        if self.count != len(self.atom_indices) or any(a >= b for a, b in zip(self.atom_indices, self.atom_indices[1:])):
            raise ValueError("实际选择的索引必须排序、唯一，且 count 与索引数量一致。")
        return self


class Camera(StrictModel):
    mode: Literal["perspective", "orthographic"]
    fov: Annotated[float, Field(gt=0)]
    position: Vector
    up: Vector
    target: Vector
    radius: Annotated[float, Field(ge=0)]
    radiusMax: Annotated[float, Field(ge=0)]
    fog: float
    clipFar: bool
    minNear: float
    minFar: float

    @model_validator(mode="after")
    def nondegenerate(self):
        if not any(self.up) or self.position == self.target:
            raise ValueError("相机 up 不能为零向量，position 与 target 不能相同。")
        return self


class Image(StrictModel):
    width: Annotated[int, Field(ge=256, le=4096)]
    height: Annotated[int, Field(ge=256, le=4096)]
    transparent: bool
    mime_type: Literal["image/png"]
    sha256: SHA

    @model_validator(mode="after")
    def pixel_limit(self):
        if self.width * self.height > 8388608:
            raise ValueError("PNG 总像素不能超过 8,388,608。")
        return self


class ViewState(StrictModel):
    schema_version: Literal["1"]
    app_version: Literal["0.6.0", "0.7.0", "1.0.0"]
    molstar_version: Literal["5.13.1"]
    capture_id: str
    created_at: Annotated[str, Field(min_length=1, max_length=64)]
    source: Source
    model: Model
    display: Display
    selection: Selection
    camera: Camera
    image: Image

    @field_validator("capture_id")
    @classmethod
    def capture_uuid(cls, value):
        return uuid_string(value)

    @field_validator("created_at")
    @classmethod
    def timestamp(cls, value):
        parsed = datetime.fromisoformat(value)
        if "T" not in value or parsed.tzinfo is None:
            raise ValueError("创建时间必须为包含时区的 ISO8601 时间。")
        return value

    @model_validator(mode="after")
    def bounds(self):
        if self.selection.atom_indices and self.selection.atom_indices[-1] >= self.model.atom_count:
            raise ValueError("选择索引超过当前模型的原子范围。")
        return self


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("JSON 不能含重复字段。")
        value[key] = item
    return value


def parse_state(text: str) -> ViewState:
    # Reject ambiguous duplicate keys before Pydantic sees the object.
    try:
        value = json.loads(text, object_pairs_hook=_unique_object)
        return ViewState.model_validate(value)
    except RecursionError as exc:
        raise ValueError("状态 JSON 嵌套过深。") from exc


def json_bytes(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def validate_png(content: bytes, expected: Image) -> None:
    """Check complete PNG framing, CRCs and bounded pixel-stream structure.

    Ancillary compressed metadata is never inflated. Pixel values are not
    interpreted as molecular evidence; browser capture remains client supplied.
    """
    if not content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("图片不是有效的 PNG。")
    if hashlib.sha256(content).hexdigest() != expected.sha256:
        raise ValueError("PNG SHA-256 与状态不一致。")
    offset, header, palette, ended, after_data, transparency = 8, None, None, False, False, False
    compressed = []
    while offset < len(content):
        if offset + 12 > len(content):
            raise ValueError("PNG 数据块不完整。")
        length = struct.unpack_from(">I", content, offset)[0]
        name = content[offset + 4:offset + 8]
        if offset + 12 + length > len(content) or any(not (65 <= b <= 90 or 97 <= b <= 122) for b in name) or name[2] & 32:
            raise ValueError("PNG 数据块长度或名称无效。")
        data = content[offset + 8:offset + 8 + length]
        crc = struct.unpack_from(">I", content, offset + 8 + length)[0]
        if zlib.crc32(data, zlib.crc32(name)) != crc:
            raise ValueError("PNG CRC 校验失败。")
        offset += length + 12
        if name in {b"acTL", b"fcTL", b"fdAT"}:
            raise ValueError("不支持动画 PNG。")
        if header is None and name != b"IHDR":
            raise ValueError("PNG 必须以 IHDR 开始。")
        if name == b"IHDR":
            if header is not None or length != 13:
                raise ValueError("PNG IHDR 无效或重复。")
            header = struct.unpack(">IIBBBBB", data)
            width, height, depth, color, compression, filtering, interlace = header
            depths = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8}, 4: {8, 16}, 6: {8, 16}}
            if (width, height) != (expected.width, expected.height):
                raise ValueError("PNG 尺寸与状态不一致。")
            if color not in depths or depth not in depths[color] or compression or filtering or interlace not in {0, 1}:
                raise ValueError("PNG 颜色、位深或编码方式无效。")
        elif name == b"PLTE":
            if palette is not None or compressed or transparency or not length or length % 3 or length > 768 or color in {0, 4}:
                raise ValueError("PNG 调色板无效。")
            palette = length // 3
            if color == 3 and palette > 2 ** depth:
                raise ValueError("PNG 调色板超过位深范围。")
        elif name == b"tRNS":
            if transparency or compressed or color in {4, 6} or (color == 0 and length != 2) or (color == 2 and length != 6) or (color == 3 and (palette is None or not 0 < length <= palette)):
                raise ValueError("PNG 透明度数据无效。")
            transparency = True
        elif name == b"IDAT":
            if after_data or (color == 3 and palette is None):
                raise ValueError("PNG 图像数据顺序或调色板无效。")
            compressed.append(data)
        elif name == b"IEND":
            if length or not compressed or offset != len(content):
                raise ValueError("PNG 结尾无效或含额外数据。")
            ended = True
            break
        elif not name[0] & 32:
            raise ValueError("PNG 含未知关键数据块。")
        if compressed and name != b"IDAT":
            after_data = True
    if not ended:
        raise ValueError("PNG 缺少完整图像或结尾。")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color]
    passes = [(0, 0, 1, 1)] if interlace == 0 else [(0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)]
    rows, pass_shapes = [], []
    for start_x, start_y, step_x, step_y in passes:
        pw = max(0, (width - start_x + step_x - 1) // step_x)
        ph = max(0, (height - start_y + step_y - 1) // step_y)
        if pw and ph:
            rows.extend([1 + (pw * channels * depth + 7) // 8] * ph)
            pass_shapes.append((pw, ph))
    expected_size = sum(rows)
    try:
        inflater = zlib.decompressobj()
        pixels = inflater.decompress(b"".join(compressed), expected_size + 1)
        if len(pixels) != expected_size or not inflater.eof or inflater.unconsumed_tail or inflater.unused_data:
            raise ValueError("PNG 解压像素长度或压缩流无效。")
    except zlib.error as exc:
        raise ValueError("PNG 图像压缩数据无效。") from exc
    offset = 0
    for row_length in rows:
        if pixels[offset] > 4:
            raise ValueError("PNG 扫描行过滤器无效。")
        offset += row_length
    # Indexed PNGs can have fewer palette entries than their bit depth permits.
    # Reconstruct these bounded scanlines, including Adam7's independent passes,
    # so out-of-range indices cannot masquerade as a valid image container.
    if color == 3 and palette < 2 ** depth:
        offset = 0
        for pw, ph in pass_shapes:
            row_bytes = (pw * depth + 7) // 8
            previous = bytearray(row_bytes)
            for _ in range(ph):
                filtering = pixels[offset]
                current = bytearray(pixels[offset + 1:offset + 1 + row_bytes])
                offset += row_bytes + 1
                if filtering:
                    for x in range(row_bytes):
                        left, above, upper_left = current[x - 1] if x else 0, previous[x], previous[x - 1] if x else 0
                        if filtering == 1:
                            predictor = left
                        elif filtering == 2:
                            predictor = above
                        elif filtering == 3:
                            predictor = (left + above) // 2
                        else:
                            estimate = left + above - upper_left
                            distances = (abs(estimate - left), abs(estimate - above), abs(estimate - upper_left))
                            predictor = (left, above, upper_left)[distances.index(min(distances))]
                        current[x] = (current[x] + predictor) & 255
                mask = (1 << depth) - 1
                if any(((current[(x * depth) // 8] >> (8 - depth - (x * depth) % 8)) & mask) >= palette for x in range(pw)):
                    raise ValueError("PNG 像素索引超出实际调色板范围。")
                previous = current
