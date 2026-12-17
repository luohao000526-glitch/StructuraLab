"""PDB fixed-column conversion with explicit source and derived identities."""
from .source import Source, PreparationError, quote

PDB_TAGS = ["group_PDB", "id", "type_symbol", "label_atom_id", "label_alt_id", "label_comp_id", "label_asym_id",
            "label_entity_id", "label_seq_id", "pdbx_PDB_ins_code", "Cartn_x", "Cartn_y", "Cartn_z", "occupancy",
            "B_iso_or_equiv", "auth_seq_id", "auth_comp_id", "auth_asym_id", "auth_atom_id", "pdbx_PDB_model_num",
            "pdbx_PDB_segment_id", "pdbx_formal_charge"]


def pdb_rows(source: Source) -> dict:
    """Derive observed-site labels from the full PDB before any filtering."""
    labels, sites, entities, polymers, sequences, asym, comps = {}, {}, {}, {}, {}, {}, {}
    serials = [item["atom"]["serial"] for item in source.atoms]
    preserve_serials = all(serials) and len(set(serials)) == len(serials)
    for item in source.atoms:
        residue, atom, line = item["residue"], item["atom"], item["line"]
        chain_site = (residue["auth_asym_id"], residue.get("segment_index", 0), residue["kind"])
        if residue["kind"] in {"ligand", "metal"}:
            chain_site += (residue["auth_seq_id"], residue["insertion_code"], residue["comp_id"])
        if chain_site not in labels:
            labels[chain_site] = (f"SL{len(labels) + 1}", str(len(labels) + 1))
        label, entity = labels[chain_site]
        kind = residue["kind"]
        entities[entity] = "polymer" if kind == "polymer" else "water" if kind == "water" else "non-polymer"
        asym[label] = entity
        seq = None
        if kind == "polymer":
            site = (residue["auth_seq_id"], residue["insertion_code"])
            chain_sites = sites.setdefault(chain_site, {})
            if site not in chain_sites:
                chain_sites[site] = len(chain_sites) + 1
            seq = str(chain_sites[site])
            polymer_type = residue.get("polymer_type") or "other"
            if entity in polymers and polymers[entity] != polymer_type:
                raise PreparationError("PDB source chain has conflicting polymer types across residues/models; cannot derive one entity without changing classification")
            polymers[entity] = polymer_type
            sequences[(entity, seq, residue["comp_id"])] = True
        comp = residue["comp_id"]
        poly = (residue.get("polymer_type") or "").lower()
        ctype = "DNA linking" if "deoxyribonucleotide" in poly else "RNA linking" if "ribonucleotide" in poly else "L-peptide linking" if "peptide" in poly else "non-polymer"
        if comp in comps and comps[comp] != ctype:
            raise PreparationError("PDB component has conflicting polymer classification")
        comps[comp] = ctype
        item["raw"], item["derived_fields"] = _fields(item, label, entity, seq, preserve_serials)
        item["source_fields"] = {key.casefold().split(".", 1)[1]: token for key, token in item["raw"].items()}
    source.tags = ["_atom_site." + key for key in PDB_TAGS]
    return {"entities": entities, "polymers": polymers, "sequences": sequences, "asym": asym, "comps": comps}


def _fields(item, label, entity, seq, preserve_serials):
    residue, atom, line = item["residue"], item["atom"], item["line"]
    charge = line[78:80].strip()
    if charge:
        if len(charge) != 2 or charge[0] not in "123456789" or charge[1] not in "+-":
            raise PreparationError("PDB formal charge must be a digit/sign pair")
        charge = charge[1] + charge[0]
    fields = {
        "group_PDB": quote(residue["group_pdb"]), "id": quote(atom["serial"] if preserve_serials else str(item["source_atom_index"])),
        "type_symbol": quote(line[76:78].strip() or atom["element"] or None), "label_atom_id": quote(atom["name"]),
        "label_alt_id": quote(atom["altloc"] or None, "."), "label_comp_id": quote(residue["comp_id"]), "label_asym_id": quote(label),
        "label_entity_id": quote(entity), "label_seq_id": quote(seq, "."), "pdbx_PDB_ins_code": quote(residue["insertion_code"] or None),
        "Cartn_x": line[30:38].strip(), "Cartn_y": line[38:46].strip(), "Cartn_z": line[46:54].strip(),
        "occupancy": line[54:60].strip() or "?", "B_iso_or_equiv": line[60:66].strip() or "?",
        "auth_seq_id": quote(residue["auth_seq_id"]), "auth_comp_id": quote(residue["comp_id"]), "auth_asym_id": quote(residue["auth_asym_id"]),
        "auth_atom_id": quote(atom["name"]), "pdbx_PDB_model_num": quote(residue["model_id"]),
        "pdbx_PDB_segment_id": quote(line[72:76].strip() or None), "pdbx_formal_charge": charge or "?"}
    derived = ["label_atom_id", "label_comp_id", "label_asym_id", "label_entity_id", "label_seq_id"]
    if not preserve_serials:
        derived.append("id")
    if atom["element_inferred"]:
        derived.append("type_symbol")
    if charge:
        derived.append("pdbx_formal_charge")
    return {"_atom_site." + key: fields[key] for key in PDB_TAGS}, derived
