"""MAFFT integration and explicitly synthetic edge cases; no inferred biology."""
import csv
import ctypes
from ctypes import wintypes
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from Bio import AlignIO
import pytest

from engines.msa import mafft


def fasta(*sequences, headers=None):
    headers = headers or [f"synthetic_{i}" for i in range(len(sequences))]
    return "".join(f">{header}\n{sequence}\n" for header, sequence in zip(headers, sequences)).encode("utf-8")


def test_exact_case_duplicate_and_header_validation():
    raw = "\ufeff>  same 中文 ; $()  \r\n  AcD\r\nefG \r\n>same second\r\nAcDeG\r\n".encode()
    result = mafft.validate_input(raw, {"sequence_type": "protein"})
    assert result["sha256"] == hashlib.sha256(raw).hexdigest()
    assert result["records"][0]["source_header"] == "  same 中文 ; $()  "
    assert result["records"][0]["source_sequence"] == "AcDefG"
    assert [r["source_id"] for r in result["records"]] == ["same", "same"]
    assert [r["row_id"] for r in result["records"]] == ["seq_000001", "seq_000002"]
    assert result["warnings"]


@pytest.mark.parametrize("parameters", [{}, {"sequence_type": "auto"}, {"sequence_type": None},
    {"sequence_type": []}, {"sequence_type": "protein", "threads": True}, {"sequence_type": "protein", "threads": 2},
    {"sequence_type": "protein", "threads": 1.0}, {"sequence_type": "protein", "preserve_case": 1},
    {"sequence_type": "protein", "preserve_case": False}, {"sequence_type": "protein", "strategy": "auto"},
    {"sequence_type": "protein", "--shell": "injection"}])
def test_invalid_parameters(parameters):
    with pytest.raises(mafft.MafftError):
        mafft.validate_input(fasta("ACD", "ACD"), parameters)


@pytest.mark.parametrize("raw,kind", [(b"", "protein"), (b"\xff", "protein"),
    (fasta("ACD"), "protein"), (b">a\n>b\nACD\n", "protein"), (fasta("A-C", "AC"), "protein"),
    (fasta("A.C", "AC"), "protein"), (fasta("A*C", "AC"), "protein"), (fasta("A1C", "AC"), "protein"),
    (fasta("A C", "AC"), "protein"), (fasta("AＣ", "AC"), "protein"), (fasta("XXBZJUO", "AC"), "protein"),
    (fasta("NNRY", "AC"), "dna"), (fasta("AU", "AC"), "dna"), (fasta("AT", "AC"), "rna"),
    (fasta("ACD", "ACD", headers=["", "b"]), "protein"), (b">a\nAC\x00\n>b\nAC\n", "protein")])
def test_invalid_sequences(raw, kind):
    with pytest.raises(mafft.MafftError):
        mafft.validate_input(raw, {"sequence_type": kind})


def test_input_size_limits():
    for raw in [fasta(*(["A"] * 101)), fasta("A" * 5001, "A"), fasta(*(["A" * 5000] * 11)),
                fasta("AC", "AC", headers=["h" * 1001, "b"]), b">a\n" + b"\n" * 2_000_000]:
        with pytest.raises(mafft.MafftError):
            mafft.validate_input(raw, {"sequence_type": "protein"})
    assert mafft.validate_input(fasta("A", "C"), {"sequence_type": "protein"})["total_symbols"] == 2
    assert mafft.validate_input(fasta(*(["A" * 5000] * 10)), {"sequence_type": "protein"})["total_symbols"] == 50000


def test_known_synthetic_bidirectional_mapping():
    validated = mafft.validate_input(fasta("AcDE", "AcE"), {"sequence_type": "protein"})
    rows, columns, metrics = mafft._read_output(b">seq_000001\nAcDE\n>seq_000002\nAc-E\n", validated)
    assert rows[1]["alignment_to_source"] == [1, 2, None, 3]
    assert rows[1]["source_to_alignment"] == [1, 2, 4]
    assert columns[2] == {"column": 3, "gap_count": 1, "non_gap_count": 1, "counts": {"D": 1}}
    assert metrics == {"sequence_count": 2, "column_count": 4, "total_source_symbols": 7, "gap_count": 1, "gap_fraction": 0.125}


@pytest.mark.parametrize("stdout", [b">seq_000001\nAcD\n", b">seq_000002\nAcD\n>seq_000001\nAcD\n",
    b">seq_000001\nAcD\n>seq_000001\nAcD\n", b">seq_000001\nAcD\n>seq_000002\nACD\n",
    b">seq_000001\nAcD\n>seq_000002\nAc\n", b">seq_000001\nAcD-\n>seq_000002\nAcD-\n",
    b">seq_000001\nAcD\n>seq_000002\nAc*\n", b">seq_000001 extra\nAcD\n>seq_000002\nAcD\n",
    b">seq_000001\n\n>seq_000002\n\n", b"\xff", b"AcD\n", b">seq_000001\nAcDD\n>seq_000002\nAcDD\n"])
def test_corrupt_native_output_rejected(stdout):
    validated = mafft.validate_input(fasta("AcD", "AcD"), {"sequence_type": "protein"})
    with pytest.raises(mafft.MafftError):
        mafft._read_output(stdout, validated)


def test_output_cell_bound(monkeypatch):
    validated = mafft.validate_input(fasta("ACD", "ACD"), {"sequence_type": "protein"})
    monkeypatch.setattr(mafft, "MAX_CELLS", 5)
    with pytest.raises(mafft.MafftError, match="alignment cells"):
        mafft._read_output(b">seq_000001\nACD\n>seq_000002\nACD\n", validated)


@pytest.mark.parametrize("kind,sequences", [("protein", ["AcDEFGHIKLMNPQRSTVWYBzJxUo", "AcDEFGHIKLMNQRSTVWYBzJxUo", "AcDEFGHIKLMNPQASTVWYBzJxUo"]),
    ("dna", ["aCgTRYSWKMBDHVNACGT", "aCgTRYSKMBDHVNACGT", "aCgTRYSWKMBDHVNAGT"]),
    ("rna", ["aCgURYSWKMBDHVNACGU", "aCgURYSKMBDHVNACGU", "aCgURYSWKMBDHVNAGU"])])
def test_native_sequence_types_exact_export_and_maps(tmp_path, kind, sequences):
    assert mafft.tool_status()["available"]
    raw = fasta(*sequences, headers=["  duplicate 中文 ; $(whoami)  ", "duplicate second", "=1+1 literal header"])
    result = mafft.align_fasta(raw, {"sequence_type": kind}, tmp_path / "native run")
    report = result["report"]
    artifacts = {item["name"]: item for item in result["artifacts"]}
    assert len(artifacts) == 5
    assert json.loads(artifacts["msa.json"]["content"]) == report
    assert report["input"]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert report["execution"]["windows_job_kill_on_close"]
    alignment = AlignIO.read(io.StringIO(artifacts["alignment.fasta"]["content"].decode()), "fasta")
    assert [str(row.seq).replace("-", "") for row in alignment] == sequences
    assert [row.id for row in alignment] == [row["row_id"] for row in report["records"]]
    assert report["metrics"]["gap_count"] > 0
    mapping = list(csv.DictReader(io.StringIO(artifacts["position_mapping.csv"]["content"].decode())))
    assert len(mapping) == len(sequences) * report["metrics"]["column_count"]
    for row in report["records"]:
        for column, position in enumerate(row["alignment_to_source"], 1):
            if position is None:
                assert row["aligned_sequence"][column - 1] == "-"
            else:
                assert row["source_to_alignment"][position - 1] == column
                assert row["aligned_sequence"][column - 1] == row["source_sequence"][position - 1]
    for cell in mapping:
        row = report["records"][int(cell["record_index"]) - 1]
        index = int(cell["alignment_column"]) - 1
        assert cell["symbol"] == row["aligned_sequence"][index]
        position = row["alignment_to_source"][index]
        assert cell["source_position"] == ("" if position is None else str(position))
        assert cell["is_gap"] == ("true" if position is None else "false")
    metadata = list(csv.DictReader(io.StringIO(artifacts["sequence_metadata.csv"]["content"].decode())))
    assert metadata[0]["source_header"] == "  duplicate 中文 ; $(whoami)  "
    assert metadata[2]["source_header"] == "=1+1 literal header"
    assert "FFT-NS-2" in artifacts["mafft_stderr.txt"]["content"].decode()
    assert sum(c["gap_count"] for c in report["columns"]) == report["metrics"]["gap_count"]
    assert sum(sum(c["counts"].values()) for c in report["columns"]) == sum(map(len, sequences))


def test_runtime_integrity_failure(tmp_path, monkeypatch):
    # A deliberately synthetic fake runtime: mismatch must fail before execution.
    target = tmp_path / "runtime.bin"
    target.write_bytes(b"altered")
    manifest = {"native_smoke_verified": True, "runtime_files": [{"path": "runtime.bin", "sha256": "0" * 64}]}
    (tmp_path / "installation.json").write_text(json.dumps(manifest))
    monkeypatch.setattr(mafft, "TOOL_DIR", tmp_path)
    assert not mafft.tool_status()["available"]
    with pytest.raises(mafft.MafftError, match="integrity"):
        mafft.align_fasta(fasta("AC", "AC"), {"sequence_type": "protein"}, tmp_path / "job")
    assert not (tmp_path / "job").exists()


def test_native_two_single_symbol_rows_report_upstream_strategy(tmp_path):
    result = mafft.align_fasta(fasta("a", "C"), {"sequence_type": "protein"}, tmp_path)
    report = result["report"]
    assert report["parameters"]["strategy"] == "fft-ns-2"
    assert report["execution"]["reported_strategy"] == "FFT-NS-1"
    assert report["execution"]["requested_strategy"] == "FFT-NS-2"
    assert "FFT-NS-1" in report["method"]
    assert any("two input records" in warning for warning in report["warnings"])
    assert [row["aligned_sequence"].replace("-", "") for row in report["records"]] == ["a", "C"]


def test_cancel_before_execution(tmp_path):
    with pytest.raises(mafft.MafftCancelled):
        mafft.align_fasta(fasta("AC", "AC"), {"sequence_type": "protein"}, tmp_path, cancelled=lambda: True)
    assert not list(tmp_path.iterdir())


def test_child_environment_has_no_inherited_shell_hooks(tmp_path, monkeypatch):
    monkeypatch.setenv("BASH_ENV", "malicious.sh")
    monkeypatch.setenv("ENV", "malicious.sh")
    monkeypatch.setenv("MAFFT_BINARIES", "untrusted")
    environment = mafft._environment(tmp_path)
    assert "BASH_ENV" not in environment and "ENV" not in environment
    assert environment["MAFFT_BINARIES"] == "/usr/lib/mafft"
    assert environment["HOME"] == tmp_path.as_posix()
    assert str(mafft.TOOL_DIR) in environment["PATH"]


def _assert_dead(pid):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if handle:
        try:
            assert kernel.WaitForSingleObject(handle, 3000) == 0, f"Owned child {pid} remains alive"
        finally:
            kernel.CloseHandle(handle)


def _synthetic_process_tree(tmp_path):
    # Real bundled MSYS shell -> Python child -> Python grandchild. Only own PIDs.
    grandchild = tmp_path / "grandchild.py"
    grandchild.write_text("import os,time\nfrom pathlib import Path\nPath('grandchild.pid').write_text(str(os.getpid()))\ntime.sleep(30)\n")
    child = tmp_path / "child.py"
    child.write_text("import os,subprocess,sys,time\nfrom pathlib import Path\n"
                     "subprocess.Popen([sys.executable,'grandchild.py'],creationflags=subprocess.CREATE_NO_WINDOW)\n"
                     "Path('child.pid').write_text(str(os.getpid()))\ntime.sleep(30)\n")
    # Both path and command are test-owned. No uploaded content enters this script.
    script = tmp_path / "tree.sh"
    script.write_text(f"#!/bin/bash\n'{Path(sys.executable).as_posix()}' child.py\n", newline="\n")
    return [str(mafft.TOOL_DIR / "runtime/mafft-win/usr/bin/bash.exe"), "--noprofile", "--norc", "tree.sh"]


@pytest.mark.skipif(os.name != "nt", reason="Windows process-tree lifecycle")
@pytest.mark.parametrize("mode", ["cancel", "timeout"])
def test_bundled_shell_children_and_grandchildren_cleanup(tmp_path, mode):
    argv = _synthetic_process_tree(tmp_path)
    def checkpoint():
        return mode == "cancel" and (tmp_path / "child.pid").exists() and (tmp_path / "grandchild.pid").exists()
    error = mafft.MafftCancelled if mode == "cancel" else mafft.MafftError
    with pytest.raises(error):
        mafft._run(argv, tmp_path, cancelled=checkpoint, timeout=2, env=mafft._environment(tmp_path))
    for name in ("child.pid", "grandchild.pid"):
        _assert_dead(int((tmp_path / name).read_text()))


@pytest.mark.skipif(os.name != "nt", reason="Windows process-tree lifecycle")
def test_parent_hardexit_kills_bundled_shell_tree(tmp_path):
    argv = _synthetic_process_tree(tmp_path)
    parent = "\n".join(["import os", "from pathlib import Path", "from engines.msa.mafft import _run,_environment",
                        f"work=Path({str(tmp_path)!r})", "def checkpoint():",
                        "    if (work/'child.pid').exists() and (work/'grandchild.pid').exists(): os._exit(0)",
                        "    return False", f"_run({argv!r},work,cancelled=checkpoint,timeout=10,env=_environment(work))"])
    result = subprocess.run([sys.executable, "-c", parent], cwd=mafft.ROOT, timeout=15,
                            creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    for name in ("child.pid", "grandchild.pid"):
        _assert_dead(int((tmp_path / name).read_text()))
