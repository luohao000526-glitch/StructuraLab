"""Input integrity boundary shared by synchronous analysis and queued tools."""
from contextlib import contextmanager
import hashlib
from pathlib import Path
import tempfile


class IntegrityError(ValueError):
    pass


def verified_bytes(store, record: dict, *, prefix: int | None = None) -> bytes:
    path = store.path(record["id"])
    # The persisted size was bounded at upload. Read at most one extra byte so
    # an externally enlarged/corrupted file cannot bypass that memory bound.
    try:
        with path.open("rb") as stream:
            size = record["size"]
            if prefix is None or size <= prefix:
                content = stream.read(size + 1)
                valid = len(content) == size and hashlib.sha256(content).hexdigest() == record["sha256"]
            else:
                # Check the entire file, retaining just the preview and one read buffer.
                content = stream.read(prefix)
                digest = hashlib.sha256(content)
                remaining = size - len(content)
                data = bytearray(65536)
                view = memoryview(data)
                while remaining and (count := stream.readinto(view[:remaining])):
                    digest.update(view[:count])
                    remaining -= count
                valid = not remaining and not stream.read(1) and digest.hexdigest() == record["sha256"]
    except OSError as exc:
        raise IntegrityError("原始文件缺失或不可读取，请恢复备份后重试。") from exc
    if not valid:
        raise IntegrityError("原始文件 SHA-256 校验失败；磁盘内容与上传记录不一致。")
    return content


def verified_result_bytes(store, record: dict) -> bytes:
    try:
        with store.result_path(record["id"]).open("rb") as stream:
            content = stream.read(record["size"] + 1)
    except OSError as exc:
        raise IntegrityError("结果文件在磁盘上缺失或不可读取。") from exc
    if len(content) != record["size"] or hashlib.sha256(content).hexdigest() != record["sha256"]:
        raise IntegrityError("结果 SHA-256 校验失败。")
    return content


@contextmanager
def bytes_snapshot(store, content: bytes, format: str):
    """Owned immutable-in-use bytes, never a later read from the source path."""
    path = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", suffix="." + format, prefix="verified-", dir=store.scratch, delete=False) as handle:
            path = Path(handle.name)
            handle.write(content)
        yield path
    finally:
        if path is not None:
            path.unlink(missing_ok=True)


@contextmanager
def verified_snapshot(store, record: dict):
    """Parse exactly the bytes whose hash was verified, even during external edits."""
    with bytes_snapshot(store, verified_bytes(store, record), record["format"]) as path:
        yield path


def parse_file(store, record: dict):
    from engines.structure.parser import PARSER_VERSION, parse_fasta, parse_structure
    with verified_snapshot(store, record) as path:
        if record["format"] == "fasta":
            parsed = parse_fasta(path)
        else:
            parsed = parse_structure(path, record["format"])
    return {**parsed, "parser_version": parsed.get("parser_version", PARSER_VERSION), "file_id": record["id"], "input_sha256": record["sha256"], "source_type": record["source_type"]}
