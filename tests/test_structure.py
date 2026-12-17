"""Public references and explicitly SYNTHETIC software fixtures, not experiments."""
from pathlib import Path
import hashlib
import json

import gemmi
import pytest

from engines.structure.parser import PARSER_VERSION, parse_fasta, parse_structure
from engines.structure.mapping import COLUMNS, residue_mapping

FIXTURES = Path(__file__).parent / "fixtures"
TAGS = ["group_PDB", "id", "type_symbol", "label_atom_id", "label_alt_id", "label_comp_id",
        "label_asym_id", "label_entity_id", "label_seq_id", "pdbx_PDB_ins_code", "Cartn_x", "Cartn_y", "Cartn_z",
        "occupancy", "B_iso_or_equiv", "auth_seq_id", "auth_comp_id", "auth_asym_id", "auth_atom_id", "pdbx_PDB_model_num"]


def cif_row(**changes):
    row = dict(zip(TAGS, ["ATOM", "1", "C", "CA", ".", "GLY", "L", "1", "1", "?", "1.0", "2.0", "3.0",
                          "1.0", "20.0", "101", "GLY", "AUTHOR", "CA", "1"]))
    row.update({key: str(value) for key, value in changes.items()})
    return row


def cif_text(rows, metadata=""):
    return "data_explicitly_synthetic\n" + metadata + "\nloop_\n" + "\n".join("_atom_site." + tag for tag in TAGS) + "\n" + "\n".join(" ".join(row[tag] if row[tag] in {".", "?"} else gemmi.cif.quote(row[tag]) for tag in TAGS) for row in rows) + "\n#\n"


def pdb_atom(serial=1, name=" CA ", alt="", comp="GLY", chain="A", seq="1", ins="", x="11.000", y="12.000", z="13.000", group="ATOM", element="C"):
    return f"{group:<6}{serial:>5} {name:4}{alt:1}{comp:>3} {chain:1}{seq:>4}{ins:1}   {x:>8}{y:>8}{z:>8}{'1.00':>6}{'20.00':>6}{'':10}{element:>2}  "


def record(name, fields):
    chars = list(" " * 80)
    chars[:len(name)] = name
    for start, value in fields:
        chars[start:start + len(value)] = value
    return "".join(chars)


def parse_synthetic(tmp_path, text, fmt="cif"):
    path = tmp_path / ("SYNTHETIC_EDGECASE." + fmt)
    path.write_text(text, encoding="utf-8")
    return parse_structure(path, fmt)


def test_real_fixture_hashes_and_input_immutability():
    manifest = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["files"]) == 5
    for source in manifest["files"]:
        path = FIXTURES / source["filename"]
        before = path.read_bytes()
        assert hashlib.sha256(before).hexdigest() == source["sha256"]
        assert source["source_url"].startswith("https://files.rcsb.org/download/")
        result = parse_structure(path, path.suffix[1:])
        assert result["parser_version"] == PARSER_VERSION
        assert path.read_bytes() == before
        json.dumps(result, allow_nan=False)


def test_real_missing_annotations_and_observed_sequence_only():
    result = parse_structure(FIXTURES / "1CA2.cif", "cif")
    assert len(result["missing_residues"]) == 3
    assert {row["auth_seq_id"] for row in result["missing_residues"]} == {"2", "3", "261"}
    assert all(row["annotation"] == "unobserved" for row in result["missing_residues"])
    assert len(result["chains"][0]["sequence"]) == 256
    assert len("".join(result["metadata"]["header_sequences"][0]["sequence"].split())) == 259


def test_pdb_insertion_altloc_negative_residue_and_original_names(tmp_path):
    text = "\n".join([pdb_atom(seq="-2"), pdb_atom(2, alt="A", seq="10", ins="A"), pdb_atom(3, alt="B", seq="10", ins="A"), pdb_atom(4, seq="10", ins="B")])
    result = parse_synthetic(tmp_path, text, "pdb")
    assert result["summary"]["atom_count"] == 4
    assert result["summary"]["residue_count"] == 3
    assert result["summary"]["altloc_atom_count"] == 2
    assert [(r["auth_seq_id"], r["insertion_code"]) for r in result["residues"]] == [("-2", ""), ("10", "A"), ("10", "B")]
    assert result["residues"][1]["altlocs"] == ["A", "B"]
    assert [a["serial"] for a in result["residues"][1]["atoms"]] == ["2", "3"]
    assert result["residues"][0]["atoms"][0]["name_raw"] == " CA "
    assert all(r["label_asym_id"] is None and r["label_seq_id"] is None for r in result["residues"])
    assert result["chains"][0]["sequence"] == "GGG"
    assert result["missing_residues"] == []


def test_pdb_model_numbers_remain_source_numbers(tmp_path):
    text = "\n".join(["MODEL        7", pdb_atom(), "ENDMDL", "MODEL       12", pdb_atom(x="21.000"), "ENDMDL"])
    result = parse_synthetic(tmp_path, text, "pdb")
    assert [model["model_id"] for model in result["models"]] == ["7", "12"]
    assert [model["index"] for model in result["models"]] == [0, 1]
    assert result["summary"]["model_count"] == result["summary"]["chain_count"] == 2
    assert len({chain["key"] for chain in result["chains"]}) == 2
    assert [row["observed_sequence_index"] for row in residue_mapping(result)] == [1, 1]


def test_pdb_explicit_missing_annotation_and_modified_residue(tmp_path):
    modres = record("MODRES", [(12, "MSE"), (16, "A"), (18, "   5"), (24, "MET")])
    missing = record("REMARK 465", [(15, "GLY"), (19, "A"), (21, "    4"), (26, "A")])
    seqres = record("SEQRES", [(11, "A"), (19, "GLY MSE GLY")])
    result = parse_synthetic(tmp_path, "\n".join([modres, missing, seqres, pdb_atom(comp="MSE", seq="5", group="HETATM"), pdb_atom(2, seq="100")]), "pdb")
    assert result["chains"][0]["sequence"] == "MG"
    assert result["summary"]["polymer_residue_count"] == 2
    assert result["missing_residues"] == [{"model_id": None, "auth_asym_id": "A", "label_asym_id": None, "auth_seq_id": "4", "label_seq_id": None, "insertion_code": "A", "comp_id": "GLY", "annotation": "unobserved", "source": "REMARK 465"}]


def test_cif_author_label_ids_insertion_altloc_and_model_numbers(tmp_path):
    rows = [cif_row(auth_seq_id="-1", label_seq_id="4", pdbx_PDB_ins_code="A", pdbx_PDB_model_num="8", label_alt_id="A"),
            cif_row(id="2", auth_seq_id="-1", label_seq_id="4", pdbx_PDB_ins_code="A", pdbx_PDB_model_num="8", label_alt_id="B"),
            cif_row(id="3", auth_seq_id="301", label_seq_id="9", pdbx_PDB_model_num="11")]
    result = parse_synthetic(tmp_path, cif_text(rows))
    assert result["summary"]["atom_count"] == 3
    assert [m["model_id"] for m in result["models"]] == ["8", "11"]
    first = result["residues"][0]
    assert (first["auth_asym_id"], first["label_asym_id"], first["auth_seq_id"], first["label_seq_id"], first["insertion_code"]) == ("AUTHOR", "L", "-1", "4", "A")
    assert first["altlocs"] == ["A", "B"]
    mapping = residue_mapping(result)
    assert list(mapping[0]) == COLUMNS
    assert mapping[0]["observed_sequence_index"] == 1
    assert mapping[0]["auth_seq_id"] != mapping[0]["label_seq_id"]


def test_cif_same_author_chain_distinct_label_chains_do_not_merge(tmp_path):
    result = parse_synthetic(tmp_path, cif_text([cif_row(label_asym_id="L:1"), cif_row(id="2", label_asym_id="L:2")]))
    assert result["summary"]["chain_count"] == 1
    assert result["summary"]["residue_count"] == 2
    assert len({r["key"] for r in result["residues"]}) == 2
    assert result["chains"][0]["label_asym_ids"] == ["L:1", "L:2"]
    assert result["chains"][0]["sequence"] == "GG"
    assert [r["observed_sequence_index"] for r in residue_mapping(result)] == [1, 2]


def test_cif_entity_based_modified_polymer_and_free_amino_acid(tmp_path):
    metadata = "loop_\n_entity.id\n_entity.type\n1 polymer\n2 non-polymer\nloop_\n_entity_poly.entity_id\n_entity_poly.type\n1 'polypeptide(L)'\n"
    rows = [cif_row(group_PDB="HETATM", label_comp_id="MSE", auth_comp_id="MSE"),
            cif_row(id="2", group_PDB="HETATM", label_entity_id="2", label_asym_id="FREE", label_seq_id=".", auth_seq_id="201")]
    result = parse_synthetic(tmp_path, cif_text(rows, metadata))
    assert result["residues"][0]["kind"] == "polymer"
    assert result["residues"][0]["one_letter"] == "M"
    assert result["residues"][1]["kind"] == "ligand"
    assert result["chains"][0]["sequence"] == "M"
    assert residue_mapping(result)[1]["observed_sequence_index"] is None


def test_metals_waters_and_metal_containing_ligand_are_distinct(tmp_path):
    base = dict(group_PDB="HETATM", label_seq_id=".", label_entity_id=".")
    rows = [cif_row(**base, id="1", label_comp_id="ZN", auth_comp_id="ZN", label_atom_id="ZN", auth_atom_id="ZN", type_symbol="Zn", auth_seq_id="301"),
            cif_row(**base, id="2", label_comp_id="HOH", auth_comp_id="HOH", label_atom_id="O", auth_atom_id="O", type_symbol="O", auth_seq_id="401"),
            cif_row(**base, id="3", label_comp_id="HEM", auth_comp_id="HEM", label_atom_id="FE", auth_atom_id="FE", type_symbol="Fe", auth_seq_id="501"),
            cif_row(**base, id="4", label_comp_id="HEM", auth_comp_id="HEM", label_atom_id="C1", auth_atom_id="C1", type_symbol="C", auth_seq_id="501")]
    result = parse_synthetic(tmp_path, cif_text(rows))
    assert result["summary"]["metal_count"] == result["summary"]["water_count"] == result["summary"]["ligand_count"] == 1
    assert result["metals"][0]["comp_id"] == "ZN"
    assert result["ligands"][0]["comp_id"] == "HEM"
    assert result["waters"][0]["comp_id"] == "HOH"


def test_microheterogeneity_has_one_observed_site(tmp_path):
    rows = [cif_row(label_comp_id="SER", auth_comp_id="SER", label_alt_id="A"), cif_row(id="2", label_comp_id="CYS", auth_comp_id="CYS", label_alt_id="B")]
    result = parse_synthetic(tmp_path, cif_text(rows))
    assert result["summary"]["polymer_residue_count"] == 2
    assert result["chains"][0]["sequence"] == "X"
    assert [r["observed_sequence_index"] for r in residue_mapping(result)] == [1, 1]
    assert any("Alternate residue identities" in warning for warning in result["warnings"])


def test_zero_occupancy_annotation_is_not_claimed_absent(tmp_path):
    metadata = "loop_\n_pdbx_unobs_or_zero_occ_residues.id\n_pdbx_unobs_or_zero_occ_residues.auth_asym_id\n_pdbx_unobs_or_zero_occ_residues.auth_seq_id\n_pdbx_unobs_or_zero_occ_residues.auth_comp_id\n_pdbx_unobs_or_zero_occ_residues.occupancy_flag\n1 AUTHOR 101 GLY 0\n"
    result = parse_synthetic(tmp_path, cif_text([cif_row(occupancy="0")], metadata))
    assert result["summary"]["atom_count"] == 1
    assert result["missing_residues"][0]["annotation"] == "zero_occupancy"


def test_missing_author_ids_are_not_replaced_with_labels(tmp_path):
    result = parse_synthetic(tmp_path, cif_text([cif_row(auth_asym_id="?", auth_seq_id="?")]))
    residue = result["residues"][0]
    assert residue["auth_asym_id"] == residue["auth_seq_id"] == ""
    assert residue["label_asym_id"] == "L" and residue["label_seq_id"] == "1"


@pytest.mark.parametrize("metadata,expected", [("", "unknown"), ("_exptl.method 'SOLUTION NMR'", "experimental"), ("_ma_model_list.ordinal_id 1", "predicted")])
def test_conservative_provenance(tmp_path, metadata, expected):
    result = parse_synthetic(tmp_path, cif_text([cif_row()], metadata))
    assert result["metadata"]["structure_type"] == expected
    assert result["metadata"]["classification_basis"]


def test_pdb_element_inference_distinguishes_alpha_carbon_and_calcium(tmp_path):
    text = "\n".join([pdb_atom(element=""), pdb_atom(2, name="CA  ", comp="CA", seq="101", group="HETATM", element="")])
    result = parse_synthetic(tmp_path, text, "pdb")
    assert [r["atoms"][0]["element"] for r in result["residues"]] == ["C", "CA"]
    assert result["summary"]["metal_count"] == 1
    assert all(r["atoms"][0]["element_inferred"] for r in result["residues"])


def test_cif_case_insensitive_tags_and_numeric_esd(tmp_path):
    text = cif_text([cif_row(Cartn_x="1.25(2)")]).replace("_atom_site.", "_ATOM_SITE.").replace("Cartn_", "cartn_")
    result = parse_synthetic(tmp_path, text)
    assert result["residues"][0]["atoms"][0]["x"] == 1.25


def test_author_component_and_atom_name_retained_with_label_names(tmp_path):
    result = parse_synthetic(tmp_path, cif_text([cif_row(auth_comp_id="AUTH", label_comp_id="GLY", auth_atom_id="AC", label_atom_id="CA")]))
    residue = result["residues"][0]
    assert residue["comp_id"] == residue["auth_comp_id"] == "AUTH"
    assert residue["label_comp_id"] == "GLY"
    assert residue["one_letter"] == "G"
    assert residue["atoms"][0]["name"] == residue["atoms"][0]["auth_atom_id"] == "AC"
    assert residue["atoms"][0]["label_atom_id"] == "CA"


@pytest.mark.parametrize("annotation", ["TITLE     CRYSTAL STRUCTURE OF AN ALPHAFOLD DESIGNED PROTEIN", "REMARK   3 ALPHAFOLD MODEL USED FOR MOLECULAR REPLACEMENT"])
def test_mentioning_alphafold_does_not_override_experimental_method(tmp_path, annotation):
    text = annotation + "\nEXPDTA    X-RAY DIFFRACTION\n" + pdb_atom()
    assert parse_synthetic(tmp_path, text, "pdb")["metadata"]["structure_type"] == "experimental"


@pytest.mark.parametrize("metadata", ["_entity.type polymer", "_entity_poly.type 'polypeptide(L)'", "_chem_comp.type peptide", "_struct_asym.entity_id 1"])
def test_incomplete_identity_metadata_raises_valueerror(tmp_path, metadata):
    with pytest.raises(ValueError, match="identifier"):
        parse_synthetic(tmp_path, cif_text([cif_row()], metadata))


def test_invalid_element_symbol_not_truncated_by_gemmi(tmp_path):
    with pytest.raises(ValueError, match="element"):
        parse_synthetic(tmp_path, cif_text([cif_row(type_symbol="Carbon")]))


@pytest.mark.parametrize("fmt,text", [
    ("pdb", "HEADER no coordinates"), ("pdb", "ATOM      1"), ("pdb", pdb_atom(x="nan")), ("pdb", pdb_atom(z="inf")),
    ("pdb", "MODEL        1\n" + pdb_atom() + "\nENDMDL\nMODEL        1\n" + pdb_atom()),
    ("cif", "data_x\n_entry.id X"), ("cif", cif_text([cif_row(Cartn_x="nan")])), ("cif", cif_text([cif_row(Cartn_y="inf")])),
    ("cif", cif_text([cif_row()]) + "_dangling.value\n"), ("cif", cif_text([cif_row()]) + "loop_\n_test.a\n_test.b\n1\n"),
    ("cif", "data_x\n_atom_site.Cartn_x 1\n_atom_site.Cartn_y 2\n_atom_site.Cartn_z 3"),
])
def test_malformed_and_nonfinite_structures_rejected(tmp_path, fmt, text):
    with pytest.raises(ValueError):
        parse_synthetic(tmp_path, text, fmt)


def test_explicit_format_for_uuid_filename_and_unsupported_format(tmp_path):
    path = tmp_path / "8bb253cf-489d-43db-b070-f82455764675"
    path.write_text(pdb_atom(), encoding="ascii")
    assert parse_structure(path, "pdb")["summary"]["atom_count"] == 1
    with pytest.raises(ValueError):
        parse_structure(path, "xyz")


def test_fasta_records_duplicates_and_lengths(tmp_path):
    path = tmp_path / "SYNTHETIC.fasta"
    path.write_text(">same synthetic protein\nacdef\nghik\n>same duplicate id nucleotide\nACGTN\n", encoding="utf-8")
    result = parse_fasta(path)
    assert result["summary"] == {"record_count": 2, "residue_count": 14}
    assert result["records"][0] == {"id": "same", "description": "same synthetic protein", "sequence": "ACDEFGHIK", "length": 9}
    assert result["warnings"]


@pytest.mark.parametrize("text", ["", "ACGT", ">x\n", ">\nACGT", ">x\nAC-G", ">x\nAC12", ">x\n>x\nAA", ">x\nAA\x00"])
def test_invalid_fasta_rejected(tmp_path, text):
    path = tmp_path / "SYNTHETIC_INVALID.fa"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        parse_fasta(path)
