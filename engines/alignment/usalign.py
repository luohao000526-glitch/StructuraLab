"""Native official US-align on explicitly selected protein C-alpha traces.

All temporary renumbering is reversible through SourceID records. Input reports
and uploaded original files are never mutated.
"""
from __future__ import annotations

import csv
import ctypes
from ctypes import wintypes
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import time
from typing import Callable

import gemmi
import numpy as np
from Bio.Data.PDBData import protein_letters_1to3

from engines.structure.mapping import site_identity

TOOL_VERSION = "0.1.0"
ROOT = Path(__file__).resolve().parents[2]
TOOL_DIR = Path(os.environ.get("STRUCTURALAB_TOOLS_DIR") or ROOT / "tools") / "usalign"
TIMEOUT_SECONDS = 60.0
MAX_CA = 5000
SOURCE_FIELDS = ["key", "model_id", "auth_asym_id", "label_asym_id", "auth_seq_id", "label_seq_id",
                 "insertion_code", "comp_id", "segment_index", "selected_altloc", "selected_atom_serial", "x", "y", "z", "index"]
PARAMETERS = {"mobile_model_id", "mobile_auth_asym_id", "reference_model_id", "reference_auth_asym_id",
              "atom_selection", "alignment_mode", "altloc_policy"}


class AlignmentError(ValueError):
    """Input, execution, or validated-output failure."""


class AlignmentCancelled(AlignmentError):
    """Cancellation requested; native child has been terminated before return."""


def tool_status() -> dict:
    executable = TOOL_DIR / "USalign.exe"
    result = {"available": False, "reason": "US-align native runtime is not installed or verified", "version": None,
              "executable_sha256": None, "source_url": "https://github.com/pylelab/USalign", "executable": str(executable)}
    if os.name != "nt":
        return {**result, "reason": "The bundled US-align runtime is Windows-only; this platform is not validated"}
    try:
        manifest = json.loads((TOOL_DIR / "installation.json").read_text(encoding="utf-8"))
        if not executable.is_file():
            return result
        digest = hashlib.sha256(executable.read_bytes()).hexdigest()
        if digest != manifest.get("executable_sha256") or not manifest.get("native_smoke_verified"):
            return {**result, "reason": "US-align executable integrity or native validation failed"}
        return {**result, **{key: manifest.get(key) for key in ("version", "executable_sha256", "source_url", "source_commit", "license")},
                "available": True, "reason": None}
    except (OSError, ValueError):
        return result


def _cancel(cancelled):
    if cancelled is not None and cancelled():
        raise AlignmentCancelled("Alignment cancelled")


def _select(parsed: dict, model_id: str, author_chain: str) -> dict:
    if not isinstance(model_id, str) or not isinstance(author_chain, str):
        raise AlignmentError("Model and author chain identifiers must be explicit strings")
    if model_id not in {model["model_id"] for model in parsed["models"]}:
        raise AlignmentError(f"Source model {model_id!r} does not exist")
    residues = [r for r in parsed["residues"] if r["model_id"] == model_id and r["auth_asym_id"] == author_chain]
    if not residues:
        raise AlignmentError(f"Author chain {author_chain!r} is absent from source model {model_id!r}")
    protein = [r for r in residues if r["kind"] == "polymer" and "peptide" in (r.get("polymer_type") or "").lower()]
    if len({r.get("label_asym_id") for r in protein if r.get("label_asym_id") is not None}) > 1:
        raise AlignmentError("Selected author chain contains multiple protein label chains; this version cannot concatenate them")
    if len({r.get("segment_index", 0) for r in protein}) > 1:
        raise AlignmentError("Selected author chain spans multiple PDB TER segments; choose an unambiguous single chain")
    seen = set()
    for residue in protein:
        site = site_identity(residue)
        if site in seen:
            raise AlignmentError("Selected chain has ambiguous microheterogeneous or duplicate residue identities at one site")
        seen.add(site)
    selected, warnings = [], []
    reasons = {"nonprotein_or_nonpolymer_residues": len(residues) - len(protein), "no_carbon_alpha_atom": 0,
               "no_positive_or_unknown_occupancy_CA": 0, "discarded_alternate_CA_rows": 0}
    for residue in protein:
        atoms = [atom for atom in residue["atoms"] if (atom.get("label_atom_id") or atom["name"]).strip() == "CA" and atom["element"].upper() == "C"]
        if not atoms:
            reasons["no_carbon_alpha_atom"] += 1
            continue
        alts = [atom["altloc"] for atom in atoms]
        if len(set(alts)) != len(alts):
            raise AlignmentError("Duplicate CA atom rows share the same alternative-location identifier")
        eligible = [atom for atom in atoms if atom.get("occupancy") is None or atom["occupancy"] > 0]
        if not eligible:
            reasons["no_positive_or_unknown_occupancy_CA"] += 1
            continue
        def ordering(atom):
            occupancy = atom.get("occupancy")
            alt = atom["altloc"]
            return (occupancy is None, -(occupancy or 0), 0 if alt == "" else 1 if alt == "A" else 2, alt)
        chosen = min(eligible, key=ordering)
        reasons["discarded_alternate_CA_rows"] += len(atoms) - 1
        if chosen.get("occupancy") is None and "Some selected C-alpha occupancies are unknown; known positive occupancy was preferred" not in warnings:
            warnings.append("Some selected C-alpha occupancies are unknown; known positive occupancy was preferred")
        source = {key: residue.get(key) for key in SOURCE_FIELDS[:9]}
        source["segment_index"] = residue.get("segment_index", 0)
        source.update(selected_altloc=chosen["altloc"], selected_atom_serial=chosen["serial"],
                      x=chosen["x"], y=chosen["y"], z=chosen["z"], index=len(selected) + 1)
        coords = [source[key] for key in ("x", "y", "z")]
        if not all(math.isfinite(value) and -999.999 <= value <= 9999.999 for value in coords):
            raise AlignmentError("Selected coordinates cannot be represented safely in the normalized 8.3 PDB coordinate fields")
        selected.append({"source": source, "one_letter": residue.get("one_letter", "X"), "occupancy": chosen.get("occupancy")})
    if len(selected) < 3:
        raise AlignmentError("At least three selected protein C-alpha atoms are required in each chain")
    if len(selected) > MAX_CA:
        raise AlignmentError(f"Maximum supported chain size is {MAX_CA} selected C-alpha atoms")
    coords = np.array([[r["source"][k] for k in ("x", "y", "z")] for r in selected], dtype=float)
    rounded = np.round(coords, 3)
    singular = np.linalg.svd(rounded - rounded.mean(axis=0), compute_uv=False)
    if singular[1] <= max(1e-6, singular[0] * 1e-8):
        raise AlignmentError("Selected C-alpha trace is collinear or coincident; a unique rigid transform cannot be validated")
    return {"file_id": parsed.get("file_id"), "input_sha256": parsed.get("input_sha256"), "model_id": model_id,
            "auth_asym_id": author_chain, "length": len(selected), "excluded_count": len(residues) - len(selected),
            "excluded_reasons": reasons, "selected": selected, "warnings": warnings}


def _pdb(selected: list[dict]) -> str:
    lines = ["REMARK 900 DERIVED NORMALIZED CA TRACE; ORIGINAL IDS ARE IN ALIGNMENT REPORT"]
    for record in selected:
        source = record["source"]
        comp = protein_letters_1to3.get(record["one_letter"], {"U": "SEC", "O": "PYL", "B": "ASX", "Z": "GLX"}.get(record["one_letter"], "UNK"))
        i = source["index"]
        lines.append(f"ATOM  {i:5d}  CA  {comp:>3} A{i:4d}    {source['x']:8.3f}{source['y']:8.3f}{source['z']:8.3f}{1.0:6.2f}{0.0:6.2f}           C  ")
    return "\n".join([*lines, "TER", "END", ""])


class _WindowsJob:
    """Kill the one owned native child if this API process closes/exits abruptly."""
    def __init__(self, process):
        self.handle = None
        if os.name != "nt":
            return
        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD), ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]
        class Counters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_ulonglong) for name in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount", "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]
        class Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", Counters), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        self.kernel.CreateJobObjectW.restype = wintypes.HANDLE
        self.kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        self.kernel.SetInformationJobObject.restype = wintypes.BOOL
        self.kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self.kernel.AssignProcessToJobObject.restype = wintypes.BOOL
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.handle = self.kernel.CreateJobObjectW(None, None)
        if not self.handle:
            raise AlignmentError("Cannot create Windows process job")
        info = Extended()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.kernel.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info)) or not self.kernel.AssignProcessToJobObject(self.handle, wintypes.HANDLE(int(process._handle))):
            error = ctypes.get_last_error()
            self.close()
            raise AlignmentError(f"Cannot protect US-align with a Windows process job (error {error})")

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle)
            self.handle = None


def _resume_owned_process(process):
    if os.name == "nt":
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
        ntdll.NtResumeProcess.restype = wintypes.LONG
        status = ntdll.NtResumeProcess(wintypes.HANDLE(int(process._handle)))
        if status < 0:
            raise AlignmentError(f"Cannot resume the protected US-align process (NTSTATUS {status})")


def _run(argv: list[str], work_dir: Path, cancelled=None, timeout: float = TIMEOUT_SECONDS) -> tuple[str, str, dict]:
    _cancel(cancelled)
    started = time.monotonic()
    process = job = None
    out_path, err_path = work_dir / "stdout.txt", work_dir / "stderr.txt"
    try:
        with out_path.open("xb") as stdout, err_path.open("xb") as stderr:
            process = subprocess.Popen(argv, cwd=work_dir, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                       shell=False, creationflags=(subprocess.CREATE_NO_WINDOW | 0x00000004) if os.name == "nt" else 0)
            job = _WindowsJob(process)
            _resume_owned_process(process)
            while process.poll() is None:
                _cancel(cancelled)
                if time.monotonic() - started > timeout:
                    raise AlignmentError(f"US-align exceeded the {timeout:g} second runtime limit")
                time.sleep(0.04)
            _cancel(cancelled)
        if out_path.stat().st_size > 2_000_000 or err_path.stat().st_size > 2_000_000:
            raise AlignmentError("US-align output exceeded the bounded log size")
        out = out_path.read_text(encoding="utf-8", errors="replace")
        err = err_path.read_text(encoding="utf-8", errors="replace")
        if process.returncode != 0:
            raise AlignmentError(f"US-align exited with code {process.returncode}: {(err or out)[-1200:]}")
        return out, err, {"argv": argv, "exit_code": process.returncode, "elapsed_seconds": time.monotonic() - started,
                          "timeout_seconds": timeout, "windows_job_kill_on_close": os.name == "nt"}
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
        if job is not None:
            job.close()


def _read_result(stdout: str, matrix: str, mobile: dict, reference: dict) -> tuple[dict, dict, dict, list]:
    lengths = []
    for role in (1, 2):
        match = re.search(rf"Length of Structure_{role}:\s*(\d+)\s+residues", stdout)
        if not match:
            raise AlignmentError("US-align output lacks selected structure lengths")
        lengths.append(int(match.group(1)))
    if lengths != [mobile["length"], reference["length"]]:
        raise AlignmentError("US-align input lengths disagree with the recorded selection")
    summary = re.search(r"Aligned length=\s*(\d+),\s*RMSD=\s*([\d.eE+-]+),\s*Seq_ID=n_identical/n_aligned=\s*([\d.eE+-]+)", stdout)
    if not summary:
        raise AlignmentError("US-align output lacks alignment metrics")
    aligned, rmsd, identity = int(summary.group(1)), float(summary.group(2)), float(summary.group(3))
    scores = []
    for role in (1, 2):
        match = re.search(rf"TM-score=\s*([\d.eE+-]+)\s*\(normalized by length of Structure_{role}:\s*L=(\d+)", stdout)
        if not match or int(match.group(2)) != lengths[role - 1]:
            raise AlignmentError("US-align output lacks a correctly normalized TM-score")
        scores.append(float(match.group(1)))
    if not all(math.isfinite(v) for v in [rmsd, identity, *scores]) or rmsd < 0 or not 0 <= identity <= 1 or any(not 0 <= score <= 1.00001 for score in scores):
        raise AlignmentError("US-align returned invalid metric values")
    lines = stdout.splitlines()
    header = next((i for i, line in enumerate(lines) if 'denotes residue pairs' in line and 'other aligned residues' in line), None)
    if header is None or len(lines) <= header + 3:
        raise AlignmentError("US-align output lacks full residue correspondence")
    seq1, markers, seq2 = lines[header + 1], lines[header + 2], lines[header + 3]
    if len(seq1) != len(seq2) or len(markers) > len(seq1) or not re.fullmatch(r"[A-Z-]+", seq1) or not re.fullmatch(r"[A-Z-]+", seq2):
        raise AlignmentError("US-align output has malformed alignment strings")
    markers = markers.ljust(len(seq1))
    for seq, selection in [(seq1, mobile), (seq2, reference)]:
        expected = "".join(record["one_letter"] if record["one_letter"] != "J" else "X" for record in selection["selected"])
        if seq.replace("-", "") != expected:
            raise AlignmentError("Alignment strings do not consume the exact selected residue sequence")
    rows = re.findall(r"^\s*([012])\s+([-+\d.eE]+)\s+([-+\d.eE]+)\s+([-+\d.eE]+)\s+([-+\d.eE]+)\s*$", matrix, flags=re.M)
    if len(rows) != 3 or {row[0] for row in rows} != {"0", "1", "2"}:
        raise AlignmentError("US-align rotation matrix is missing or malformed")
    rows = sorted(rows)
    translation = np.array([float(row[1]) for row in rows])
    rotation = np.array([[float(v) for v in row[2:]] for row in rows])
    if not np.isfinite(rotation).all() or not np.isfinite(translation).all() or not np.allclose(rotation @ rotation.T, np.eye(3), atol=1e-6) or abs(np.linalg.det(rotation) - 1) > 1e-6:
        raise AlignmentError("Returned transform is not a finite proper rigid rotation")
    pairs, i, j = [], 0, 0
    for a, marker, b in zip(seq1, markers, seq2):
        if a != "-":
            i += 1
        if b != "-":
            j += 1
        if a == "-" or b == "-":
            if marker.strip():
                raise AlignmentError("Alignment marker occurs at a gap")
            continue
        if marker not in {":", "."}:
            raise AlignmentError("Aligned residues lack an explicit correspondence marker")
        left, right = mobile["selected"][i - 1]["source"], reference["selected"][j - 1]["source"]
        p = np.array([left[k] for k in ("x", "y", "z")])
        q = np.array([right[k] for k in ("x", "y", "z")])
        pairs.append({"mobile": left, "reference": right, "distance_angstrom": float(np.linalg.norm(rotation @ p + translation - q))})
    if len(pairs) != aligned or not pairs:
        raise AlignmentError("Reported aligned length disagrees with residue correspondence")
    recomputed = math.sqrt(sum(pair["distance_angstrom"] ** 2 for pair in pairs) / len(pairs))
    return ({"aligned_length": aligned, "rmsd_angstrom": rmsd, "recomputed_rmsd_angstrom": recomputed,
             "tm_score_mobile": scores[0], "tm_score_reference": scores[1], "sequence_identity": identity},
            {"rotation": rotation.tolist(), "translation": translation.tolist(), "convention": "mobile to reference: column q = R*p + t; row-array q = p@R.T + t"},
            {"mobile": seq1, "reference": seq2, "markers": markers}, pairs)


def _overlay(mobile, reference, transform) -> bytes:
    doc = gemmi.cif.Document()
    block = doc.add_new_block("StructuraLab_derived_CA_alignment")
    block.set_pair("_struct.title", gemmi.cif.quote("Derived renumbered C-alpha traces: M transformed mobile, R reference; source identifiers in alignment.json"))
    entity = block.init_loop("_entity.", ["id", "type", "pdbx_description"])
    selections = [(mobile, "M", "1"), (reference, "R", "2")]
    for _, _, eid in selections:
        entity.add_row([eid, "polymer", gemmi.cif.quote("derived selected C-alpha trace")])
    asym = block.init_loop("_struct_asym.", ["id", "entity_id"])
    for _, chain, eid in selections:
        asym.add_row([chain, eid])
    poly = block.init_loop("_entity_poly.", ["entity_id", "type", "pdbx_seq_one_letter_code_can"])
    for selection, _, eid in selections:
        poly.add_row([eid, gemmi.cif.quote("polypeptide(L)"), gemmi.cif.quote("".join(row["one_letter"] for row in selection["selected"]))])
    sequence = block.init_loop("_entity_poly_seq.", ["entity_id", "num", "mon_id", "hetero"])
    for selection, _, eid in selections:
        for row in selection["selected"]:
            sequence.add_row([eid, str(row["source"]["index"]), protein_letters_1to3.get(row["one_letter"], "UNK"), "n"])
    atoms = block.init_loop("_atom_site.", ["group_PDB", "id", "type_symbol", "label_atom_id", "label_alt_id", "label_comp_id", "label_asym_id", "label_entity_id", "label_seq_id", "pdbx_PDB_ins_code", "Cartn_x", "Cartn_y", "Cartn_z", "occupancy", "B_iso_or_equiv", "auth_seq_id", "auth_comp_id", "auth_asym_id", "auth_atom_id", "pdbx_PDB_model_num"])
    rotation, translation = np.array(transform["rotation"]), np.array(transform["translation"])
    serial = 0
    for selection, chain, eid in selections:
        for row in selection["selected"]:
            source = row["source"]
            comp = protein_letters_1to3.get(row["one_letter"], "UNK")
            index = str(source["index"])
            xyz = np.array([source[k] for k in ("x", "y", "z")])
            if chain == "M":
                xyz = rotation @ xyz + translation
            serial += 1
            atoms.add_row(["ATOM", str(serial), "C", "CA", ".", comp, chain, eid, index, "?", *[f"{value:.8f}" for value in xyz], "1.0", "0.0", index, comp, chain, "CA", "1"])
    return doc.as_string().encode("utf-8")


def align_structures(mobile: dict, reference: dict, parameters: dict, work_dir: Path,
                     cancelled: Callable[[], bool] | None = None) -> dict:
    """Run native alignment; AlignmentCancelled guarantees the owned child stopped."""
    if set(parameters) - PARAMETERS or not PARAMETERS.issubset(parameters):
        raise AlignmentError("Alignment requires all explicit selection parameters and no extra options")
    if parameters["atom_selection"] != "CA" or parameters["alignment_mode"] != "rigid" or parameters["altloc_policy"] != "highest_occupancy":
        raise AlignmentError("Only rigid CA alignment with highest_occupancy selection is supported")
    _cancel(cancelled)
    left = _select(mobile, parameters["mobile_model_id"], parameters["mobile_auth_asym_id"])
    right = _select(reference, parameters["reference_model_id"], parameters["reference_auth_asym_id"])
    status = tool_status()
    if not status["available"]:
        raise AlignmentError(status["reason"])
    work_dir = Path(work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    paths = [work_dir / "mobile_ca.pdb", work_dir / "reference_ca.pdb"]
    for path, selection in zip(paths, [left, right]):
        with path.open("x", encoding="ascii", newline="\n") as handle:
            handle.write(_pdb(selection["selected"]))
    argv = [status["executable"], str(paths[0]), str(paths[1]), "-mol", "prot", "-mm", "0", "-ter", "2", "-split", "2", "-atom", " CA ", "-het", "0", "-outfmt", "0", "-m", str(work_dir / "matrix.txt")]
    stdout, stderr, execution = _run(argv, work_dir, cancelled)
    _cancel(cancelled)
    try:
        matrix = (work_dir / "matrix.txt").read_text(encoding="utf-8")
    except OSError as exc:
        raise AlignmentError("US-align did not produce its rigid transformation matrix") from exc
    metrics, transform, alignment, pairs = _read_result(stdout, matrix, left, right)
    warnings = list(dict.fromkeys([*left["warnings"], *right["warnings"]]))
    if stderr.strip():
        warnings.append("US-align stderr: " + stderr.strip()[:2000])
    if abs(metrics["rmsd_angstrom"] - metrics["recomputed_rmsd_angstrom"]) > 0.02:
        warnings.append("Tool-reported RMSD differs from recomputation under the exported TM-score transform; both are retained with distinct definitions")
    report = {"schema_version": "1", "method": "Official US-align rigid sequence-independent protein structure alignment of explicitly selected C-alpha traces",
              "tool": {"name": "US-align", "wrapper_version": TOOL_VERSION, **{k: v for k, v in status.items() if k not in {"available", "reason", "executable"}}},
              "selection_policy": {"atom_selection": "CA", "alignment_mode": "rigid", "altloc_policy": "highest_occupancy", "occupancy": "highest positive; unknown after known positive; zero/negative excluded", "ties": "blank, A, then lexical altloc", "minimum_CA": 3, "maximum_CA": MAX_CA, "scratch_coordinate_precision_angstrom": 0.001, "temporary_numbering": "derived chain A, contiguous 1-based indices; full original SourceIDs retained"},
              "mobile": {k: v for k, v in left.items() if k not in {"warnings", "selected"}},
              "reference": {k: v for k, v in right.items() if k not in {"warnings", "selected"}},
              "metrics": metrics, "transform": transform, "alignment": alignment, "pairs": pairs,
              "selected_atoms": {"mobile": [r["source"] for r in left["selected"]], "reference": [r["source"] for r in right["selected"]]},
              "warnings": warnings, "limitations": ["C-alpha-only derived alignment; not a full-atom quality, binding, activity or homology assessment", "Both TM-scores use the respective selected trace lengths; missing/unselected residues are excluded", "US-align optimizes TM-score; tool-reported fitting RMSD and RMSD under the exported transform can differ", "Scratch coordinates are quantized to 0.001 angstrom; recomputed distances and overlay use original selected coordinates", "Overlay chains M/R and residue numbers are derived; original source identifiers are retained in the report and mapping"],
              "execution": {**execution, "input_ca_sha256": [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths], "stderr": stderr}}
    buffer = io.StringIO(newline="")
    fieldnames = [f"{role}_{field}" for role in ("mobile", "reference") for field in SOURCE_FIELDS] + ["distance_angstrom"]
    writer = csv.DictWriter(buffer, fieldnames=fieldnames)
    writer.writeheader()
    for pair in pairs:
        writer.writerow({**{f"{role}_{key}": pair[role][key] for role in ("mobile", "reference") for key in SOURCE_FIELDS}, "distance_angstrom": pair["distance_angstrom"]})
    def encoded(value):
        return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    _cancel(cancelled)
    return {"report": report, "artifacts": [
        {"name": "alignment.json", "content": encoded(report), "media_type": "application/json"},
        {"name": "residue_pairs.csv", "content": buffer.getvalue().encode("utf-8-sig"), "media_type": "text/csv"},
        {"name": "usalign_stdout.txt", "content": stdout.encode("utf-8"), "media_type": "text/plain"},
        {"name": "transform.json", "content": encoded({**transform, "raw_usalign_matrix": matrix}), "media_type": "application/json"},
        {"name": "overlay.cif", "content": _overlay(left, right, transform), "media_type": "chemical/x-mmcif"}]}
