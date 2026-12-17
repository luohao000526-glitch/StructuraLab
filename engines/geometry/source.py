"""Exact source identities; coordinate parsing remains in engines.structure.

Indices are 1-based over all coordinate rows, including every model/altloc.
They are not atom serials, residue indices or Mol* atomic-unit-order indices.
"""
from __future__ import annotations
import hashlib
import json
from collections import Counter
import gemmi
from engines.structure.parser import PARSER_VERSION, _parse_cif, _parse_pdb

MAX_INPUT_BYTES = 25 * 1024 * 1024
MAX_ATOMS = 100000


class DistanceError(ValueError):
    """Invalid source geometry or explicit atom selection."""


class DistanceCancelled(DistanceError):
    """A cooperative cancellation checkpoint was reached."""


def checkpoint(cancelled):
    if cancelled is not None and cancelled():
        raise DistanceCancelled("Atom distance calculation cancelled")


def _value(token):
    return None if token is None or gemmi.cif.is_null(token) else gemmi.cif.as_string(token)


def load_atoms(content: bytes, format: str, cancelled=None) -> dict:
    checkpoint(cancelled)
    if not isinstance(content, bytes) or not content:
        raise DistanceError("Structure input must be nonempty original bytes")
    if len(content) > MAX_INPUT_BYTES:
        raise DistanceError("Atom distance input exceeds 25 MiB")
    if format not in {"pdb", "cif", "mmcif"}:
        raise DistanceError("Atom distance supports original PDB or mmCIF only")
    fmt = "pdb" if format == "pdb" else "cif"
    try:
        text = content.decode("utf-8-sig")
    except UnicodeError as exc:
        raise DistanceError("Structure must be UTF-8 or ASCII text") from exc
    if any(ord(char) < 32 and char not in "\r\n\t" for char in text):
        raise DistanceError("Structure contains binary/control characters")
    lines = text.splitlines() if fmt == "pdb" else None
    table = None
    try:
        if fmt == "pdb":
            count = sum(line[:6] in {"ATOM  ", "HETATM"} for line in lines)
        else:
            document = gemmi.cif.read_string(text, check_level=2)
            if len(document) != 1:
                raise DistanceError("Exactly one mmCIF coordinate data block is required")
            table = document.sole_block().find_mmcif_category("_atom_site.")
            count = len(table)
        if count > MAX_ATOMS:
            raise DistanceError("Atom distance supports at most 100,000 source atom rows")
        parsed = _parse_pdb(text) if fmt == "pdb" else _parse_cif(text)
    except (ValueError, RuntimeError) as exc:
        raise DistanceError(str(exc)) from exc
    checkpoint(cancelled)
    rows = sorted(((atom["source_row"], residue, atom) for residue in parsed["residues"]
                   for atom in residue["atoms"]), key=lambda item: item[0])
    if len(rows) != count or len({row[0] for row in rows}) != count:
        raise DistanceError("Parser source rows disagree with original coordinate rows")
    model_indices = {model["model_id"]: model["index"] for model in parsed["models"]}
    fields = [tag.casefold().split(".", 1)[1] for tag in table.tags] if table is not None else []
    atoms, runs = [], []
    for index, (source_row, residue, atom) in enumerate(rows, 1):
        if index % 1024 == 0:
            checkpoint(cancelled)
        model_id = residue["model_id"]
        if not runs or runs[-1] != model_id:
            runs.append(model_id)
        item = {key: residue.get(key) for key in (
            "model_id", "auth_asym_id", "label_asym_id", "auth_seq_id", "label_seq_id",
            "insertion_code", "comp_id", "auth_comp_id", "label_comp_id", "segment_index", "group_pdb", "kind", "entity_id")}
        item.update({key: atom.get(key) for key in (
            "serial", "name", "auth_atom_id", "label_atom_id", "altloc", "element", "element_inferred",
            "occupancy", "b_factor", "x", "y", "z")})
        item.update(source_atom_index=index, source_row=source_row,
                    source_row_kind="pdb_line" if fmt == "pdb" else "atom_site_row",
                    model_index=model_indices[model_id], residue_key=residue["key"])
        item["chain_key"] = json.dumps([model_id, item["auth_asym_id"], item["label_asym_id"], item["segment_index"]],
                                       ensure_ascii=False, separators=(",", ":"))
        _attach_source(item, atom, residue, source_row, fmt, fields, table, lines)
        atoms.append(item)
    # Mol* groups contiguous CIF model runs. Never advertise a wrong frame.
    interleaved = any(count > 1 for count in Counter(runs).values())
    models = [{"model_id": model["model_id"], "model_index": model["index"], "atom_count": model["atom_count"],
               "viewer_compatible": not interleaved,
               "viewer_unavailable_reason": "Source model rows are interleaved; exact Mol* frame mapping is unavailable" if interleaved else None}
              for model in parsed["models"]]
    checkpoint(cancelled)
    return {"schema_version": 1, "parser_version": PARSER_VERSION,
            "input": {"sha256": hashlib.sha256(content).hexdigest(), "format": fmt, "size": len(content), "atom_count": count},
            "index_basis": "1-based coordinate-row order across the entire source file, including all models and alternate locations",
            "models": models, "atoms": atoms, "warnings": parsed["warnings"]}


def _attach_source(item, atom, residue, source_row, fmt, fields, table, lines):
    if fmt == "cif":
        source_fields = dict(zip(fields, table[source_row - 1]))
        # Per-atom names can differ even when parser residues group rows.
        for key in ("auth_comp_id", "label_comp_id", "auth_atom_id", "label_atom_id"):
            item[key] = _value(source_fields.get(key))
        item["raw_coordinates"] = {axis: source_fields["cartn_" + axis] for axis in "xyz"}
        item["source_fields"] = source_fields
    else:
        line = lines[source_row - 1]
        item["auth_atom_id"] = atom["name"]
        item["auth_comp_id"] = residue["comp_id"]
        item["raw_coordinates"] = dict(zip("xyz", (line[30:38], line[38:46], line[46:54])))
        item["source_fields"] = {"record": line[:6], "serial": line[6:11], "atom_name": line[12:16],
                                 "altloc": line[16:17], "comp_id": line[17:20], "chain_id": line[21:22],
                                 "seq_id": line[22:26], "insertion_code": line[26:27],
                                 "x": line[30:38], "y": line[38:46], "z": line[46:54],
                                 "occupancy": line[54:60], "b_factor": line[60:66], "element": line[76:78]}
