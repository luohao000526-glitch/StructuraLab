"""Conservative structure selection; no coordinate repair or chemistry inference."""
from __future__ import annotations

from collections import defaultdict
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import gemmi

from .source import PreparationError, PreparationCancelled, load_source, value
from .pdb_conversion import pdb_rows
from .annotations import supporting_categories
from .source import quote

TOOL_VERSION = "0.1.0"
KINDS = ["polymer", "ligand", "metal", "water"]
LIMITS = {"max_bytes": 25 * 1024 * 1024, "max_atoms": 100000, "max_output_bytes": 100000000}
CSV_COLUMNS = ["source_index", "source_row", "action", "reason", "chain_key", "kind", "model_id", "auth_asym_id",
               "label_asym_id", "auth_seq_id", "label_seq_id", "insertion_code", "comp_id", "atom_name", "altloc",
               "serial", "segment_index", "x", "y", "z", "output_atom_id"]
PARAM_NAMES = {"model_ids", "chain_keys", "component_kinds", "comp_ids", "altloc_policy", "altloc_label"}


def _cancel(cancelled):
    if cancelled is not None and cancelled():
        raise PreparationCancelled("Structure preparation cancelled")


def _inspect(source):
    models, chains, components = {}, {}, {}
    for item in source.atoms:
        residue = item["residue"]
        model = residue["model_id"]
        models[model] = models.get(model, 0) + 1
        key = item["chain_key"]
        if key not in chains:
            chains[key] = {"key": key, **{name: residue.get(name) for name in ("model_id", "auth_asym_id", "label_asym_id")},
                           "segment_index": residue.get("segment_index", 0), "atom_count": 0}
        chains[key]["atom_count"] += 1
        ckey = residue["comp_id"], item["kind"]
        if ckey not in components:
            components[ckey] = {"comp_id": ckey[0], "kind": ckey[1], "atom_count": 0, "sites": set()}
        components[ckey]["atom_count"] += 1
        components[ckey]["sites"].add(residue["key"])
    for component in components.values():
        component["residue_count"] = len(component.pop("sites"))
    return {"schema_version": "1", "input": {"sha256": source.sha256, "format": source.format, "atom_count": len(source.atoms)},
            "models": [{"model_id": key, "atom_count": count} for key, count in models.items()], "chains": list(chains.values()),
            "components": list(components.values()), "altloc_labels": sorted({a["atom"]["altloc"] for a in source.atoms if a["atom"]["altloc"]}),
            "warnings": source.parsed["warnings"], "limits": LIMITS}


def inspect_structure(content: bytes, format: str) -> dict:
    return _inspect(load_source(content, format))


def _parameters(parameters, options):
    if not isinstance(parameters, dict) or set(parameters) - PARAM_NAMES:
        raise PreparationError("Unsupported structure preparation parameter")
    canonical = {"model_ids": None, "chain_keys": None, "component_kinds": list(KINDS), "comp_ids": None,
                 "altloc_policy": "all", "altloc_label": None, **parameters}
    available = {"model_ids": {m["model_id"] for m in options["models"]}, "chain_keys": {c["key"] for c in options["chains"]},
                 "component_kinds": set(KINDS), "comp_ids": {c["comp_id"] for c in options["components"]}}
    for key, choices in available.items():
        selected = canonical[key]
        if selected is None and key != "component_kinds":
            continue
        bound = {"model_ids": 1000, "chain_keys": 5000, "comp_ids": 2000, "component_kinds": 4}[key]
        if not isinstance(selected, list) or not selected or len(selected) > bound or any(not isinstance(s, str) or not s for s in selected):
            raise PreparationError(f"{key} must be a nonempty list of exact strings, or null where allowed")
        if len(set(selected)) != len(selected) or set(selected) - choices:
            raise PreparationError(f"{key} contains duplicated or unknown identifiers")
        canonical[key] = list(selected)
    if canonical["model_ids"] is not None and canonical["chain_keys"] is not None:
        for chain in options["chains"]:
            if chain["key"] in canonical["chain_keys"] and chain["model_id"] not in canonical["model_ids"]:
                raise PreparationError("Selected chain key belongs to a model excluded by model_ids")
    if not isinstance(canonical["altloc_policy"], str) or canonical["altloc_policy"] not in {"all", "highest_occupancy", "label"}:
        raise PreparationError("altloc_policy must be all, highest_occupancy or label")
    label = canonical["altloc_label"]
    if canonical["altloc_policy"] == "label":
        if not isinstance(label, str) or not label or label.strip() != label or label in {".", "?"} or len(label) > 80:
            raise PreparationError("Label policy requires one explicit nonblank, non-null-marker altloc_label")
    elif label is not None:
        raise PreparationError("altloc_label must be null unless using label policy")
    return canonical


def _selection(source, parameters, cancelled=None):
    reasons, retained = {}, []
    sets = {key: set(parameters[key]) if parameters[key] is not None else None for key in ("model_ids", "chain_keys", "component_kinds", "comp_ids")}
    for index, item in enumerate(source.atoms):
        if index % 1000 == 0:
            _cancel(cancelled)
        residue = item["residue"]
        checks = [("model_ids", residue["model_id"], "model_filtered"), ("chain_keys", item["chain_key"], "chain_filtered"),
                  ("component_kinds", item["kind"], "component_kind_filtered"), ("comp_ids", residue["comp_id"], "comp_id_filtered")]
        reason = next((why for key, identifier, why in checks if sets[key] is not None and identifier not in sets[key]), None)
        if reason:
            reasons[item["source_atom_index"]] = reason
        else:
            retained.append(item)
    decisions = _conformers(retained, parameters, reasons, cancelled)
    retained = [item for item in retained if item["source_atom_index"] not in reasons]
    if not retained:
        raise PreparationError("The intersecting filters retain zero atoms")
    return retained, reasons, decisions


def _conformers(atoms, parameters, reasons, cancelled):
    if parameters["altloc_policy"] == "all":
        return []
    residues, sites = defaultdict(list), defaultdict(set)
    for item in atoms:
        r = item["residue"]
        residues[r["key"]].append(item)
        site = (item["chain_key"], r["auth_seq_id"], r.get("label_seq_id"), r["insertion_code"])
        sites[site].add(r["key"])
    if any(len(identities) > 1 for identities in sites.values()):
        raise PreparationError("Non-all altloc selection cannot resolve microheterogeneous or conflicting residue identities at one source site")
    decisions = []
    for rkey, rows in residues.items():
        _cancel(cancelled)
        conformers = defaultdict(dict)
        for row in rows:
            atom = row["atom"]
            if row.get("source_fields", {}).get("label_alt_id") == "?":
                raise PreparationError("Unknown altloc marker '?' cannot be interpreted as a shared blank conformer")
            name = atom.get("label_atom_id") or atom["name"]
            alt = atom["altloc"]
            if name in conformers[alt]:
                raise PreparationError("Duplicate atom identity within one residue/altloc; non-all selection is ambiguous")
            conformers[alt][name] = row
        shared = conformers.pop("", {})
        if not conformers:
            continue
        if any(set(shared) & set(group) for group in conformers.values()):
            raise PreparationError("Shared blank atoms overlap alternative atom names; cannot select a complete unambiguous conformer")
        scores = {}
        if parameters["altloc_policy"] == "highest_occupancy":
            if len({frozenset(group) for group in conformers.values()}) != 1:
                raise PreparationError("Highest occupancy requires identical atom-name sets for every alternative conformer")
            for alt, group in conformers.items():
                occupancies = [row["atom"]["occupancy"] for row in group.values()]
                if any(occ is None or not math.isfinite(occ) or not 0 <= occ <= 1 for occ in occupancies):
                    raise PreparationError("Highest occupancy requires finite occupancies in [0,1] for every alternative atom")
                scores[alt] = math.fsum(occupancies) / len(occupancies)
            ordered = sorted(scores, key=lambda key: -scores[key])
            if len(ordered) > 1 and abs(scores[ordered[0]] - scores[ordered[1]]) <= 1e-6:
                raise PreparationError("Alternative conformer mean occupancies tie within 1e-6; choose a label explicitly")
            chosen = ordered[0]
            reason = "greatest mean occupancy across identical alternative atom-name sets"
        else:
            chosen = parameters["altloc_label"]
            if chosen not in conformers:
                raise PreparationError(f"Requested alternate label {chosen!r} is absent at residue {rkey}; no residue was silently dropped")
            reason = "explicit alternative label with shared blank atoms retained"
        removed = 0
        for alt, group in conformers.items():
            if alt != chosen:
                for row in group.values():
                    reasons[row["source_atom_index"]] = "altloc_filtered"
                    removed += 1
        decisions.append({"residue_key": rkey, "chain_key": rows[0]["chain_key"], "policy": parameters["altloc_policy"],
                          "selected_label": chosen, "scores": scores, "shared_atom_count": len(shared),
                          "removed_atom_count": removed, "reason": reason})
    return decisions


def validate_input(content: bytes, format: str, parameters: dict) -> dict:
    source = load_source(content, format)
    canonical = _parameters(parameters, _inspect(source))
    retained, reasons, decisions = _selection(source, canonical)
    pdb_support = pdb_rows(source) if source.format == "pdb" else None
    supporting_categories(source, retained, pdb_support)
    return {"parameters": canonical, "input_sha256": source.sha256, "input_atoms": len(source.atoms),
            "output_atoms": len(retained), "conformer_decisions": decisions}


def _atom_report(item, reason):
    r, a = item["residue"], item["atom"]
    source = {name: r.get(name) for name in ("model_id", "auth_asym_id", "label_asym_id", "auth_seq_id", "label_seq_id", "insertion_code", "comp_id")}
    source.update(atom_name=a["name"], altloc=a["altloc"], serial=a["serial"], segment_index=r.get("segment_index", 0),
                  x=a["x"], y=a["y"], z=a["z"], occupancy=a["occupancy"], b_factor=a["b_factor"],
                  element=a["element"], element_inferred=a["element_inferred"],
                  raw_coordinates={key: item["source_fields"]["cartn_" + key] for key in ("x", "y", "z")})
    if "name_raw" in a:
        source["atom_name_raw"] = a["name_raw"]
    output = None
    if reason is None:
        fields = item["source_fields"]
        output = {"atom_id": value(fields["id"]), "model_id": value(fields.get("pdbx_pdb_model_num")),
                  "label_asym_id": value(fields.get("label_asym_id")), "label_entity_id": value(fields.get("label_entity_id")),
                  "label_seq_id": value(fields.get("label_seq_id")), "derived_fields": item["derived_fields"]}
    return {"source_index": item["source_atom_index"], "source_row": item["source_row"], "action": "removed" if reason else "kept",
            "reason": reason or "selected", "chain_key": item["chain_key"], "kind": item["kind"], "source": source, "output": output}


def _render_cif(source, kept, support, cancelled):
    document = gemmi.cif.Document()
    block = document.add_new_block("structuralab_prepared")
    for name, category in support.items():
        block.set_mmcif_category(name, category, raw=True)
    block.set_mmcif_category("_structuralab_preparation.", {"status": ["derived_coordinate_selection"],
        "source_sha256": [source.sha256], "source_format": [source.format], "tool_version": [TOOL_VERSION],
        "coordinate_policy": ["Original coordinates retained; no atoms added, repaired, normalized or transformed"]})
    loop = block.init_loop("", source.tags)
    for index, item in enumerate(kept):
        if index % 1000 == 0:
            _cancel(cancelled)
        loop.add_row([item["raw"][tag] for tag in source.tags])
    # Finish each loop before creating another: Gemmi loop handles can invalidate
    # when new block items reallocate the internal vector.
    fields = ["output_atom_id", "source_index", "source_row", "source_serial", "source_model_id", "source_auth_asym_id",
              "source_auth_seq_id", "source_insertion_code", "source_segment_index", "source_chain_key"]
    loop = block.init_loop("_structuralab_source_atom.", fields)
    for item in kept:
        r, a = item["residue"], item["atom"]
        values = [value(item["source_fields"]["id"]), item["source_atom_index"], item["source_row"], a["serial"], r["model_id"],
                  r["auth_asym_id"], r["auth_seq_id"], r["insertion_code"], r.get("segment_index", 0), item["chain_key"]]
        loop.add_row([quote(v) for v in values])
    content = document.as_string().encode("utf-8")
    if len(content) > LIMITS["max_output_bytes"]:
        raise PreparationError("Prepared CIF exceeds 100 MB")
    verified = gemmi.cif.read_string(content.decode(), check_level=2).sole_block().find_mmcif_category("_atom_site.")
    if list(verified.tags) != source.tags or [list(row) for row in verified] != [[item["raw"][tag] for tag in source.tags] for item in kept]:
        raise PreparationError("Derived CIF raw atom tokens failed the exact roundtrip check")
    return content


def prepare_structure(content: bytes, format: str, parameters: dict, work_dir: Path, cancelled=None) -> dict:
    """Return three new artifacts; work_dir is API-owned, original bytes untouched."""
    _cancel(cancelled)
    source = load_source(content, format)
    _cancel(cancelled)
    canonical = _parameters(parameters, _inspect(source))
    kept, reasons, decisions = _selection(source, canonical, cancelled)
    pdb_support = pdb_rows(source) if source.format == "pdb" else None
    support, annotations, generated = supporting_categories(source, kept, pdb_support)
    _cancel(cancelled)
    cif = _render_cif(source, kept, support, cancelled)
    atoms = []
    for index, item in enumerate(source.atoms):
        if index % 1000 == 0:
            _cancel(cancelled)
        atoms.append(_atom_report(item, reasons.get(item["source_atom_index"])))
    warnings = list(source.parsed["warnings"])
    if generated:
        warnings.append("Absent supporting categories were defined from existing atom identifiers; no atom values or missing coordinates were synthesized: " + ", ".join(generated))
    if source.format == "pdb":
        warnings.append("PDB label/entity identifiers are derived from full-source observed sites and TER segments before filtering; they are not deposited label identifiers or full-sequence numbering")
        if any("id" in item["derived_fields"] for item in source.atoms):
            warnings.append("PDB serials are absent or reused across source rows; unique output atom IDs were generated. Original serials remain in the CIF source mapping and atom-change report")
    report = {
        "schema_version": "1", "tool": {"name": "structure_prepare", "version": TOOL_VERSION},
        "input": {"sha256": source.sha256, "format": source.format, "atom_count": len(source.atoms)},
        "parameters": canonical,
        "metrics": {"input_atoms": len(source.atoms), "output_atoms": len(kept), "removed_atoms": len(reasons),
                    "input_models": len({a["residue"]["model_id"] for a in source.atoms}), "output_models": len({a["residue"]["model_id"] for a in kept}),
                    "input_chains": len({a["chain_key"] for a in source.atoms}), "output_chains": len({a["chain_key"] for a in kept})},
        "output": {"format": "cif", "sha256": hashlib.sha256(cif).hexdigest(), "atom_count": len(kept), "status": "derived_coordinate_selection"},
        "conformer_decisions": decisions, "annotations": annotations, "warnings": warnings, "atoms": atoms,
        "limits": LIMITS, "source_metadata": source.parsed["metadata"],
        "limitations": ["This is coordinate selection/conversion, not structural repair, validation, energy minimization or deposition preparation.",
                        "No atoms, hydrogens, missing residues, biological assemblies, transformations or occupancy normalization were added.",
                        "Retained source polymer sequences describe the original entity, including unobserved or removed sites; they are not recomputed from this subset.",
                        "Unsupported coordinate-dependent annotations were omitted and remain available in the original source file.",
                        "Highest occupancy is a reproducible selection rule, not evidence that one conformer is biologically correct.",
                        "CSV source identifiers are literal text; import these columns as text in spreadsheet software."]}
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for index, atom in enumerate(atoms):
        if index % 1000 == 0:
            _cancel(cancelled)
        row = {name: atom[name] for name in ("source_index", "source_row", "action", "reason", "chain_key", "kind")}
        row.update({name: atom["source"].get(name) for name in CSV_COLUMNS if name not in row and name != "output_atom_id"})
        row["output_atom_id"] = atom["output"]["atom_id"] if atom["output"] else None
        writer.writerow(row)
    artifacts = [{"name": "prepared.cif", "content": cif, "media_type": "chemical/x-mmcif"},
                 {"name": "preparation.json", "content": json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8"), "media_type": "application/json"},
                 {"name": "atom_changes.csv", "content": stream.getvalue().encode("utf-8"), "media_type": "text/csv"}]
    if any(len(a["content"]) > LIMITS["max_output_bytes"] for a in artifacts):
        raise PreparationError("Prepared artifact exceeds 100 MB")
    _cancel(cancelled)
    return {"report": report, "artifacts": artifacts}
