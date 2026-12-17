"""Source geometry oracles: real public files and explicitly synthetic cases."""
import csv
from decimal import Decimal, localcontext
import hashlib
import io
import json
from pathlib import Path
import struct

import gemmi
import pytest

from engines.geometry import distance, source

FIXTURES = Path(__file__).parent / "fixtures"
PREPARATION_FIXTURES = Path(__file__).parent / "preparation-fixtures"
TAGS = ["group_PDB", "id", "type_symbol", "label_atom_id", "label_alt_id", "label_comp_id", "label_asym_id",
        "label_entity_id", "label_seq_id", "pdbx_PDB_ins_code", "Cartn_x", "Cartn_y", "Cartn_z", "occupancy",
        "B_iso_or_equiv", "auth_seq_id", "auth_comp_id", "auth_asym_id", "auth_atom_id", "pdbx_PDB_model_num"]


def row(**changes):
    result = dict(zip(TAGS, ["ATOM", "1", "C", "CA", ".", "GLY", "L", "1", "1", "?", "0", "0", "0", "1", "20", "101", "GLY", "AUTHOR", "CA", "1"]))
    result.update({key: str(value) for key, value in changes.items()})
    return result


def cif(rows):
    return ("data_SYNTHETIC_DISTANCE_SOFTWARE_FIXTURE\nloop_\n" + "\n".join("_atom_site." + tag for tag in TAGS) + "\n" +
            "\n".join(" ".join(item[tag] if item[tag] in {".", "?"} else gemmi.cif.quote(item[tag]) for tag in TAGS) for item in rows) + "\n#\n").encode()


def parameters(a=1, b=2, model="1"):
    return {"model_id": model, "atom_a_index": a, "atom_b_index": b}


def measure(content, tmp_path, params=None, fmt="cif"):
    return distance.measure_distance(content, fmt, parameters() if params is None else params, tmp_path)


def decimal_oracle(a, b):
    with localcontext() as context:
        context.prec = 50
        return float(sum((Decimal(y) - Decimal(x)) ** 2 for x, y in zip(a, b)).sqrt())


def test_synthetic_345_and_zero_distance_exact_artifacts(tmp_path):
    content = cif([row(), row(id=2, Cartn_x=3, Cartn_y=4), row(id=3)])
    output = measure(content, tmp_path)
    report = output["report"]
    assert report["distance_angstrom"] == 5
    assert report["delta"] == {"x": 3, "y": 4, "z": 0}
    assert report["input"]["sha256"] == hashlib.sha256(content).hexdigest()
    assert report["method"]["transform_applied"] is report["method"]["periodic"] is False
    assert report["atom_a"]["raw_coordinates"] == {"x": "0", "y": "0", "z": "0"}
    artifacts = {item["name"]: item for item in output["artifacts"]}
    assert json.loads(artifacts["distance.json"]["content"]) == report
    csv_rows = list(csv.DictReader(io.StringIO(artifacts["selected_atoms.csv"]["content"].decode("utf-8-sig"))))
    assert [item["endpoint"] for item in csv_rows] == ["A", "B"]
    assert all(item["input_sha256"] == report["input"]["sha256"] and item["input_format"] == "cif" and
               item["tool_id"] == "atom_distance" and item["tool_version"] == distance.TOOL_VERSION and
               item["parser_version"] == report["parser_version"] for item in csv_rows)
    assert json.loads(csv_rows[1]["source_fields_json"])["cartn_x"] == "3"
    assert measure(content, tmp_path, parameters(1, 3))["report"]["distance_angstrom"] == 0


def test_high_precision_source_not_float32_display(tmp_path):
    xyz_a = ["12345.123456789", "-8.123456789", "0.0000000123"]
    xyz_b = ["12345.123500239", "-8.123450001", "-0.0000000123"]
    content = cif([row(**dict(zip(("Cartn_x", "Cartn_y", "Cartn_z"), xyz_a))),
                   row(id=2, **dict(zip(("Cartn_x", "Cartn_y", "Cartn_z"), xyz_b)))])
    report = measure(content, tmp_path)["report"]
    assert report["distance_angstrom"] == pytest.approx(decimal_oracle(xyz_a, xyz_b), abs=2e-12)
    assert struct.unpack("f", struct.pack("f", float(xyz_a[0])))[0] == struct.unpack("f", struct.pack("f", float(xyz_b[0])))[0]
    assert report["atom_a"]["raw_coordinates"]["x"] == xyz_a[0]


@pytest.mark.parametrize("filename", ["1CRN.pdb", "1CRN.cif"])
def test_real_crambin_distance_against_independent_source_tokens(tmp_path, filename):
    path = FIXTURES / filename
    content = path.read_bytes()
    if path.suffix == ".pdb":
        rows = [line for line in content.decode().splitlines() if line[:6] in {"ATOM  ", "HETATM"}]
        coordinates = [[line[start:start+8].strip() for start in (30, 38, 46)] for line in rows]
    else:
        table = gemmi.cif.read_string(content.decode()).sole_block().find(["_atom_site.Cartn_x", "_atom_site.Cartn_y", "_atom_site.Cartn_z"])
        coordinates = [list(item) for item in table]
    report = measure(content, tmp_path, parameters(1, len(coordinates)), path.suffix[1:])["report"]
    assert len(coordinates) == report["input"]["atom_count"] == 327
    assert report["distance_angstrom"] == pytest.approx(decimal_oracle(coordinates[0], coordinates[-1]), rel=1e-14)
    assert report["atom_b"]["source_atom_index"] == 327
    assert path.read_bytes() == content


def test_pdb_nonsequential_models_duplicate_serial_ter_blank_chain(tmp_path):
    content = (PREPARATION_FIXTURES / "blank-duplicate-serial.pdb").read_bytes()
    options = distance.inspect_structure(content, "pdb")
    assert [(m["model_id"], m["model_index"]) for m in options["models"]] == [("7", 0), ("12", 1)]
    atoms = options["atoms"]
    assert atoms[0]["serial"] == atoms[9]["serial"] == "1"
    assert atoms[0]["auth_asym_id"] == atoms[5]["auth_asym_id"] == ""
    assert atoms[0]["chain_key"] != atoms[5]["chain_key"]
    assert (atoms[0]["segment_index"], atoms[5]["segment_index"]) == (0, 1)
    assert atoms[0]["source_row"] == 4 and atoms[0]["source_row_kind"] == "pdb_line"
    assert atoms[0]["label_atom_id"] is atoms[0]["label_asym_id"] is None
    report = measure(content, tmp_path, parameters(1, 6, "7"), "pdb")["report"]
    assert report["distance_angstrom"] == 12
    assert report["atom_a"]["source_fields"]["serial"] == "    1"
    assert report["atom_a"]["raw_coordinates"]["x"] == "   0.000"
    with pytest.raises(ValueError, match="same explicitly selected"):
        measure(content, tmp_path, parameters(1, 10, "7"), "pdb")


def test_auth_label_altloc_insertion_and_atom_rows_retained(tmp_path):
    content = cif([row(id="serial-X", auth_seq_id="-2", pdbx_PDB_ins_code="A", label_alt_id="A", auth_atom_id="CX", label_atom_id="CA"),
                   row(id="serial-X", auth_seq_id="-2", pdbx_PDB_ins_code="A", label_alt_id="B", Cartn_x=2)])
    report = measure(content, tmp_path)["report"]
    assert report["distance_angstrom"] == 2
    atom = report["atom_a"]
    assert atom["serial"] == report["atom_b"]["serial"] == "serial-X"
    assert (atom["auth_atom_id"], atom["label_atom_id"], atom["auth_seq_id"], atom["label_seq_id"], atom["insertion_code"]) == ("CX", "CA", "-2", "1", "A")
    assert (atom["auth_asym_id"], atom["label_asym_id"]) == ("AUTHOR", "L")
    assert any("may not coexist" in warning for warning in report["warnings"])
    assert atom["source_row_kind"] == "atom_site_row" and atom["source_row"] == 1


def test_source_order_not_residue_grouped_order_and_interleaved_model_warning(tmp_path):
    content = cif([row(), row(id=2, auth_seq_id=102, label_seq_id=2), row(id=3, Cartn_x=5),
                   row(id=4, pdbx_PDB_model_num=7), row(id=5, Cartn_x=6)])
    directory = distance.inspect_structure(content, "cif")
    assert [a["serial"] for a in directory["atoms"]] == ["1", "2", "3", "4", "5"]
    assert not any(model["viewer_compatible"] for model in directory["models"])
    result = measure(content, tmp_path, parameters(3, 5))["report"]
    assert result["distance_angstrom"] == 1
    assert any("interleaved" in warning for warning in result["warnings"])


@pytest.mark.parametrize("bad", [{}, {"model_id": "1", "atom_a_index": True, "atom_b_index": 2},
    parameters(1.0, 2), parameters("1", 2), parameters(0, 2), parameters(-1, 2), parameters(1, 100001),
    parameters(1, 1), parameters(1, 2, 1), parameters(1, 2, ""), {**parameters(), "x": 8}])
def test_strict_parameters_reject_coercions_and_coordinate_injection(tmp_path, bad):
    with pytest.raises(ValueError):
        measure(cif([row(), row(id=2)]), tmp_path, bad)


@pytest.mark.parametrize("bad", [parameters(1, 3), parameters(1, 2, "7")])
def test_unknown_source_atom_or_model_rejected(tmp_path, bad):
    with pytest.raises(ValueError):
        measure(cif([row(), row(id=2)]), tmp_path, bad)


@pytest.mark.parametrize("token", ["nan", "inf", "-inf", ".", "?", "not-a-number"])
def test_nonfinite_or_missing_coordinates_rejected(tmp_path, token):
    with pytest.raises(ValueError):
        measure(cif([row(), row(id=2, Cartn_x=token)]), tmp_path)


def test_esd_and_null_identity_tokens_preserved(tmp_path):
    report = measure(cif([row(auth_asym_id="?", auth_seq_id=".", Cartn_x="1.23(4)"), row(id=2, Cartn_x="2.23e0")]), tmp_path)["report"]
    assert report["distance_angstrom"] == 1
    assert report["atom_a"]["raw_coordinates"]["x"] == "1.23(4)"
    assert report["atom_a"]["source_fields"]["auth_asym_id"] == "?"
    assert report["atom_a"]["source_fields"]["auth_seq_id"] == "."


def test_bounds_malformed_input_and_cooperative_cancellation(tmp_path, monkeypatch):
    content = cif([row(), row(id=2)])
    with pytest.raises(distance.DistanceCancelled):
        distance.measure_distance(content, "cif", parameters(), tmp_path, cancelled=lambda: True)
    monkeypatch.setattr(source, "MAX_INPUT_BYTES", len(content) - 1)
    with pytest.raises(ValueError, match="25 MiB"):
        measure(content, tmp_path)
    monkeypatch.setattr(source, "MAX_INPUT_BYTES", len(content) + 1)
    monkeypatch.setattr(source, "MAX_ATOMS", 1)
    with pytest.raises(ValueError, match="100,000"):
        measure(content, tmp_path)
    for bad in (b"", b"\xff", b"data_bad\x00", b"data_bad\nloop_\n_atom_site.Cartn_x\n"):
        with pytest.raises(ValueError):
            distance.inspect_structure(bad, "cif")
