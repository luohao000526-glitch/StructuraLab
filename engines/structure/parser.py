"""Preserve source coordinate records, model IDs and author/label residue IDs.

Counts include every deposited coordinate model and alternate-location row.
No biological assemblies, hydrogens, missing residues or sequence gaps are added.
The CIF grammar is validated by Gemmi; PDB fixed-width source rows are read
directly to avoid a structure library silently selecting one alternate conformer.
"""
from __future__ import annotations

from collections import OrderedDict
import json
import math
from pathlib import Path
import re

import gemmi
from Bio.Data.PDBData import protein_letters_3to1, protein_letters_3to1_extended

from .mapping import chain_identity, site_identity

PARSER_VERSION = "0.2.0"
WATERS = {"HOH", "WAT", "DOD", "H2O", "OH2", "D2O"}
NUCLEOTIDES = {"A": "A", "C": "C", "G": "G", "U": "U", "I": "I", "T": "T",
               "DA": "A", "DC": "C", "DG": "G", "DT": "T", "DI": "I", "DU": "U"}
EXPERIMENT_METHODS = ("DIFFRACTION", "NMR", "ELECTRON MICROSCOPY", "CRYO-EM", "SCATTERING", "EPR", "INFRARED SPECTROSCOPY", "FLUORESCENCE TRANSFER")
COUNT_KEYS = ["chain_count", "residue_count", "polymer_residue_count", "atom_count",
              "ligand_count", "metal_count", "water_count", "altloc_atom_count"]


def _key(parts: tuple | list) -> str:
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":"))


def _warn(warnings: list[str], text: str) -> None:
    if text not in warnings:
        warnings.append(text)


def _text(path: str | Path) -> str:
    try:
        text = Path(path).read_bytes().decode("utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise ValueError("Input must be a readable UTF-8/ASCII text file") from exc
    if not text.strip() or any(ord(c) < 32 and c not in "\t\r\n" for c in text):
        raise ValueError("Input is empty or contains binary/control characters")
    return text


def _number(value: str | None, context: str, optional=False, cif=False) -> float | None:
    if value is None or value.strip() in {"", ".", "?"}:
        if optional:
            return None
        raise ValueError(f"Missing {context}")
    try:
        number = gemmi.cif.as_number(value) if cif else float(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"Invalid {context}: {value!r}") from exc
    if not math.isfinite(number):
        raise ValueError(f"Nonfinite {context}: {value!r}")
    return float(number)


def _cif_value(raw: str | None) -> str | None:
    if raw is None or gemmi.cif.is_null(raw):
        return None
    return gemmi.cif.as_string(raw)


def _category(block, name: str) -> list[dict]:
    table = block.find_mmcif_category(name)
    names = [tag.split(".", 1)[1].casefold() for tag in table.tags]
    return [{key: _cif_value(value) for key, value in zip(names, row)} for row in table]


def _indexed_category(block, name: str, id_key: str) -> dict:
    rows = _category(block, name)
    if any(not row.get(id_key) for row in rows):
        raise ValueError(f"mmCIF {name} annotation lacks required identifier {id_key}")
    ids = [row[id_key] for row in rows]
    if len(set(ids)) != len(ids):
        raise ValueError(f"mmCIF {name} annotation has duplicate identifiers")
    return {row[id_key]: row for row in rows}


def _one_letter(comp_id: str, polymer_type: str | None, parent: str | None = None) -> str:
    comp = (parent or comp_id).upper()
    if polymer_type and any(word in polymer_type.lower() for word in ("ribonucleotide", "dna", "rna", "nucleotide")):
        return NUCLEOTIDES.get(comp, "N")
    if comp in NUCLEOTIDES and not (polymer_type and "peptide" in polymer_type.lower()):
        return NUCLEOTIDES[comp]
    return protein_letters_3to1_extended.get(comp, "X")


def _classification(method: str | None, prediction_marker: str | None) -> tuple[str, str]:
    upper = (method or "").upper()
    predicted_method = any(word in upper for word in ("THEORETICAL", "PREDICT", "COMPUTATIONAL", "AB INITIO"))
    experimental_method = bool(upper and any(word in upper for word in EXPERIMENT_METHODS))
    if predicted_method and experimental_method:
        return "unknown", "Conflicting experimental/computational method annotations in source metadata"
    if experimental_method:
        return "experimental", f"Source experimental-method annotation: {method}; supplementary model mentions do not override the experimental method"
    if prediction_marker or predicted_method:
        return "predicted", prediction_marker or f"Source method explicitly denotes a model: {method}"
    return "unknown", "No recognized experimental or computational provenance annotation; file format is not evidence"


def _infer_element(name_raw: str, comp_id: str, group: str) -> str:
    stripped = name_raw.strip()
    if not stripped:
        return ""
    if group == "HETATM" and comp_id.upper() == stripped.upper():
        element = gemmi.Element(comp_id)
        if element.atomic_number:
            return element.name.upper()
    if name_raw[:1].isspace() or stripped[:1].isdigit() or group == "ATOM":
        candidate = next((char for char in stripped if char.isalpha()), "")
    else:
        candidate = "".join(char for char in stripped if char.isalpha())[:2]
        if not gemmi.Element(candidate).atomic_number:
            candidate = candidate[:1]
    element = gemmi.Element(candidate)
    return element.name.upper() if element.atomic_number else ""


def _finish(raw_rows: list[dict], metadata: dict, missing: list[dict], warnings: list[str], fmt: str) -> dict:
    if not raw_rows:
        raise ValueError("Structure has no atom coordinate records")
    residues: OrderedDict[str, dict] = OrderedDict()
    for row in raw_rows:
        identity = [row["model_id"], row["auth_asym_id"], row.get("label_asym_id"), row["auth_seq_id"],
                    row.get("label_seq_id"), row["insertion_code"], row["comp_id"], row["group_pdb"], row.get("segment_index", 0)]
        key = _key(identity)
        if key not in residues:
            residue = {name: row.get(name) for name in ("model_id", "auth_asym_id", "label_asym_id", "auth_seq_id", "label_seq_id", "insertion_code", "comp_id")}
            residue.update(key=key, kind="ligand", atom_count=0, altlocs=[], atoms=[], group_pdb=row["group_pdb"],
                           polymer_type=row.get("polymer_type"), segment_index=row.get("segment_index", 0),
                           entity_id=row.get("entity_id"), label_comp_id=row.get("label_comp_id"), auth_comp_id=row.get("auth_comp_id"),
                           _polymer=row.get("is_polymer", False), _parent=row.get("parent_comp_id"))
            residues[key] = residue
        residue = residues[key]
        atom = row["atom"]
        residue["atoms"].append(atom)
        residue["atom_count"] += 1
        if atom["altloc"] and atom["altloc"] not in residue["altlocs"]:
            residue["altlocs"].append(atom["altloc"])
        if atom["occupancy"] is not None and not 0 <= atom["occupancy"] <= 1:
            _warn(warnings, "Source contains occupancy values outside [0,1]; values were retained without correction")
        if atom["b_factor"] is not None and atom["b_factor"] < 0:
            _warn(warnings, "Source contains negative B factors; values were retained without correction")
    for residue in residues.values():
        polymer = residue.pop("_polymer")
        parent = residue.pop("_parent")
        if residue["comp_id"].upper() in WATERS:
            residue["kind"] = "water"
        elif polymer:
            residue["kind"] = "polymer"
            residue["one_letter"] = _one_letter(residue["comp_id"], residue["polymer_type"], parent)
        elif len({atom["name"] for atom in residue["atoms"]}) == 1 and all(gemmi.Element(atom["element"]).is_metal for atom in residue["atoms"]):
            residue["kind"] = "metal"
        else:
            residue["kind"] = "ligand"
    models: OrderedDict[str, dict] = OrderedDict()
    chains: OrderedDict[str, dict] = OrderedDict()
    for residue in residues.values():
        model_id = residue["model_id"]
        if model_id not in models:
            models[model_id] = {"model_id": model_id, "index": len(models), **dict.fromkeys(COUNT_KEYS, 0)}
        model = models[model_id]
        chain_key = _key(chain_identity(residue))
        if chain_key not in chains:
            chains[chain_key] = {"key": chain_key, "model_id": model_id, "auth_asym_id": residue["auth_asym_id"],
                                 "label_asym_ids": [], "residue_count": 0, "polymer_residue_count": 0, "atom_count": 0,
                                 "sequence": "", "_sites": OrderedDict()}
            model["chain_count"] += 1
        chain = chains[chain_key]
        label = residue["label_asym_id"]
        if label is not None and label not in chain["label_asym_ids"]:
            chain["label_asym_ids"].append(label)
        model["residue_count"] += 1
        model["atom_count"] += residue["atom_count"]
        model["altloc_atom_count"] += sum(bool(atom["altloc"]) for atom in residue["atoms"])
        chain["residue_count"] += 1
        chain["atom_count"] += residue["atom_count"]
        if residue["kind"] == "polymer":
            model["polymer_residue_count"] += 1
            chain["polymer_residue_count"] += 1
            chain["_sites"].setdefault(site_identity(residue), []).append(residue)
        else:
            model[residue["kind"] + "_count"] += 1
    for chain in chains.values():
        sequence = []
        for identities in chain.pop("_sites").values():
            codes = {residue["one_letter"] for residue in identities}
            if len(codes) == 1:
                sequence.append(next(iter(codes)))
            else:
                all_nucleic = all(any(token in (residue["polymer_type"] or "").lower() for token in ("nucleotide", "dna", "rna")) for residue in identities)
                sequence.append("N" if all_nucleic else "X")
                _warn(warnings, "Alternate residue identities share one observed sequence site; conflicting codes are represented as X (protein) or N (nucleotide)")
        chain["sequence"] = "".join(sequence)
    summary = {"model_count": len(models), **{key: sum(model[key] for model in models.values()) for key in COUNT_KEYS}}
    _warn(warnings, "Counts include all source coordinate models and alternate-location atom rows; no biological assembly was expanded")
    _warn(warnings, "Chain sequences contain observed coordinate sites only; missing residues and numbering gaps are not filled and indices are not MSA positions")
    if summary["model_count"] > 1:
        _warn(warnings, "Multiple coordinate models are present; totals are across models, not a single physical assembly")
    metadata.update(coordinate_unit="angstrom", count_basis="all source atom rows including alternate locations, across all models", sequence_basis="observed polymer sites in source order; alternate residue identities share one site")
    return {"schema_version": "1", "parser_version": PARSER_VERSION, "format": fmt, "metadata": metadata,
            "summary": summary, "models": list(models.values()), "chains": list(chains.values()), "residues": list(residues.values()),
            "ligands": [r for r in residues.values() if r["kind"] == "ligand"],
            "metals": [r for r in residues.values() if r["kind"] == "metal"],
            "waters": [r for r in residues.values() if r["kind"] == "water"], "missing_residues": missing, "warnings": warnings}


def _parse_pdb(text: str) -> dict:
    lines = text.splitlines()
    warnings: list[str] = []
    titles, methods, header_sequences = [], [], {}
    entry_id, header_class, resolution = None, None, None
    prediction_marker = None
    modres: dict[tuple, str] = {}
    missing = []
    atom_chains = {line[21:22] for line in lines if line.startswith("ATOM  ")}
    for line in lines:
        if line.startswith("HEADER"):
            entry_id = line[62:66].strip() or None
            header_class = line[10:50].strip() or None
        elif line.startswith("TITLE "):
            titles.append(line[10:80].strip())
        elif line.startswith("EXPDTA"):
            methods.append(line[10:80].strip())
        elif line.startswith("SEQRES"):
            header_sequences.setdefault(line[11:12].strip(), []).extend(line[19:70].split())
        elif line.startswith("MODRES"):
            modres[(line[16:17].strip(), line[18:22].strip(), line[22:23].strip(), line[12:15].strip())] = line[24:27].strip()
        elif line.startswith("REMARK   2") and "RESOLUTION." in line:
            match = re.search(r"RESOLUTION\.\s+([0-9.]+)\s+ANGSTROMS", line)
            if match:
                resolution = _number(match.group(1), "PDB resolution")
        elif line.startswith("REMARK 465"):
            # wwPDB columns: model 12-14, comp 16-18, chain20, seq22-26, insertion27.
            comp, seq = line[15:18].strip(), line[21:26].strip()
            if comp and re.fullmatch(r"-?\d+", seq):
                missing.append({"model_id": line[11:14].strip() or None, "auth_asym_id": line[19:20].strip(),
                                "label_asym_id": None, "auth_seq_id": seq, "label_seq_id": None,
                                "insertion_code": line[26:27].strip(), "comp_id": comp,
                                "annotation": "unobserved", "source": "REMARK 465"})
        if line.startswith(("TITLE ", "REMARK")) and re.search(r"\bALPHAFOLD\b.*\b(?:PREDICTION|MODEL|COMPUTED)\b|\b(?:PREDICTED|THEORETICAL|COMPUTATIONAL) MODEL\b|\bGENERATED (?:BY|WITH) ALPHAFOLD\b", line, re.I):
            prediction_marker = "Explicit computational model marker in source TITLE/REMARK"
    method = " ".join(methods).strip() or None
    structure_type, basis = _classification(method, prediction_marker)
    metadata = {"entry_id": entry_id, "title": " ".join(titles).strip() or None,
                "experimental_method": method, "resolution": resolution, "structure_type": structure_type,
                "classification_basis": basis, "computational_model_annotation": prediction_marker, "header_classification": header_class,
                "header_sequences": [{"auth_asym_id": chain, "comp_ids": codes, "source": "SEQRES", "is_observed_sequence": False}
                                     for chain, codes in header_sequences.items()]}
    rows = []
    model_id, in_model, explicit_models = "1", False, False
    seen_models: set[str] = set()
    segment = 0
    for number, line in enumerate(lines, 1):
        record = line[:6].strip()
        if record == "MODEL":
            if in_model or (rows and not explicit_models):
                raise ValueError("PDB has nested MODEL records or mixes implicit and explicit coordinate models")
            model_id = line[10:14].strip()
            if not model_id or model_id in seen_models:
                raise ValueError("PDB MODEL identifier is missing or duplicated")
            seen_models.add(model_id)
            in_model, explicit_models, segment = True, True, 0
            continue
        if record == "ENDMDL":
            if not in_model:
                raise ValueError("PDB ENDMDL has no corresponding MODEL")
            in_model = False
            continue
        if record == "TER":
            segment += 1
            continue
        if record not in {"ATOM", "HETATM"}:
            continue
        if line[:6] not in {"ATOM  ", "HETATM"} or len(line) < 54:
            raise ValueError(f"PDB atom record on line {number} is not fixed-width or is incomplete")
        if explicit_models and not in_model:
            raise ValueError("PDB coordinate record occurs outside an explicit MODEL")
        comp, auth_chain, seq, ins = line[17:20].strip(), line[21:22].strip(), line[22:26].strip(), line[26:27].strip()
        name_raw = line[12:16]
        if not comp or not seq or not name_raw.strip():
            raise ValueError(f"PDB line {number} lacks atom/residue identity")
        parent = modres.get((auth_chain, seq, ins, comp))
        modified_with_context = comp.upper() in protein_letters_3to1_extended and comp.upper() not in protein_letters_3to1 and (line[21:22] in atom_chains or comp in header_sequences.get(auth_chain, []))
        is_polymer = record == "ATOM" or bool(parent) or modified_with_context
        if modified_with_context and record == "HETATM" and not parent:
            _warn(warnings, "Some PDB modified amino acids were assigned as polymer from the Biopython residue dictionary and same-chain polymer context; PDB lacks explicit entity labels")
        polymer_type = "polyribonucleotide" if comp.upper() in NUCLEOTIDES and not comp.upper().startswith("D") else "polydeoxyribonucleotide" if comp.upper() in NUCLEOTIDES else "polypeptide(L)" if comp.upper() in protein_letters_3to1_extended or parent else "unknown"
        element = line[76:78].strip().upper()
        inferred = not element
        if inferred:
            element = _infer_element(name_raw, comp, record)
            _warn(warnings, "Missing PDB element symbols were inferred from atom-name alignment and residue context; inferred elements are flagged per atom")
        if element and (not gemmi.Element(element).atomic_number or gemmi.Element(element).name.upper() != element):
            raise ValueError(f"PDB line {number} has an unknown element symbol {element!r}")
        atom = {"serial": line[6:11].strip(), "name": name_raw.strip(), "name_raw": name_raw, "element": element,
                "altloc": line[16:17].strip(), "x": _number(line[30:38], f"PDB line {number} X"),
                "y": _number(line[38:46], f"PDB line {number} Y"), "z": _number(line[46:54], f"PDB line {number} Z"),
                "occupancy": _number(line[54:60], f"PDB line {number} occupancy", optional=True),
                "b_factor": _number(line[60:66], f"PDB line {number} B factor", optional=True),
                "element_inferred": inferred, "source_row": number}
        rows.append({"model_id": model_id, "auth_asym_id": auth_chain, "label_asym_id": None,
                     "auth_seq_id": seq, "label_seq_id": None, "insertion_code": ins, "comp_id": comp,
                     "group_pdb": record, "segment_index": segment, "polymer_type": polymer_type if is_polymer else None,
                     "is_polymer": is_polymer, "parent_comp_id": parent, "atom": atom})
    if explicit_models and in_model:
        _warn(warnings, "Final explicit PDB MODEL lacks ENDMDL; its source atom rows were retained")
    _warn(warnings, "PDB provides author identifiers only; label_asym_id and label_seq_id remain null, not synthesized")
    return _finish(rows, metadata, missing, warnings, "pdb")


def _parse_cif(text: str) -> dict:
    try:
        document = gemmi.cif.read_string(text, check_level=2)
        if len(document) != 1:
            raise ValueError("Exactly one mmCIF coordinate data block is required")
        block = document.sole_block()
        atom_table = block.find_mmcif_category("_atom_site.")
        atom_rows = _category(block, "_atom_site.")
    except (RuntimeError, ValueError) as exc:
        raise ValueError(f"Malformed mmCIF: {exc}") from exc
    if not atom_rows:
        raise ValueError("mmCIF has no _atom_site coordinate table")
    coord_tags = {"_atom_site.cartn_x", "_atom_site.cartn_y", "_atom_site.cartn_z"}
    coordinate_loop = block.find_values("_atom_site.Cartn_x").get_loop()
    if coordinate_loop is None or not coord_tags.issubset({tag.casefold() for tag in coordinate_loop.tags}):
        raise ValueError("mmCIF XYZ coordinates must belong to the same atom-site loop")
    if not coord_tags.issubset({tag.casefold() for tag in atom_table.tags}):
        raise ValueError("mmCIF lacks required XYZ coordinate fields")
    warnings: list[str] = []
    entities = _indexed_category(block, "_entity.", "id")
    polymers = _indexed_category(block, "_entity_poly.", "entity_id")
    chem_comps = _indexed_category(block, "_chem_comp.", "id")
    asym_entities = {key: row.get("entity_id") for key, row in _indexed_category(block, "_struct_asym.", "id").items()}
    method_values = [_cif_value(value) for value in block.find_values("_exptl.method")]
    method = "; ".join(value for value in method_values if value) or None
    prediction_marker = "ModelArchive computational-model category present" if _category(block, "_ma_model_list.") else None
    source_db = [_cif_value(value) for value in block.find_values("_database_2.database_id")]
    if any(value and value.upper() in {"ALPHAFOLDDB", "ALPHAFOLD DB", "MA", "MODELARCHIVE"} for value in source_db):
        prediction_marker = "Explicit computational model source database annotation"
    structure_type, basis = _classification(method, prediction_marker)
    resolutions = []
    for tag in ("_refine.ls_d_res_high", "_em_3d_reconstruction.resolution", "_reflns.d_resolution_high"):
        for value in block.find_values(tag):
            if not gemmi.cif.is_null(value):
                resolutions.append({"value": _number(value, f"resolution {tag}", cif=True), "source_tag": tag})
    metadata = {"entry_id": _cif_value(block.find_value("_entry.id")) or block.name,
                "title": _cif_value(block.find_value("_struct.title")), "experimental_method": method,
                "resolution": resolutions[0]["value"] if resolutions else None, "resolution_annotations": resolutions,
                "structure_type": structure_type, "classification_basis": basis, "computational_model_annotation": prediction_marker,
                "source_block_name": block.name,
                "header_sequences": [{"entity_id": row["entity_id"], "polymer_type": row.get("type"),
                                      "sequence": row.get("pdbx_seq_one_letter_code_can"), "source": "_entity_poly.pdbx_seq_one_letter_code_can",
                                      "is_observed_sequence": False} for row in polymers.values()]}
    missing = []
    for row in _category(block, "_pdbx_unobs_or_zero_occ_residues."):
        missing.append({"model_id": row.get("pdb_model_num"), "auth_asym_id": row.get("auth_asym_id") or "",
                        "label_asym_id": row.get("label_asym_id"), "auth_seq_id": row.get("auth_seq_id") or "",
                        "label_seq_id": row.get("label_seq_id"), "insertion_code": row.get("pdb_ins_code") or "",
                        "comp_id": row.get("auth_comp_id") or row.get("label_comp_id") or "",
                        "polymer_flag": row.get("polymer_flag"), "occupancy_flag": row.get("occupancy_flag"),
                        "annotation": "zero_occupancy" if row.get("occupancy_flag") == "0" else "unobserved" if row.get("occupancy_flag") == "1" else "unobserved_or_zero_occupancy",
                        "source": "_pdbx_unobs_or_zero_occ_residues"})
    if any(row["annotation"] == "zero_occupancy" for row in missing):
        _warn(warnings, "Missing-residue annotations include source-marked zero-occupancy sites; these may also have coordinate rows and are distinguished by annotation")
    rows = []
    for number, source in enumerate(atom_rows, 1):
        label_chain, label_seq = source.get("label_asym_id"), source.get("label_seq_id")
        auth_chain, auth_seq = source.get("auth_asym_id"), source.get("auth_seq_id")
        comp = source.get("auth_comp_id") or source.get("label_comp_id")
        name = source.get("auth_atom_id") or source.get("label_atom_id")
        if not comp or not name:
            raise ValueError(f"mmCIF atom row {number} lacks atom/residue identity")
        if auth_chain is None:
            _warn(warnings, "Some mmCIF author chain identifiers are absent; empty auth_asym_id and the original label_asym_id are retained separately")
        if auth_seq is None:
            _warn(warnings, "Some mmCIF author residue identifiers are absent; empty auth_seq_id and original label_seq_id are retained separately")
        entity_id = source.get("label_entity_id") or asym_entities.get(label_chain)
        entity_type = (entities.get(entity_id, {}).get("type") or "").lower()
        poly = polymers.get(entity_id, {})
        group = (source.get("group_pdb") or "UNKNOWN").upper()
        if group not in {"ATOM", "HETATM", "UNKNOWN"}:
            raise ValueError(f"mmCIF atom row {number} has an invalid group_PDB value")
        chem = chem_comps.get(source.get("label_comp_id") or comp, {})
        comp_type = (chem.get("type") or "").lower()
        if entity_type:
            is_polymer = entity_type == "polymer"
        else:
            is_polymer = bool(poly) or (label_seq is not None) or group == "ATOM"
            _warn(warnings, "Missing entity classification: polymer assignment falls back to label sequence identifiers and ATOM records")
        poly_type = poly.get("type")
        if is_polymer and not poly_type:
            if "dna" in comp_type or comp.upper() in {"DA", "DC", "DG", "DT", "DI", "DU"}:
                poly_type = "polydeoxyribonucleotide"
            elif "rna" in comp_type or comp.upper() in NUCLEOTIDES:
                poly_type = "polyribonucleotide"
            elif "peptide" in comp_type or comp.upper() in protein_letters_3to1_extended:
                poly_type = "polypeptide(L)"
            else:
                poly_type = "unknown"
        element = (source.get("type_symbol") or "").upper()
        inferred = not element
        if inferred:
            element = _infer_element(" " + name, comp, group)
            _warn(warnings, "Missing mmCIF element symbols were inferred from atom/residue names; inferred elements are flagged per atom")
        if element and (not gemmi.Element(element).atomic_number or gemmi.Element(element).name.upper() != element):
            raise ValueError(f"mmCIF row {number} has an unknown element symbol {element!r}")
        model_id = source.get("pdbx_pdb_model_num") or "1"
        atom = {"serial": source.get("id") or "", "name": name, "element": element,
                "altloc": source.get("label_alt_id") or "", "x": _number(source.get("cartn_x"), f"mmCIF row {number} X", cif=True),
                "y": _number(source.get("cartn_y"), f"mmCIF row {number} Y", cif=True),
                "z": _number(source.get("cartn_z"), f"mmCIF row {number} Z", cif=True),
                "occupancy": _number(source.get("occupancy"), f"mmCIF row {number} occupancy", optional=True, cif=True),
                "b_factor": _number(source.get("b_iso_or_equiv"), f"mmCIF row {number} B factor", optional=True, cif=True),
                "label_atom_id": source.get("label_atom_id"), "auth_atom_id": source.get("auth_atom_id"),
                "element_inferred": inferred, "source_row": number}
        parent = chem.get("mon_nstd_parent_comp_id")
        if parent and "," in parent:
            parent = None
        if not parent and comp != source.get("label_comp_id"):
            parent = source.get("label_comp_id")
        rows.append({"model_id": model_id, "auth_asym_id": auth_chain or "", "label_asym_id": label_chain,
                     "auth_seq_id": auth_seq or "", "label_seq_id": label_seq, "insertion_code": source.get("pdbx_pdb_ins_code") or "",
                     "comp_id": comp, "label_comp_id": source.get("label_comp_id"), "auth_comp_id": source.get("auth_comp_id"),
                     "group_pdb": group, "entity_id": entity_id, "is_polymer": is_polymer, "polymer_type": poly_type,
                     "parent_comp_id": parent, "atom": atom})
    return _finish(rows, metadata, missing, warnings, "cif")


def parse_structure(path: str | Path, format: str | None = None) -> dict:
    """Parse without mutating the input; format is explicit for UUID storage files."""
    fmt = (format or Path(path).suffix.lstrip(".")).lower()
    if fmt in {"pdb", "ent"}:
        return _parse_pdb(_text(path))
    if fmt in {"cif", "mmcif"}:
        return _parse_cif(_text(path))
    raise ValueError(f"Unsupported structure format: {fmt!r}")


def parse_fasta(path: str | Path) -> dict:
    """Read unaligned protein/nucleotide FASTA; do not infer molecular identity."""
    records = []
    current = None
    sequence_parts = []
    seen_ids = set()
    warnings = []
    for number, raw in enumerate(_text(path).splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith(">"):
            if not line[1:].strip():
                raise ValueError(f"FASTA header on line {number} is empty")
            if current is not None:
                if not sequence_parts:
                    raise ValueError("FASTA contains an empty sequence record")
                current["sequence"] = "".join(sequence_parts)
                current["length"] = len(current["sequence"])
            description = line[1:].strip()
            identifier = description.split(None, 1)[0]
            if identifier in seen_ids:
                _warn(warnings, "Duplicate FASTA identifiers are retained as separate input records")
            seen_ids.add(identifier)
            current = {"id": identifier, "description": description, "sequence": "", "length": 0}
            records.append(current)
            sequence_parts = []
        else:
            if current is None or not line.isascii() or not line.isalpha():
                raise ValueError(f"Invalid unaligned FASTA sequence on line {number}")
            # Dictionary-held strings cannot grow in place. Repeatedly copying
            # the whole record makes ordinarily wrapped large FASTA quadratic.
            sequence_parts.append(line.upper())
    if current is None or not sequence_parts:
        raise ValueError("FASTA requires at least one nonempty sequence")
    current["sequence"] = "".join(sequence_parts)
    current["length"] = len(current["sequence"])
    return {"records": records, "summary": {"record_count": len(records), "residue_count": sum(record["length"] for record in records)}, "warnings": warnings}
