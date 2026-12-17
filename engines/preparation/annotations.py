"""Auditable support-category whitelist; other annotations remain in the source."""
from .source import PreparationError, value, quote

FIELDS = {
    "_entity.": {"id", "type", "src_method", "pdbx_description", "details"},
    "_struct_asym.": {"id", "entity_id", "details"},
    "_entity_poly.": {"entity_id", "type", "nstd_linkage", "nstd_monomer", "pdbx_seq_one_letter_code", "pdbx_seq_one_letter_code_can"},
    "_entity_poly_seq.": {"entity_id", "num", "mon_id", "hetero"},
    "_chem_comp.": {"id", "type", "name", "formula", "formula_weight", "mon_nstd_flag"},
    "_atom_type.": {"symbol"}, "_atom_sites_alt.": {"id", "details"}, "_atom_sites_footnote.": {"id", "text"},
}


def rows(category):
    return [dict(zip(category, values)) for values in zip(*category.values())] if category else []


def columns(records):
    return {key: [row.get(key, "?") for row in records] for key in records[0]} if records else {}


def supporting_categories(source, kept, pdb_support=None):
    original = {name: {key.casefold(): vals for key, vals in cat.items()} for name, cat in source.categories.items()}
    if pdb_support is not None:
        d = pdb_support
        original = {
            "_entity.": columns([{"id": quote(k), "type": quote(v)} for k, v in d["entities"].items()]),
            "_struct_asym.": columns([{"id": quote(k), "entity_id": quote(v)} for k, v in d["asym"].items()]),
            "_entity_poly.": columns([{"entity_id": quote(k), "type": quote(v)} for k, v in d["polymers"].items()]),
            "_entity_poly_seq.": columns([{"entity_id": quote(e), "num": quote(n), "mon_id": quote(c), "hetero": "y"} for e, n, c in d["sequences"]]),
            "_chem_comp.": columns([{"id": quote(k), "type": quote(v)} for k, v in d["comps"].items()]),
        }
    output, generated = {}, []
    def choose(name, key, needed, fallback=None):
        records = rows(original.get(name, {}))
        selected = [r for r in records if value(r.get(key)) in needed]
        identifiers = [value(r.get(key)) for r in selected]
        if len(set(identifiers)) != len(identifiers) and name != "_entity_poly_seq.":
            raise PreparationError(f"Supporting category {name} has duplicate identifiers")
        missing = needed - set(identifiers)
        if missing:
            if records or fallback is None:
                raise PreparationError(f"Unresolved source reference to {name}{key}: {sorted(missing)!r}")
            selected.extend(fallback(identifier) for identifier in sorted(missing))
            generated.append(name)
        selected = [{k: v for k, v in r.items() if k in FIELDS[name]} for r in selected]
        if selected:
            output[name] = columns(selected)
        return selected
    atom_values = lambda name: {value(a["source_fields"].get(name)) for a in kept} - {None}
    labels, label_entities = atom_values("label_asym_id"), {}
    for item in kept:
        label = value(item["source_fields"].get("label_asym_id"))
        entity = value(item["source_fields"].get("label_entity_id")) or item["residue"].get("entity_id")
        if label is not None:
            if label in label_entities and label_entities[label] != entity:
                raise PreparationError("One label chain points to conflicting entities")
            label_entities[label] = entity
    asym_rows = choose("_struct_asym.", "id", labels, lambda k: {"id": quote(k), "entity_id": quote(label_entities[k])})
    entities = (atom_values("label_entity_id") | {value(r.get("entity_id")) for r in asym_rows}) - {None}
    kinds = {}
    for item in kept:
        entity = value(item["source_fields"].get("label_entity_id")) or item["residue"].get("entity_id")
        kind = "polymer" if item["kind"] == "polymer" else "water" if item["kind"] == "water" else "non-polymer"
        if entity is not None:
            if entity in kinds and kinds[entity] != kind:
                raise PreparationError("One entity has conflicting coordinate classifications")
            kinds[entity] = kind
    entity_rows = choose("_entity.", "id", entities, lambda k: {"id": quote(k), "type": quote(kinds.get(k, "unknown"))})
    for row in asym_rows:
        label, entity = value(row.get("id")), value(row.get("entity_id"))
        if label_entities.get(label) is not None and label_entities[label] != entity:
            raise PreparationError("atom_site and struct_asym entity references disagree")
    poly_entities = {value(r.get("id")) for r in entity_rows if value(r.get("type")) == "polymer"}
    poly_types = {a["residue"].get("entity_id"): a["residue"].get("polymer_type") or "other" for a in kept if a["kind"] == "polymer"}
    choose("_entity_poly.", "entity_id", poly_entities, lambda k: {"entity_id": quote(k), "type": quote(poly_types.get(k, "other"))})
    return _complete(source, kept, original, output, generated, choose, poly_entities, atom_values)


def _complete(source, kept, original, output, generated, choose, poly_entities, atom_values):
    seq_rows = [r for r in rows(original.get("_entity_poly_seq.", {})) if value(r.get("entity_id")) in poly_entities]
    if not original.get("_entity_poly_seq."):
        observed = set()
        for item in source.atoms:
            fields = item["source_fields"]
            entity = value(fields.get("label_entity_id")) or item["residue"].get("entity_id")
            seq, comp = value(fields.get("label_seq_id")), value(fields.get("label_comp_id"))
            if entity in poly_entities and seq is not None and comp is not None:
                observed.add((entity, seq, comp))
        seq_rows = [{"entity_id": quote(e), "num": quote(n), "mon_id": quote(c), "hetero": "y"} for e, n, c in sorted(observed)]
        if seq_rows:
            generated.append("_entity_poly_seq.")
    if seq_rows:
        output["_entity_poly_seq."] = columns([{k: v for k, v in r.items() if k in FIELDS["_entity_poly_seq."]} for r in seq_rows])
    seq_keys = {(value(r.get("entity_id")), value(r.get("num")), value(r.get("mon_id"))) for r in seq_rows}
    for item in kept:
        f = item["source_fields"]
        entity = value(f.get("label_entity_id")) or item["residue"].get("entity_id")
        seq, comp = value(f.get("label_seq_id")), value(f.get("label_comp_id"))
        if entity is not None and seq is not None and (entity, seq, comp) not in seq_keys:
            raise PreparationError("Unresolved label entity/sequence/component reference to entity_poly_seq")
    comps = atom_values("label_comp_id") | {value(r.get("mon_id")) for r in seq_rows}
    comps.discard(None)
    choose("_chem_comp.", "id", comps, lambda k: {"id": quote(k), "type": "other"})
    choose("_atom_type.", "symbol", atom_values("type_symbol"), lambda k: {"symbol": quote(k)})
    choose("_atom_sites_alt.", "id", atom_values("label_alt_id"), lambda k: {"id": quote(k), "details": quote("Identifier retained from source atom_site; no conformer ensemble inferred")})
    footnotes = atom_values("footnote_id")
    if footnotes:
        choose("_atom_sites_footnote.", "id", footnotes)
    # Unrecognized foreign-key-shaped columns cannot safely survive omission of
    # their target categories. Ordinary extra literal/numeric columns are kept.
    known_ids = {"id", "label_atom_id", "label_alt_id", "label_comp_id", "label_asym_id", "label_entity_id", "label_seq_id",
                 "auth_atom_id", "auth_comp_id", "auth_asym_id", "auth_seq_id", "footnote_id", "pdbx_pdb_segment_id",
                 "pdbx_pdb_strand_id", "pdbx_auth_alt_id", "pdbx_auth_asym_id", "pdbx_auth_comp_id", "pdbx_auth_seq_id"}
    if atom_values("calc_attached_atom") - atom_values("id"):
        raise PreparationError("calc_attached_atom references a missing or removed atom; preserve its target or omit this unsupported selection")
    if atom_values("chemical_conn_number"):
        raise PreparationError("chemical_conn_number requires an unsupported chemical connectivity table; cannot emit unresolved references")
    for name in kept[0]["source_fields"]:
        if name.endswith("_id") and name not in known_ids and atom_values(name):
            raise PreparationError(f"Unsupported atom_site reference field {name}; target annotations cannot be validated safely")
    annotations = []
    if source.format == "cif":
        for name, data in source.categories.items():
            in_count = len(next(iter(data.values()))) if data else 0
            if name == "_atom_site.":
                annotations.append({"category": name, "action": "retained" if len(kept) == in_count else "filtered",
                                    "input_rows": in_count, "output_rows": len(kept), "omitted_columns": [],
                                    "reason": "Original atom_site column tokens retained in source row order"})
                continue
            target = output.get(name, {})
            omitted = [key for key in data if key.casefold() not in FIELDS.get(name, set())]
            out_count = len(next(iter(target.values()))) if target else 0
            action = "omitted" if not target else "retained" if in_count == out_count and not omitted else "filtered"
            annotations.append({"category": name, "action": action, "input_rows": in_count, "output_rows": out_count,
                                "omitted_columns": omitted, "reason": "Validated supporting references; sequence descriptions remain source annotations" if target else "Unvalidated or unneeded source annotation omitted to avoid stale coordinate references"})
    else:
        for record, count in source.record_counts.items():
            out_count = sum(a["residue"]["group_pdb"] == record for a in kept) if record in {"ATOM", "HETATM"} else 0
            converted = record in {"ATOM", "HETATM", "MODEL", "ENDMDL", "TER"}
            annotations.append({"category": record, "action": "replaced" if converted else "omitted", "input_rows": count,
                                "output_rows": out_count, "omitted_columns": [], "reason": "Fixed-column coordinates/identities and model/TER organization represented in mmCIF and source map" if converted else "PDB annotation not reinterpreted; original source file retains it"})
    for name, cat in output.items():
        if name not in source.categories:
            annotations.append({"category": name, "action": "replaced", "input_rows": 0,
                                "output_rows": len(next(iter(cat.values()))), "omitted_columns": [],
                                "reason": "Derived supporting identifiers/classification from full source coordinates; observed sequence only when synthesized"})
    return output, annotations, generated
