"""Source-token oracles and explicit synthetic selection cases, not experiments."""
from pathlib import Path
import csv
import hashlib
import io
import json

import gemmi
import pytest

from engines.preparation.prepare import (CSV_COLUMNS, PreparationCancelled, PreparationError,
                                         inspect_structure, prepare_structure, validate_input)
from engines.structure.parser import _parse_cif

FIXTURES = Path(__file__).parent / "fixtures"
SYNTHETIC = Path(__file__).parent / "preparation-fixtures"


def atom_table(content):
    block = gemmi.cif.read_string(content.decode("utf-8-sig"), check_level=2).sole_block()
    table = block.find_mmcif_category("_atom_site.")
    return list(table.tags), [list(row) for row in table]


def run(content, parameters=None, fmt="cif"):
    result = prepare_structure(content, fmt, parameters or {}, Path("unused"))
    return result["report"], {a["name"]: a["content"] for a in result["artifacts"]}


@pytest.mark.parametrize("name", ["1CRN.cif", "1STP.cif", "1CA2.cif", "1D3Z.cif"])
def test_real_default_exact_atom_tokens_and_input_immutability(name):
    path = FIXTURES / name
    raw = path.read_bytes()
    report, artifacts = run(raw)
    assert path.read_bytes() == raw
    assert atom_table(artifacts["prepared.cif"]) == atom_table(raw)
    assert report["input"]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert report["metrics"]["removed_atoms"] == 0
    assert report["metrics"]["input_atoms"] == len(report["atoms"])
    assert _parse_cif(artifacts["prepared.cif"].decode())["summary"]["atom_count"] == report["metrics"]["output_atoms"]


def test_full_chain_keys_and_defaults():
    raw = (SYNTHETIC / "selection-complex.cif").read_bytes()
    options = inspect_structure(raw, "cif")
    assert len(options["chains"]) == 12
    assert '["7","A","X",0]' in {c["key"] for c in options["chains"]}
    assert '["7","A","Y",0]' in {c["key"] for c in options["chains"]}
    assert '["7","","Q",0]' in {c["key"] for c in options["chains"]}
    report, artifacts = run(raw)
    assert atom_table(raw) == atom_table(artifacts["prepared.cif"])
    assert report["parameters"] == {"model_ids": None, "chain_keys": None, "component_kinds": ["polymer", "ligand", "metal", "water"],
                                    "comp_ids": None, "altloc_policy": "all", "altloc_label": None}


def test_synthetic_selection_and_every_csv_cell():
    raw = (SYNTHETIC / "selection-complex.cif").read_bytes()
    params = {"model_ids": ["7"], "component_kinds": ["polymer", "metal"], "altloc_policy": "highest_occupancy"}
    report, artifacts = run(raw, params)
    tags, original = atom_table(raw)
    kept_indices = [1, 2, 3, 6, 7, 8, 11, 13, 14, 15]
    assert atom_table(artifacts["prepared.cif"])[1] == [original[i - 1] for i in kept_indices]
    assert report["conformer_decisions"][0]["scores"] == {"A": 0.65, "B": 0.35}
    assert report["metrics"]["output_atoms"] == 10
    reader = csv.DictReader(io.StringIO(artifacts["atom_changes.csv"].decode()))
    assert reader.fieldnames == CSV_COLUMNS
    for row, atom in zip(list(reader), report["atoms"], strict=True):
        assert int(row["source_index"]) == atom["source_index"]
        assert row["action"] == ("kept" if atom["source_index"] in kept_indices else "removed")
        assert row["output_atom_id"] == (str(atom["source_index"]) if row["action"] == "kept" else "")
        for key in CSV_COLUMNS:
            if key in atom:
                expected = atom[key]
            elif key == "output_atom_id":
                continue
            else:
                expected = atom["source"][key]
            assert row[key] == ("" if expected is None else str(expected))
    assert report["atoms"][3]["reason"] == "altloc_filtered"
    assert report["atoms"][8]["reason"] == "component_kind_filtered"
    assert report["atoms"][15]["reason"] == "model_filtered"


@pytest.mark.parametrize("params,expected", [({"model_ids": ["19"]}, list(range(16, 31))),
    ({"chain_keys": ['["7","A","Y",0]']}, [6, 7, 8]), ({"comp_ids": ["ZN"]}, [11, 26]),
    ({"component_kinds": ["water"]}, [12, 27]), ({"model_ids": ["7"], "comp_ids": ["LIG"]}, [9, 10])])
def test_exact_intersecting_filters(params, expected):
    report, artifacts = run((SYNTHETIC / "selection-complex.cif").read_bytes(), params)
    assert [a["source_index"] for a in report["atoms"] if a["action"] == "kept"] == expected
    assert len(atom_table(artifacts["prepared.cif"])[1]) == len(expected)


@pytest.mark.parametrize("params", [{"model_ids": []}, {"model_ids": [7]}, {"model_ids": ["7", "7"]},
    {"model_ids": ["unknown"]}, {"chain_keys": ["A"]}, {"component_kinds": []}, {"component_kinds": None},
    {"component_kinds": ["protein"]}, {"comp_ids": ["zn"]}, {"altloc_policy": "best"}, {"altloc_policy": False},
    {"altloc_policy": "label"}, {"altloc_policy": "label", "altloc_label": "."}, {"altloc_label": "A"},
    {"altloc_policy": "label", "altloc_label": "Z"}, {"model_ids": ["7"], "chain_keys": ['["19","A","X",0]']},
    {"component_kinds": ["water"], "comp_ids": ["GLY"]}, {"shell": "command"}])
def test_invalid_or_empty_selection(params):
    with pytest.raises(PreparationError):
        validate_input((SYNTHETIC / "selection-complex.cif").read_bytes(), "cif", params)


def modified(change):
    block = gemmi.cif.read_file(str(SYNTHETIC / "selection-complex.cif")).sole_block()
    data = block.get_mmcif_category("_atom_site.", raw=True)
    change(data)
    block.set_mmcif_category("_atom_site.", data, raw=True)
    return block.as_string().encode()


def test_raw_precision_esd_nulls_and_literal_extra_columns():
    def change(data):
        data["Cartn_x"][0] = "1.234567890(12)"
        data["B_iso_or_equiv"][0] = "?"
        data["pdbx_PDB_ins_code"][0] = "."
        data["auth_asym_id"][0] = "''"
    raw = modified(change)
    report, artifacts = run(raw)
    assert atom_table(artifacts["prepared.cif"]) == atom_table(raw)
    assert report["atoms"][0]["source"]["raw_coordinates"]["x"] == "1.234567890(12)"


@pytest.mark.parametrize("change,message", [
    (lambda d: d["occupancy"].__setitem__(1, "?"), "finite occupancies"),
    (lambda d: d["occupancy"].__setitem__(1, "1.1"), "finite occupancies"),
    (lambda d: d["label_atom_id"].__setitem__(4, "OTHER"), "identical atom-name sets"),
    (lambda d: d["label_atom_id"].__setitem__(0, "CA"), "Shared blank"),
    (lambda d: d["label_atom_id"].__setitem__(2, "CA"), "Duplicate atom"),
    (lambda d: (d["label_comp_id"].__setitem__(3, "ALA"), d["auth_comp_id"].__setitem__(3, "ALA")), "microheterogeneous"),
    (lambda d: d["label_alt_id"].__setitem__(1, "?"), "Unknown altloc"),
])
def test_ambiguous_conformer_rejected(change, message):
    with pytest.raises(PreparationError, match=message):
        run(modified(change), {"altloc_policy": "highest_occupancy"})


def test_tie_rejected_but_explicit_label_retains_shared_blank():
    raw = (SYNTHETIC / "equal-occupancy.cif").read_bytes()
    with pytest.raises(PreparationError, match="tie"):
        run(raw, {"altloc_policy": "highest_occupancy"})
    report, artifacts = run(raw, {"model_ids": ["7"], "altloc_policy": "label", "altloc_label": "B"})
    assert [a["source_index"] for a in report["atoms"] if a["action"] == "kept"] == [1, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]
    assert report["conformer_decisions"][0]["selected_label"] == "B"
    assert atom_table(artifacts["prepared.cif"])[1][1][4] == "B"


def test_annotation_inventory_and_internal_references():
    raw = (SYNTHETIC / "selection-complex.cif").read_bytes()
    report, artifacts = run(raw, {"model_ids": ["7"], "component_kinds": ["polymer"], "altloc_policy": "highest_occupancy"})
    before = gemmi.cif.read_string(raw.decode()).sole_block()
    after = gemmi.cif.read_string(artifacts["prepared.cif"].decode()).sole_block()
    assert set(before.get_mmcif_category_names()) <= {a["category"] for a in report["annotations"]}
    for name in ("_struct_conn.", "_pdbx_struct_assembly.", "_pdbx_struct_assembly_gen.", "_test_annotation."):
        assert not after.get_mmcif_category(name)
        assert next(a for a in report["annotations"] if a["category"] == name)["action"] == "omitted"
    data = after.get_mmcif_category("_atom_site.")
    for atom_field, category, key in [("label_entity_id", "_entity.", "id"), ("label_asym_id", "_struct_asym.", "id"),
                                    ("label_comp_id", "_chem_comp.", "id"), ("type_symbol", "_atom_type.", "symbol"),
                                    ("label_alt_id", "_atom_sites_alt.", "id")]:
        ids = set(after.get_mmcif_category(category)[key])
        assert {v for v in data[atom_field] if v is not None and v is not False} <= ids
    mapping = after.get_mmcif_category("_structuralab_source_atom.")
    assert mapping["output_atom_id"] == data["id"]


def pdb_atom(serial=1, chain="", seq=-2, insertion="A", x="1.100", alt="", occupancy="1.00"):
    return f"ATOM  {serial:5d}  CA {alt:1}GLY {chain:1}{seq:4d}{insertion:1}   {x:>8}{'2.200':>8}{'3.300':>8}{occupancy:>6}{'20.00':>6}{'':10} C  "


def test_pdb_blank_chain_ter_models_reused_serials_and_stable_derived_ids():
    raw = "\n".join(["HEADER    EXPLICITLY SYNTHETIC", "MODEL        7", pdb_atom(), "TER", pdb_atom(2, x="4.400"),
                     "ENDMDL", "MODEL       19", pdb_atom(x="5.500"), "ENDMDL", "END"]).encode()
    options = inspect_structure(raw, "pdb")
    assert [c["key"] for c in options["chains"]] == ['["7","",null,0]', '["7","",null,1]', '["19","",null,0]']
    report, artifacts = run(raw, fmt="pdb")
    block = gemmi.cif.read_string(artifacts["prepared.cif"].decode()).sole_block()
    atoms = block.get_mmcif_category("_atom_site.", raw=True)
    assert atoms["Cartn_x"] == ["1.100", "4.400", "5.500"]
    assert atoms["auth_seq_id"] == ["-2"] * 3
    assert atoms["pdbx_PDB_ins_code"] == ["A"] * 3
    assert atoms["pdbx_PDB_model_num"] == ["7", "7", "19"]
    assert atoms["id"] == ["1", "2", "3"]
    assert len(set(atoms["label_asym_id"][:2])) == 2
    mapping = block.get_mmcif_category("_structuralab_source_atom.")
    assert mapping["source_serial"] == ["1", "2", "1"]
    assert mapping["source_segment_index"] == ["0", "1", "0"]
    assert any("unique output atom IDs" in warning for warning in report["warnings"])
    assert all("id" in atom["output"]["derived_fields"] for atom in report["atoms"])
    subset, files = run(raw, {"model_ids": ["19"]}, fmt="pdb")
    out = gemmi.cif.read_string(files["prepared.cif"].decode()).sole_block().get_mmcif_category("_atom_site.")
    assert out["id"] == ["3"]
    assert out["label_asym_id"] == [gemmi.cif.as_string(atoms["label_asym_id"][2])]
    assert subset["atoms"][2]["source"]["serial"] == "1"


def test_real_pdb_fixed_fields_and_unique_serials():
    raw = (FIXTURES / "1CRN.pdb").read_bytes()
    report, artifacts = run(raw, fmt="pdb")
    source = [line for line in raw.decode().splitlines() if line[:6] in {"ATOM  ", "HETATM"}]
    data = gemmi.cif.read_string(artifacts["prepared.cif"].decode()).sole_block().get_mmcif_category("_atom_site.", raw=True)
    for i, line in enumerate(source):
        assert data["id"][i] == line[6:11].strip()
        assert data["Cartn_x"][i] == line[30:38].strip()
        assert data["Cartn_y"][i] == line[38:46].strip()
        assert data["Cartn_z"][i] == line[46:54].strip()
        assert data["occupancy"][i] == line[54:60].strip()
        assert data["B_iso_or_equiv"][i] == line[60:66].strip()
        assert "id" not in report["atoms"][i]["output"]["derived_fields"]
    parsed = _parse_cif(artifacts["prepared.cif"].decode())
    assert parsed["summary"]["atom_count"] == 327
    assert parsed["summary"]["polymer_residue_count"] == 46


def test_reference_failures_and_duplicate_source_ids():
    for mutate, message in [
        (lambda d: d["id"].__setitem__(1, d["id"][0]), "globally unique"),
        (lambda d: d["label_entity_id"].__setitem__(0, "999"), "conflicting entities"),
        (lambda d: d["label_seq_id"].__setitem__(0, "999"), "entity_poly_seq"),
        (lambda d: d.update({"unknown_reference_id": ["ref"] * len(d["id"])}), "Unsupported atom_site reference"),
    ]:
        with pytest.raises(PreparationError, match=message):
            run(modified(mutate))


def test_input_and_output_bounds_and_cancel(monkeypatch):
    import engines.preparation.prepare as engine
    raw = (SYNTHETIC / "selection-complex.cif").read_bytes()
    with pytest.raises(PreparationCancelled):
        prepare_structure(raw, "cif", {}, Path("unused"), cancelled=lambda: True)
    calls = 0
    def later():
        nonlocal calls
        calls += 1
        return calls == 4
    with pytest.raises(PreparationCancelled):
        prepare_structure(raw, "cif", {}, Path("unused"), cancelled=later)
    with pytest.raises(PreparationError, match="25 MB"):
        inspect_structure(b"a" * (25 * 1024 * 1024 + 1), "pdb")
    with pytest.raises(PreparationError, match="100,000 atom rows"):
        inspect_structure((pdb_atom() + "\n").encode() * 100001, "pdb")
    monkeypatch.setitem(engine.LIMITS, "max_output_bytes", 100)
    with pytest.raises(PreparationError, match="100 MB"):
        run(raw)


def test_pdb_polymer_type_conflict_between_models_is_rejected():
    peptide = pdb_atom(chain="A", seq=1)
    nucleotide = peptide.replace("GLY", " DA").replace(" CA ", " P  ")[:-4] + " P  "
    raw = "\n".join(["MODEL        1", peptide, "ENDMDL", "MODEL        2", nucleotide, "ENDMDL"]).encode()
    with pytest.raises(PreparationError, match="conflicting polymer types"):
        run(raw, fmt="pdb")


def test_non_id_reference_columns_do_not_become_dangling():
    def attached(data):
        data["calc_attached_atom"] = ["."] * len(data["id"])
        data["calc_attached_atom"][0] = "11"
    raw = modified(attached)
    assert atom_table(run(raw)[1]["prepared.cif"])[1] == atom_table(raw)[1]
    with pytest.raises(PreparationError, match="calc_attached_atom"):
        run(raw, {"component_kinds": ["polymer"]})
    with pytest.raises(PreparationError, match="chemical_conn_number"):
        run(modified(lambda data: data.update({"chemical_conn_number": ["1"] * len(data["id"])})))
