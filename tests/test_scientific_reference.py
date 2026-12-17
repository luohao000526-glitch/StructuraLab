"""Independent cross-library/reference checks of publicly sourced structures.

Biopython reads raw fixtures separately from the StructuraLab parser. RCSB entry
summary atom counts can exclude H and use one model, so do not equate them to
the all-model/all-altloc coordinate-row count without matching conventions.
"""
from pathlib import Path
import math
import pytest
from Bio.PDB import PDBParser, MMCIFParser
from engines.structure.parser import parse_structure
from engines.structure.mapping import residue_mapping

FIXTURES = Path(__file__).parent / 'fixtures'


def find_file(name):
    found = [p for p in FIXTURES.rglob('*') if p.is_file() and p.name.lower() == name.lower()]
    assert len(found) == 1, f'Fixture must be recorded exactly once: {name}'
    return found[0]


@pytest.mark.parametrize('name', ['1CRN.pdb', '1CRN.cif', '1STP.cif', '1CA2.cif', '1D3Z.cif'])
def test_independent_coordinate_counts_and_residue_identities(name):
    path = find_file(name)
    fmt = 'pdb' if name.lower().endswith('.pdb') else 'cif'
    result = parse_structure(path, fmt)
    reader = PDBParser(QUIET=True) if fmt == 'pdb' else MMCIFParser(QUIET=True, auth_chains=True, auth_residues=True)
    independent = reader.get_structure(name, str(path))
    expected_atoms, expected_residues, expected_chains = [], [], []
    for model_index, model in enumerate(independent):
        for chain in model:
            expected_chains.append((model_index, chain.id.strip()))
            for residue in chain.get_unpacked_list():
                expected_residues.append((model_index, chain.id.strip(), str(residue.id[1]), residue.id[2].strip(), residue.resname))
                expected_atoms.extend(residue.get_unpacked_list())
    assert result['summary']['model_count'] == len(independent)
    assert result['summary']['chain_count'] == len(expected_chains)
    assert result['summary']['residue_count'] == len(expected_residues)
    assert result['summary']['atom_count'] == len(expected_atoms)
    model_indices = {m['model_id']: m['index'] for m in result['models']}
    actual_ids = [(model_indices[r['model_id']], r['auth_asym_id'], r['auth_seq_id'], r['insertion_code'], r['comp_id']) for r in result['residues']]
    assert sorted(actual_ids) == sorted(expected_residues)
    actual_xyz = sorted((a['x'], a['y'], a['z']) for r in result['residues'] for a in r['atoms'])
    expected_xyz = sorted(tuple(map(float, a.coord)) for a in expected_atoms)
    for actual, expected in zip(actual_xyz, expected_xyz):
        assert all(math.isclose(a, b, abs_tol=2e-5) for a, b in zip(actual, expected))
    assert len(residue_mapping(result)) == len(result['residues'])
    assert sum(m['atom_count'] for m in result['models']) == result['summary']['atom_count']
    assert result['metadata']['structure_type'] == 'experimental'


def test_crambin_reference_and_pdb_cif_agree():
    pdb = parse_structure(find_file('1CRN.pdb'), 'pdb')
    cif = parse_structure(find_file('1CRN.cif'), 'cif')
    for result in (pdb, cif):
        assert result['summary']['polymer_residue_count'] == 46
        assert result['summary']['atom_count'] == 327
        assert result['metadata']['resolution'] == pytest.approx(1.5)
        assert 'X-RAY' in result['metadata']['experimental_method'].upper()
    assert pdb['summary'] == cif['summary']
    assert [c['sequence'] for c in pdb['chains']] == [c['sequence'] for c in cif['chains']]


def test_reference_ligand_metal_and_nmr_features():
    stp = parse_structure(find_file('1STP.cif'), 'cif')
    assert any(r['comp_id'] == 'BTN' for r in stp['ligands'])
    ca = parse_structure(find_file('1CA2.cif'), 'cif')
    assert any(r['comp_id'] == 'ZN' and any(a['element'].upper() == 'ZN' for a in r['atoms']) for r in ca['metals'])
    assert ca['summary']['water_count'] > 0
    ub = parse_structure(find_file('1D3Z.cif'), 'cif')
    assert ub['summary']['model_count'] == 10
    assert [m['index'] for m in ub['models']] == list(range(10))
    assert all(m['polymer_residue_count'] == 76 for m in ub['models'])
    assert ub['metadata']['resolution'] is None
    assert 'NMR' in ub['metadata']['experimental_method'].upper()
