"""Real native US-align and explicitly synthetic software edge cases."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import time
import os
import subprocess
import ctypes
from ctypes import wintypes

import numpy as np
import pytest
import gemmi

from engines.alignment.usalign import AlignmentCancelled, AlignmentError, _run, _select, align_structures, tool_status
from engines.structure.parser import parse_structure

FIXTURES = Path(__file__).parent / "fixtures"
PARAMS = {"mobile_model_id": "1", "mobile_auth_asym_id": "A", "reference_model_id": "1", "reference_auth_asym_id": "A", "atom_selection": "CA", "alignment_mode": "rigid", "altloc_policy": "highest_occupancy"}


@pytest.fixture
def crambin():
    result = parse_structure(FIXTURES / "1CRN.cif", "cif")
    result.update(file_id="synthetic-test-input-id", input_sha256="test-input-not-uploaded")
    return result


def native_required():
    assert tool_status()["available"], "Native US-align must be installed and validated for this release gate"


def test_native_self_crossformat_and_artifacts(crambin, tmp_path):
    native_required()
    original = json.dumps(crambin, sort_keys=True)
    pdb = parse_structure(FIXTURES / "1CRN.pdb", "pdb")
    result = align_structures(crambin, pdb, PARAMS, tmp_path)
    report = result["report"]
    assert report["metrics"]["aligned_length"] == 46
    assert report["metrics"]["tm_score_mobile"] == report["metrics"]["tm_score_reference"] == pytest.approx(1)
    assert report["metrics"]["recomputed_rmsd_angstrom"] < 1e-5
    assert json.dumps(crambin, sort_keys=True) == original
    assert report["pairs"][0]["mobile"]["label_seq_id"] == "1"
    assert report["pairs"][0]["reference"]["label_seq_id"] is None
    artifacts = {item["name"]: item for item in result["artifacts"]}
    assert set(artifacts) == {"alignment.json", "residue_pairs.csv", "usalign_stdout.txt", "transform.json", "overlay.cif"}
    overlay = gemmi.cif.read_string(artifacts["overlay.cif"]["content"].decode()).sole_block()
    assert len(overlay.find_values("_atom_site.id")) == 92
    assert set(overlay.find_values("_atom_site.auth_asym_id")) == {"M", "R"}
    assert "raw_usalign_matrix" in json.loads(artifacts["transform.json"]["content"])


def test_native_known_rigid_transform(crambin, tmp_path):
    native_required()
    mobile = deepcopy(crambin)
    rotation = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]])
    translation = np.array([25, -14, 7])
    for residue in mobile["residues"]:
        for atom in residue["atoms"]:
            coords = rotation @ np.array([atom[k] for k in ("x", "y", "z")]) + translation
            atom.update(zip(("x", "y", "z"), coords.tolist()))
    report = align_structures(mobile, crambin, PARAMS, tmp_path)["report"]
    assert np.allclose(report["transform"]["rotation"], rotation.T, atol=1e-6)
    assert np.allclose(report["transform"]["translation"], -rotation.T @ translation, atol=1e-5)
    assert report["metrics"]["recomputed_rmsd_angstrom"] < 1e-5


def test_native_unequal_length_normalizations(crambin, tmp_path):
    native_required()
    reference = deepcopy(crambin)
    reference["residues"] = reference["residues"][5:-5]
    report = align_structures(crambin, reference, PARAMS, tmp_path)["report"]
    assert report["mobile"]["length"] == 46 and report["reference"]["length"] == 36
    assert report["metrics"]["aligned_length"] == 36
    assert report["metrics"]["tm_score_reference"] == pytest.approx(1)
    assert report["metrics"]["tm_score_mobile"] == pytest.approx(36 / 46, abs=1e-5)


def test_native_distinct_nmr_models(tmp_path):
    native_required()
    parsed = parse_structure(FIXTURES / "1D3Z.cif", "cif")
    report = align_structures(parsed, parsed, {**PARAMS, "reference_model_id": "2"}, tmp_path)["report"]
    assert report["mobile"]["length"] == report["reference"]["length"] == 76
    assert 0 < report["metrics"]["recomputed_rmsd_angstrom"] < 5
    assert all(pair["mobile"]["model_id"] == "1" and pair["reference"]["model_id"] == "2" for pair in report["pairs"])


def test_selection_occupancy_and_altloc_order(crambin):
    residue = crambin["residues"][0]
    ca = next(atom for atom in residue["atoms"] if atom["name"] == "CA")
    ca.update(altloc="A", occupancy=0.5)
    other = deepcopy(ca)
    other.update(altloc="B", occupancy=0.8, serial="999")
    residue["atoms"].append(other)
    selected = _select(crambin, "1", "A")
    assert selected["selected"][0]["source"]["selected_altloc"] == "B"
    other["occupancy"] = 0.5
    assert _select(crambin, "1", "A")["selected"][0]["source"]["selected_altloc"] == "A"
    other["altloc"] = ""
    assert _select(crambin, "1", "A")["selected"][0]["source"]["selected_altloc"] == ""


def test_zero_occupancy_excluded_unknown_warned(crambin):
    ca1 = next(atom for atom in crambin["residues"][0]["atoms"] if atom["name"] == "CA")
    ca2 = next(atom for atom in crambin["residues"][1]["atoms"] if atom["name"] == "CA")
    ca1["occupancy"], ca2["occupancy"] = 0, None
    selected = _select(crambin, "1", "A")
    assert selected["length"] == 45 and selected["excluded_count"] == 1
    assert selected["warnings"]


@pytest.mark.parametrize("change", ["microheterogeneity", "label_chain", "segment", "duplicate_ca", "too_short", "collinear"])
def test_ambiguous_or_degenerate_selection_rejected(crambin, change):
    if change == "microheterogeneity":
        extra = deepcopy(crambin["residues"][0]); extra["key"] += "alt"; extra["comp_id"] = "ALA"; crambin["residues"].append(extra)
    elif change == "label_chain":
        crambin["residues"][0]["label_asym_id"] = "SECOND"
    elif change == "segment":
        crambin["residues"][0]["segment_index"] = 7
    elif change == "duplicate_ca":
        crambin["residues"][0]["atoms"].append(deepcopy(next(atom for atom in crambin["residues"][0]["atoms"] if atom["name"] == "CA")))
    elif change == "too_short":
        crambin["residues"] = crambin["residues"][:2]
    else:
        for i, residue in enumerate(crambin["residues"]):
            for atom in residue["atoms"]:
                atom.update(x=float(i), y=0.0, z=0.0)
    with pytest.raises(AlignmentError):
        _select(crambin, "1", "A")


def test_explicit_selection_and_supported_parameters(crambin, tmp_path):
    with pytest.raises(AlignmentError):
        _select(crambin, "7", "A")
    with pytest.raises(AlignmentError):
        _select(crambin, "1", "absent")
    with pytest.raises(AlignmentError):
        align_structures(crambin, crambin, {**PARAMS, "shell": "anything"}, tmp_path)


def test_cancel_before_native_process(crambin, tmp_path):
    with pytest.raises(AlignmentCancelled):
        align_structures(crambin, crambin, PARAMS, tmp_path, cancelled=lambda: True)


def test_owned_process_cancel_and_timeout(tmp_path):
    started = time.monotonic()
    with pytest.raises(AlignmentCancelled):
        _run([sys.executable, "-c", "import time; time.sleep(15)"], tmp_path, cancelled=lambda: time.monotonic() - started > 0.15)
    assert time.monotonic() - started < 3
    other = tmp_path / "timeout"; other.mkdir()
    with pytest.raises(AlignmentError, match="runtime limit"):
        _run([sys.executable, "-c", "import time; time.sleep(15)"], other, timeout=0.15)


def test_owned_process_nonzero_exit(tmp_path):
    with pytest.raises(AlignmentError, match="code 3"):
        _run([sys.executable, "-c", "raise SystemExit(3)"], tmp_path)


@pytest.mark.skipif(os.name != "nt", reason="Windows job-object lifecycle")
def test_parent_hardexit_closes_job_and_kills_owned_child(tmp_path):
    pid_path = tmp_path / "owned-child.pid"
    child_script = f"import os,time; from pathlib import Path; Path({str(pid_path)!r}).write_text(str(os.getpid())); time.sleep(30)"
    parent_script = "\n".join([
        "import os,sys", "from pathlib import Path", "from engines.alignment.usalign import _run",
        f"pid_path=Path({str(pid_path)!r})", "def checkpoint():", "    if pid_path.exists(): os._exit(0)", "    return False",
        f"_run([sys.executable,'-c',{child_script!r}],Path({str(tmp_path)!r}),checkpoint)",
    ])
    completed = subprocess.run([sys.executable, "-B", "-c", parent_script], cwd=Path(__file__).resolve().parents[1], timeout=10,
                               creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True, text=True)
    assert completed.returncode == 0, completed.stderr
    pid = int(pid_path.read_text())
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]; kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]; kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x00100000, False, pid)
    if handle:
        try:
            assert kernel.WaitForSingleObject(handle, 3000) == 0
        finally:
            kernel.CloseHandle(handle)
