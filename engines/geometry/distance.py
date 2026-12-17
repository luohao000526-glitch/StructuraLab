"""Two explicit source atoms, one source model, Cartesian Euclidean distance."""
from __future__ import annotations
import csv
import io
import json
import math
from pathlib import Path
from .source import DistanceCancelled, DistanceError, MAX_ATOMS, MAX_INPUT_BYTES, checkpoint, load_atoms

TOOL_VERSION = "0.1.0"
METHOD = {"name": "Euclidean distance between two source atom coordinates", "coordinate_basis": "source_cartesian",
          "units": "angstrom", "formula": "sqrt((x_b-x_a)^2 + (y_b-y_a)^2 + (z_b-z_a)^2)",
          "numeric_method": "Python math.dist on parsed source binary64 coordinates; no display rounding",
          "periodic": False, "transform_applied": False, "assembly_expanded": False,
          "altloc_policy": "explicit source rows; no occupancy selection or averaging"}
LIMITATIONS = ["Distance alone does not establish a chemical bond, interaction, activity or function.",
               "Coordinates are the original deposited/model coordinates; no periodic minimum image, symmetry or biological assembly is applied.",
               "Alternative-location records are selected explicitly and are not assumed to coexist.",
               "Reported numeric precision is computational precision, not experimental positional accuracy.",
               "The dedicated measurement display is not part of saved view schema 1 or its PNG/JSON exports."]
CSV_COLUMNS = ["endpoint", "input_sha256", "input_format", "parser_version", "tool_id", "tool_version",
               "source_atom_index", "source_row", "source_row_kind", "model_id", "model_index", "chain_key", "residue_key",
               "segment_index", "serial", "group_pdb", "kind", "auth_asym_id", "label_asym_id", "auth_seq_id", "label_seq_id",
               "insertion_code", "comp_id", "auth_comp_id", "label_comp_id", "name", "auth_atom_id", "label_atom_id", "altloc", "element",
               "x", "y", "z", "raw_x", "raw_y", "raw_z", "source_fields_json"]


def _parameters(parameters: dict) -> dict:
    if not isinstance(parameters, dict) or set(parameters) != {"model_id", "atom_a_index", "atom_b_index"}:
        raise DistanceError("Parameters must contain exactly model_id, atom_a_index and atom_b_index")
    model = parameters["model_id"]
    if not isinstance(model, str) or not 1 <= len(model) <= 200:
        raise DistanceError("model_id must be an exact nonempty source model identifier")
    for key in ("atom_a_index", "atom_b_index"):
        if type(parameters[key]) is not int or not 1 <= parameters[key] <= MAX_ATOMS:
            raise DistanceError(f"{key} must be a source atom index integer in [1, {MAX_ATOMS}]")
    if parameters["atom_a_index"] == parameters["atom_b_index"]:
        raise DistanceError("Select two different source atom records")
    return {key: parameters[key] for key in ("model_id", "atom_a_index", "atom_b_index")}


def _select(source: dict, parameters: dict):
    if parameters["model_id"] not in {model["model_id"] for model in source["models"]}:
        raise DistanceError("Selected source model does not exist")
    pair = []
    for key in ("atom_a_index", "atom_b_index"):
        index = parameters[key]
        if index > len(source["atoms"]):
            raise DistanceError(f"{key} does not identify an existing source atom")
        atom = source["atoms"][index - 1]
        if atom["source_atom_index"] != index or atom["model_id"] != parameters["model_id"]:
            raise DistanceError("Both selected atoms must belong to the same explicitly selected source model")
        pair.append(atom)
    return pair


def inspect_structure(content: bytes, format: str) -> dict:
    """Stable directory scoped by the exact source SHA-256; no guessed IDs."""
    source = load_atoms(content, format)
    return {**source, "atoms": [{key: value for key, value in atom.items() if key not in {"source_fields", "raw_coordinates"}}
                                for atom in source["atoms"]]}


def validate_input(content: bytes, format: str, parameters: dict) -> dict:
    canonical = _parameters(parameters)
    _select(load_atoms(content, format), canonical)
    return canonical


def measure_distance(content: bytes, format: str, parameters: dict, out_dir: str | Path, cancelled=None) -> dict:
    canonical = _parameters(parameters)
    source = load_atoms(content, format, cancelled)
    atom_a, atom_b = _select(source, canonical)
    checkpoint(cancelled)
    a, b = [atom_a[axis] for axis in "xyz"], [atom_b[axis] for axis in "xyz"]
    delta = dict(zip("xyz", (right - left for left, right in zip(a, b))))
    distance = math.dist(a, b)
    if not math.isfinite(distance) or not all(math.isfinite(value) for value in delta.values()):
        raise DistanceError("Coordinate differences or distance exceed finite numeric range")
    warnings = []
    if atom_a["altloc"] and atom_b["altloc"] and atom_a["altloc"] != atom_b["altloc"]:
        warnings.append("The selected atoms have different nonempty alternate-location labels; these conformations may not coexist.")
    model = next(model for model in source["models"] if model["model_id"] == canonical["model_id"])
    if not model["viewer_compatible"]:
        warnings.append(model["viewer_unavailable_reason"])
    report = {"schema_version": 1, "tool": {"id": "atom_distance", "version": TOOL_VERSION},
              "parser_version": source["parser_version"], "input": source["input"], "parameters": canonical,
              "source_index_basis": source["index_basis"], "model": model, "atom_a": atom_a, "atom_b": atom_b,
              "delta": delta, "distance_angstrom": distance, "method": dict(METHOD),
              "warnings": warnings, "source_warnings": source["warnings"], "limitations": list(LIMITATIONS)}
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for endpoint, atom in (("A", atom_a), ("B", atom_b)):
        writer.writerow({**atom, "endpoint": endpoint, "input_sha256": source["input"]["sha256"], "input_format": source["input"]["format"],
                         "parser_version": source["parser_version"], "tool_id": "atom_distance", "tool_version": TOOL_VERSION,
                         **{"raw_" + axis: atom["raw_coordinates"][axis] for axis in "xyz"},
                         "source_fields_json": json.dumps(atom["source_fields"], ensure_ascii=False, separators=(",", ":"))})
    artifacts = [{"name": "distance.json", "media_type": "application/json", "content": json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")},
                 {"name": "selected_atoms.csv", "media_type": "text/csv", "content": buffer.getvalue().encode("utf-8-sig")}]
    checkpoint(cancelled)
    # The worker owns output publication/rollback. No external process or
    # source-path re-read is involved; out_dir reserves the shared interface.
    return {"report": report, "artifacts": artifacts}
