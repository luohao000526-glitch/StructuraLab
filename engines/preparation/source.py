"""Lossless source atom rows for conservative structure preparation.

The parser supplies classification; original CIF tokens/PDB numeric fields
supply output values, never rounded coordinates from a structure serializer.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import gemmi
from engines.structure.parser import _parse_cif, _parse_pdb


class PreparationError(ValueError):
    """Unsupported, ambiguous or invalid structure preparation request."""


class PreparationCancelled(PreparationError):
    """Cancellation at an in-process preparation checkpoint."""


def chain_key(residue: dict) -> str:
    return json.dumps([residue["model_id"], residue["auth_asym_id"], residue.get("label_asym_id"),
                       residue.get("segment_index", 0)], ensure_ascii=False, separators=(",", ":"))


def value(token: str | None) -> str | None:
    return None if token is None or gemmi.cif.is_null(token) else gemmi.cif.as_string(token)


def quote(value_: str | None, null="?") -> str:
    return null if value_ is None else gemmi.cif.quote(str(value_))


@dataclass
class Source:
    format: str
    sha256: str
    parsed: dict
    atoms: list[dict]
    tags: list[str]
    categories: dict[str, dict]
    block_name: str
    record_counts: dict | None = None


def load_source(content: bytes, format: str) -> Source:
    if not isinstance(content, bytes) or not content:
        raise PreparationError("Structure input must be nonempty original bytes")
    if len(content) > 25 * 1024 * 1024:
        raise PreparationError("Preparation input exceeds 25 MB")
    if format not in {"pdb", "cif", "mmcif"}:
        raise PreparationError("Preparation supports only PDB and mmCIF")
    fmt = "pdb" if format == "pdb" else "cif"
    try:
        text = content.decode("utf-8-sig")
    except UnicodeError as exc:
        raise PreparationError("Structure must be UTF-8 or ASCII text") from exc
    if any(ord(char) < 32 and char not in "\r\n\t" for char in text):
        raise PreparationError("Structure contains binary/control characters")
    if fmt == "pdb" and sum(line[:6] in {"ATOM  ", "HETATM"} for line in text.splitlines()) > 100000:
        raise PreparationError("Preparation supports at most 100,000 atom rows")
    if fmt == "cif":
        try:
            preflight = gemmi.cif.read_string(text, check_level=2)
            if len(preflight) == 1 and len(preflight.sole_block().find_mmcif_category("_atom_site.")) > 100000:
                raise PreparationError("Preparation supports at most 100,000 atom rows")
        except RuntimeError as exc:
            raise PreparationError(f"Malformed CIF: {exc}") from exc
    try:
        parsed = _parse_pdb(text) if fmt == "pdb" else _parse_cif(text)
    except (ValueError, RuntimeError) as exc:
        raise PreparationError(str(exc)) from exc
    atoms = []
    for residue in parsed["residues"]:
        for atom in residue["atoms"]:
            atoms.append({"residue": residue, "atom": atom, "chain_key": chain_key(residue),
                          "source_row": atom["source_row"], "kind": residue["kind"]})
    atoms.sort(key=lambda atom: atom["source_row"])
    if len(atoms) > 100000:
        raise PreparationError("Preparation supports at most 100,000 atom rows")
    for index, atom in enumerate(atoms, 1):
        atom["source_atom_index"] = index
    categories = {}
    if fmt == "cif":
        block = gemmi.cif.read_string(text, check_level=2).sole_block()
        table = block.find_mmcif_category("_atom_site.")
        tags = list(table.tags)
        if len(table) != len(atoms):
            raise PreparationError("Parser source-row count disagrees with original atom_site table")
        ids = []
        for atom, row in zip(atoms, table):
            atom["raw"] = dict(zip(tags, row))
            atom["derived_fields"] = []
            atom["source_fields"] = {tag.casefold().split(".", 1)[1]: token for tag, token in atom["raw"].items()}
            ids.append(value(atom["source_fields"].get("id")))
        if any(not identifier for identifier in ids) or len(set(ids)) != len(ids):
            raise PreparationError("mmCIF atom_site.id must be present and globally unique; ambiguous IDs are not renumbered")
        for name in block.get_mmcif_category_names():
            categories[name.casefold()] = block.get_mmcif_category(name, raw=True)
        return Source(fmt, hashlib.sha256(content).hexdigest(), parsed, atoms, tags, categories, block.name)
    lines = text.splitlines()
    for atom in atoms:
        atom["line"] = lines[atom["source_row"] - 1]
    counts = {}
    for line in lines:
        if line.strip():
            record = line[:6].strip()
            counts[record] = counts.get(record, 0) + 1
    return Source(fmt, hashlib.sha256(content).hexdigest(), parsed, atoms, [], categories, "prepared_from_pdb", counts)
