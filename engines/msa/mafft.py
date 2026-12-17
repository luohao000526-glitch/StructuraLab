"""Pinned official MAFFT; exact source-letter and position round trips.

Only fixed trusted arguments and generated ASCII row IDs reach MAFFT. User
headers remain data; original uploaded bytes are never changed.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import time

from engines.alignment.usalign import _WindowsJob, _resume_owned_process

TOOL_VERSION = "0.1.0"
ROOT = Path(__file__).resolve().parents[2]
TOOL_DIR = Path(os.environ.get("STRUCTURALAB_TOOLS_DIR") or ROOT / "tools") / "mafft"
TIMEOUT_SECONDS = 120.0
MAX_CELLS = 1_000_000
MAX_STDOUT = 2_000_000
MAX_STDERR = 2_000_000
ALPHABETS = {"protein": set("ABCDEFGHIJKLMNOPQRSTUVWXYZ"), "dna": set("ACGTRYSWKMBDHVN"), "rna": set("ACGURYSWKMBDHVN")}
STANDARD = {"protein": set("ACDEFGHIKLMNPQRSTVWY"), "dna": set("ACGT"), "rna": set("ACGU")}
SOURCE_URL = "https://mafft.ddbj.nig.ac.jp/alignment/software/windows_without_cygwin.html"


class MafftError(ValueError):
    """Input, runtime or verified-output failure."""


class MafftCancelled(MafftError):
    """The owned native process tree has been cancelled."""


def _cancel(cancelled):
    if cancelled is not None and cancelled():
        raise MafftCancelled("MAFFT alignment cancelled")


def validate_input(content: bytes, parameters: dict) -> dict:
    """Validate only; retain exact header and sequence case; indices are 1-based."""
    if not isinstance(parameters, dict) or set(parameters) - {"sequence_type", "strategy", "threads", "preserve_case"}:
        raise MafftError("Only sequence_type, strategy, threads and preserve_case parameters are supported")
    sequence_type = parameters.get("sequence_type")
    if not isinstance(sequence_type, str) or sequence_type not in ALPHABETS:
        raise MafftError("Explicit sequence_type must be protein, dna or rna")
    canonical = {"sequence_type": sequence_type, "strategy": parameters.get("strategy", "fft-ns-2"),
                 "threads": parameters.get("threads", 1), "preserve_case": parameters.get("preserve_case", True)}
    if canonical["strategy"] != "fft-ns-2" or type(canonical["strategy"]) is not str:
        raise MafftError("Only the fixed fft-ns-2 strategy is supported")
    if type(canonical["threads"]) is not int or canonical["threads"] != 1:
        raise MafftError("This version requires exactly one MAFFT thread")
    if canonical["preserve_case"] is not True:
        raise MafftError("preserve_case must be true")
    if not isinstance(content, bytes) or not content:
        raise MafftError("FASTA input must be nonempty bytes")
    if len(content) > 2_000_000:
        raise MafftError("FASTA input exceeds the 2 MB bounded text size")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise MafftError("FASTA input must be UTF-8 or ASCII") from exc
    if any(ord(char) < 32 and char not in "\r\n\t" for char in text):
        raise MafftError("FASTA contains a control character")
    records, warnings = [], []
    current = None
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if raw.startswith(">"):
            header = raw[1:]
            if not header.strip() or len(header) > 1000:
                raise MafftError(f"FASTA header on line {number} is empty or exceeds 1,000 characters")
            current = {"row_id": f"seq_{len(records) + 1:06d}", "record_index": len(records) + 1,
                       "source_id": header.split()[0], "source_header": header, "source_sequence": ""}
            records.append(current)
            if len(records) > 100:
                raise MafftError("MAFFT accepts 2–100 sequence records")
        else:
            if current is None or not line.isascii() or not line.isalpha():
                raise MafftError(f"FASTA line {number} must contain only ungapped sequence letters; gaps, stops and internal spaces are not supported")
            invalid = set(line.upper()) - ALPHABETS[sequence_type]
            if invalid:
                raise MafftError(f"FASTA record {current['record_index']} contains letters invalid for {sequence_type}: {''.join(sorted(invalid))}")
            current["source_sequence"] += line
            if len(current["source_sequence"]) > 5000:
                raise MafftError("Each sequence must contain 1–5,000 symbols")
    if not 2 <= len(records) <= 100:
        raise MafftError("MAFFT accepts 2–100 sequence records")
    for record in records:
        sequence = record["source_sequence"]
        if not sequence:
            raise MafftError(f"FASTA record {record['record_index']} is empty")
        if not set(sequence.upper()) & STANDARD[sequence_type]:
            raise MafftError(f"FASTA record {record['record_index']} has no standard {sequence_type} symbol")
        record["source_length"] = len(sequence)
    total = sum(record["source_length"] for record in records)
    if total > 50_000:
        raise MafftError("Input exceeds 50,000 source symbols")
    if len({record["source_id"] for record in records}) != len(records):
        warnings.append("Duplicate source IDs are retained as separate rows with unique internal row IDs")
    if any(set(record["source_sequence"].upper()) - STANDARD[sequence_type] for record in records):
        warnings.append("Ambiguous or nonstandard letters are preserved. MAFFT applies its ambiguity/unknown scoring; unusual protein U/O/J are not scored as their canonical replacements")
    return {"parameters": canonical, "records": records, "warnings": warnings, "total_symbols": total,
            "sha256": hashlib.sha256(content).hexdigest()}


def tool_status() -> dict:
    result = {"available": False, "reason": "MAFFT portable runtime is absent or unverified", "version": None,
              "runtime_sha256": None, "source_url": SOURCE_URL}
    if os.name != "nt":
        return {**result, "reason": "The bundled MAFFT runtime is Windows-only; this platform is not validated"}
    try:
        manifest = json.loads((TOOL_DIR / "installation.json").read_text(encoding="utf-8"))
        if not manifest.get("native_smoke_verified") or not manifest.get("runtime_files"):
            return result
        for item in manifest["runtime_files"]:
            path = (TOOL_DIR / item["path"]).resolve()
            if not path.is_relative_to(TOOL_DIR.resolve()) or hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]:
                return {**result, "reason": "MAFFT runtime integrity check failed"}
        digest = hashlib.sha256(json.dumps(manifest["runtime_files"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if digest != manifest.get("runtime_sha256"):
            return {**result, "reason": "MAFFT runtime manifest digest failed"}
        return {**result, **{key: manifest.get(key) for key in ("version", "runtime_sha256", "archive_sha256", "source_url", "license")},
                "available": True, "reason": None}
    except (OSError, ValueError, KeyError, TypeError):
        return result


def _run(argv: list[str], work_dir: Path, cancelled=None, timeout: float = TIMEOUT_SECONDS, env=None) -> tuple[bytes, bytes, dict]:
    """Own a suspended root and its descendants before any instruction executes."""
    _cancel(cancelled)
    started = time.monotonic()
    process = job = None
    out_path, err_path = work_dir / "native_stdout.txt", work_dir / "native_stderr.txt"
    try:
        with out_path.open("xb") as stdout, err_path.open("xb") as stderr:
            try:
                process = subprocess.Popen(argv, cwd=work_dir, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                           env=env, shell=False,
                                           creationflags=(subprocess.CREATE_NO_WINDOW | 0x00000004) if os.name == "nt" else 0)
            except OSError as exc:
                if getattr(exc, "winerror", None) == 623:
                    raise MafftError("MAFFT's bundled MSYS runtime could not start because of Windows DLL relocation (623); use the normal desktop launcher outside injected test sandboxes") from exc
                raise MafftError(f"MAFFT process could not start: {exc}") from exc
            job = _WindowsJob(process)
            _resume_owned_process(process)
            while process.poll() is None:
                _cancel(cancelled)
                if time.monotonic() - started > timeout:
                    raise MafftError(f"MAFFT exceeded the {timeout:g} second runtime limit")
                if out_path.stat().st_size > MAX_STDOUT or err_path.stat().st_size > MAX_STDERR:
                    raise MafftError("MAFFT output exceeded the bounded log size")
                time.sleep(0.04)
            _cancel(cancelled)
        if out_path.stat().st_size > MAX_STDOUT or err_path.stat().st_size > MAX_STDERR:
            raise MafftError("MAFFT output exceeded the bounded log size")
        out, err = out_path.read_bytes(), err_path.read_bytes()
        if process.returncode != 0:
            raise MafftError(f"MAFFT exited with code {process.returncode}: {(err or out)[-1200:].decode('utf-8', errors='replace')}")
        return out, err, {"argv": argv, "exit_code": process.returncode, "elapsed_seconds": time.monotonic() - started,
                          "timeout_seconds": timeout, "windows_job_kill_on_close": os.name == "nt",
                          "stdout_sha256": hashlib.sha256(out).hexdigest(), "stderr_sha256": hashlib.sha256(err).hexdigest()}
    finally:
        # Closing the job FIRST terminates the complete shell/MAFFT process tree,
        # including grandchildren whose stdio could otherwise stay open.
        if job is not None:
            job.close()
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)


def _read_output(stdout: bytes, validated: dict) -> tuple[list[dict], list[dict], dict]:
    try:
        text = stdout.decode("ascii")
    except UnicodeDecodeError as exc:
        raise MafftError("MAFFT produced non-ASCII alignment data") from exc
    rows, current = [], None
    for line in text.splitlines():
        if not line:
            continue
        if line.startswith(">"):
            current = {"row_id": line[1:], "aligned_sequence": ""}
            rows.append(current)
        else:
            if current is None or re.fullmatch(r"[A-Za-z-]+", line) is None:
                raise MafftError("MAFFT produced an invalid alignment sequence")
            current["aligned_sequence"] += line
    sources = validated["records"]
    if [row["row_id"] for row in rows] != [row["row_id"] for row in sources]:
        raise MafftError("MAFFT changed, duplicated, removed or reordered internal row IDs")
    lengths = {len(row["aligned_sequence"]) for row in rows}
    if len(lengths) != 1 or 0 in lengths:
        raise MafftError("MAFFT alignment rows must have equal nonzero lengths")
    ncolumns = lengths.pop()
    if len(rows) * ncolumns > MAX_CELLS:
        raise MafftError("MAFFT output exceeds 1,000,000 alignment cells")
    columns = [{"column": index + 1, "gap_count": 0, "non_gap_count": 0, "counts": {}} for index in range(ncolumns)]
    records = []
    for source, row in zip(sources, rows):
        alignment = row["aligned_sequence"]
        if alignment.replace("-", "") != source["source_sequence"]:
            raise MafftError(f"MAFFT changed source letters or case in row {source['row_id']}")
        source_to_alignment, alignment_to_source = [], []
        for index, symbol in enumerate(alignment):
            column = columns[index]
            if symbol == "-":
                alignment_to_source.append(None)
                column["gap_count"] += 1
            else:
                source_to_alignment.append(index + 1)
                alignment_to_source.append(len(source_to_alignment))
                column["non_gap_count"] += 1
                upper = symbol.upper()
                column["counts"][upper] = column["counts"].get(upper, 0) + 1
        records.append({**source, "aligned_sequence": alignment, "source_to_alignment": source_to_alignment,
                        "alignment_to_source": alignment_to_source, "gap_count": alignment.count("-")})
    if any(column["non_gap_count"] == 0 for column in columns):
        raise MafftError("MAFFT produced an all-gap column")
    gaps = sum(record["gap_count"] for record in records)
    metrics = {"sequence_count": len(records), "column_count": ncolumns, "total_source_symbols": validated["total_symbols"],
               "gap_count": gaps, "gap_fraction": gaps / (len(records) * ncolumns)}
    return records, columns, metrics


def _environment(work_dir: Path) -> dict:
    """A child-only minimal environment prevents inherited shell startup hooks."""
    scratch = work_dir / "tmp"
    scratch.mkdir(exist_ok=True)
    env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "COMSPEC") if key in os.environ}
    env.update(PATH=str(TOOL_DIR / "runtime" / "mafft-win" / "usr" / "bin"),
               MAFFT_BINARIES="/usr/lib/mafft", MAFFT_TMPDIR=scratch.as_posix(), TMPDIR=scratch.as_posix(),
               TEMP=str(scratch), TMP=str(scratch), HOME=work_dir.as_posix(), LANG="C", LC_ALL="C")
    return env


def _argv(sequence_type: str) -> list[str]:
    return [str(TOOL_DIR / "runtime" / "mafft-win" / "usr" / "bin" / "bash.exe"),
            "--noprofile", "--norc", "/usr/bin/mafft", "--retree", "2", "--maxiterate", "0", "--thread", "1",
            "--inputorder", "--amino" if sequence_type == "protein" else "--nuc", "--anysymbol", "input.fasta"]


def _csv_bytes(fieldnames: list[str], rows) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fieldnames, lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def align_fasta(content: bytes, parameters: dict, work_dir: Path, cancelled=None) -> dict:
    _cancel(cancelled)
    validated = validate_input(content, parameters)
    status = tool_status()
    if not status["available"]:
        raise MafftError(status["reason"])
    work_dir = Path(work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    with (work_dir / "input.fasta").open("x", encoding="ascii", newline="\n") as stream:
        for row in validated["records"]:
            stream.write(f">{row['row_id']}\n{row['source_sequence']}\n")
    sequence_type = validated["parameters"]["sequence_type"]
    stdout, stderr, execution = _run(_argv(sequence_type), work_dir, cancelled=cancelled, env=_environment(work_dir))
    records, columns, metrics = _read_output(stdout, validated)
    strategy = re.search(r"Strategy:\s*\n\s*(FFT-NS-[12])\b", stderr.decode("utf-8", errors="replace"))
    expected = "FFT-NS-1" if len(records) == 2 else "FFT-NS-2"
    if strategy is None or strategy.group(1) != expected:
        raise MafftError("MAFFT did not report the expected native strategy for the fixed arguments")
    execution.update(requested_strategy="FFT-NS-2", reported_strategy=strategy.group(1))
    if len(records) == 2:
        validated["warnings"].append("For two input records, MAFFT 7.526 internally uses one guide-tree cycle (FFT-NS-1) even with the requested --retree 2 settings; the native strategy is recorded in execution")
    _cancel(cancelled)
    report = {
        "schema_version": "1", "method": f"MAFFT {strategy.group(1)} multiple sequence alignment",
        "tool": {"name": "MAFFT", "wrapper_version": TOOL_VERSION,
                 **{key: status[key] for key in ("version", "runtime_sha256", "archive_sha256", "source_url", "license")}},
        "parameters": validated["parameters"],
        "input": {"sha256": validated["sha256"], "record_count": len(records), "total_symbols": validated["total_symbols"]},
        "metrics": metrics, "records": records, "columns": columns,
        "policy": {
            "sequence_type": sequence_type, "alphabet": "".join(sorted(ALPHABETS[sequence_type])),
            "case": "preserved exactly; scoring is case insensitive", "duplicates": "retained in source order with unique row IDs",
            "source_positions": "1-based joined sequence-letter positions, not file bytes or genome/structure coordinates",
            "gap_positions": None, "direction": "as supplied; no reverse complement", "strategy": "FFT-NS-2",
            "threads": 1, "max_seconds": TIMEOUT_SECONDS, "min_records": 2, "max_records": 100,
            "max_symbols_per_record": 5000, "max_total_symbols": 50000, "max_alignment_cells": MAX_CELLS,
            "max_header_characters": 1000, "gaps_stops_input": "rejected", "normalization": "join sequence lines; strip surrounding formatting whitespace only",
            "output_validation": "exact case-sensitive ungapped source roundtrip, exact row order/IDs and no all-gap columns",
            "nonstandard_scoring": "MAFFT ambiguity/unknown scoring; preserved protein U/O/J are not canonical replacements",
        },
        "execution": execution, "warnings": validated["warnings"],
        "limitations": ["Sequence alignment is a computational comparison, not evidence of homology, function or activity.",
                        "The nucleotide alignment uses sequence scoring only; RNA secondary structure is not modeled.",
                        "Downloaded alignment.fasta contains gaps and is a derived result; the original ungapped upload remains unchanged.",
                        "CSV metadata retains literal source headers. Import these columns as text in spreadsheet software."]}
    # Unique internal IDs make exported FASTA unambiguous even for duplicate headers.
    fasta = "".join(f">{row['row_id']}\n" + "\n".join(row["aligned_sequence"][i:i+80] for i in range(0, metrics["column_count"], 80)) + "\n" for row in records)
    mapping = ({"row_id": row["row_id"], "record_index": row["record_index"], "alignment_column": index + 1,
                "source_position": row["alignment_to_source"][index], "symbol": symbol, "is_gap": "true" if symbol == "-" else "false"}
               for row in records for index, symbol in enumerate(row["aligned_sequence"]))
    artifacts = [
        {"name": "msa.json", "content": json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8"), "media_type": "application/json"},
        {"name": "alignment.fasta", "content": fasta.encode("ascii"), "media_type": "text/plain"},
        {"name": "position_mapping.csv", "content": _csv_bytes(["row_id", "record_index", "alignment_column", "source_position", "symbol", "is_gap"], mapping), "media_type": "text/csv"},
        {"name": "sequence_metadata.csv", "content": _csv_bytes(["row_id", "record_index", "source_id", "source_header", "source_length"], records), "media_type": "text/csv"},
        {"name": "mafft_stderr.txt", "content": stderr, "media_type": "text/plain"},
    ]
    if any(len(item["content"]) > 100_000_000 for item in artifacts):
        raise MafftError("MAFFT derived artifact exceeds the 100 MB bound")
    _cancel(cancelled)
    return {"report": report, "artifacts": artifacts}
