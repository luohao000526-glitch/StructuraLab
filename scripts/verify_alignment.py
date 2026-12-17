"""Actual US-align HTTP/geometry/restart acceptance in an isolated data store."""
from __future__ import annotations
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import httpx
import numpy as np
import gemmi
from manage import ROOT, port_busy

QA = ROOT / '.runtime' / ('alignment-qa-' + time.strftime('%Y%m%d-%H%M%S'))
ENV = {**os.environ, 'STRUCTURALAB_DATA_DIR': str(QA)}
SOURCE_FIELDS = ['key', 'model_id', 'auth_asym_id', 'label_asym_id', 'auth_seq_id', 'label_seq_id',
                 'insertion_code', 'comp_id', 'segment_index', 'selected_altloc', 'selected_atom_serial',
                 'x', 'y', 'z', 'index']


def run(action):
    subprocess.run([sys.executable, str(ROOT / 'scripts/manage.py'), action], env=ENV, cwd=ROOT, check=True)


def checked(response, status=200):
    assert response.status_code == status, (response.status_code, response.text[:2000])
    return response.json()


def wait(client, task_id):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        task = checked(client.get('/tasks/' + task_id))
        if task['status'] in {'completed', 'failed', 'interrupted', 'cancelled'}:
            assert task['status'] == 'completed', task
            return task
        time.sleep(.1)
    raise AssertionError('Alignment exceeded timeout')


def transformed_pdb(content):
    # Software fixture: exact 180deg rotation around Z, followed by translation.
    rotation = np.diag([-1., -1., 1.])
    translation = np.array([20., -8., 3.])
    lines = ['REMARK 999 DERIVED RIGID TRANSFORM SOFTWARE TEST; NOT A NEW EXPERIMENT']
    for line in content.decode().splitlines():
        if line.startswith(('ATOM  ', 'HETATM')):
            xyz = np.array([float(line[i:i+8]) for i in (30, 38, 46)]) @ rotation.T + translation
            line = line[:30] + ''.join(f'{v:8.3f}' for v in xyz) + line[54:]
        lines.append(line)
    return ('\n'.join(lines) + '\n').encode(), rotation, translation


def fixture_ca_sources(content, name, model_id, author_chain):
    """Independent oracle for these standard-residue PDB/mmCIF test fixtures.

    Read original fixed-width PDB records or Gemmi's raw CIF table directly;
    never consume the application parser, alignment selection, or its report.
    Fail on fixture extensions outside this oracle's explicit scope.
    """
    rows = []
    if name.lower().endswith('.pdb'):
        current_model, segment = '1', 0
        for line in content.decode('utf-8').splitlines():
            record = line[:6].strip()
            if record == 'MODEL':
                current_model, segment = line[10:14].strip(), 0
            elif record == 'TER':
                segment += 1
            elif record in {'ATOM', 'HETATM'} and line[12:16].strip() == 'CA':
                rows.append({'group_pdb': record, 'model_id': current_model, 'auth_asym_id': line[21:22].strip(),
                             'label_asym_id': None, 'auth_seq_id': line[22:26].strip(), 'label_seq_id': None,
                             'insertion_code': line[26:27].strip(), 'comp_id': line[17:20].strip(), 'segment_index': segment,
                             'selected_altloc': line[16:17].strip(), 'selected_atom_serial': line[6:11].strip(),
                             **dict(zip(('x', 'y', 'z'), (float(line[i:i+8]) for i in (30, 38, 46)))),
                             'occupancy': float(line[54:60]) if line[54:60].strip() else None,
                             'element': line[76:78].strip()})
    else:
        assert name.lower().endswith(('.cif', '.mmcif')), name
        table = gemmi.cif.read_string(content.decode('utf-8')).sole_block().find_mmcif_category('_atom_site.')
        columns = [str(tag).split('.', 1)[1].lower() for tag in table.tags]
        for row in table:
            raw = {key: None if token in {'.', '?'} else gemmi.cif.as_string(token) for key, token in zip(columns, row)}
            if raw['label_atom_id'] != 'CA':
                continue
            rows.append({'group_pdb': raw['group_pdb'], 'model_id': raw['pdbx_pdb_model_num'],
                         'auth_asym_id': raw['auth_asym_id'], 'label_asym_id': raw['label_asym_id'],
                         'auth_seq_id': raw['auth_seq_id'], 'label_seq_id': raw['label_seq_id'],
                         'insertion_code': raw['pdbx_pdb_ins_code'] or '', 'comp_id': raw['auth_comp_id'] or raw['label_comp_id'],
                         'segment_index': 0, 'selected_altloc': raw['label_alt_id'] or '', 'selected_atom_serial': raw['id'],
                         **{axis: float(raw['cartn_' + axis]) for axis in ('x', 'y', 'z')},
                         'occupancy': float(raw['occupancy']) if raw['occupancy'] is not None else None,
                         'element': raw['type_symbol']})
    candidates = {}
    for row in rows:
        if row['model_id'] != model_id or row['auth_asym_id'] != author_chain:
            continue
        assert row['group_pdb'] == 'ATOM' and row['element'] == 'C', (name, row)
        assert row['comp_id'] in {'ALA', 'ARG', 'ASN', 'ASP', 'CYS', 'GLN', 'GLU', 'GLY', 'HIS', 'ILE',
                                  'LEU', 'LYS', 'MET', 'PHE', 'PRO', 'SER', 'THR', 'TRP', 'TYR', 'VAL'}, (name, row)
        identity = [row[key] for key in ('model_id', 'auth_asym_id', 'label_asym_id', 'auth_seq_id', 'label_seq_id',
                                        'insertion_code', 'comp_id', 'group_pdb', 'segment_index')]
        key = json.dumps(identity, ensure_ascii=False, separators=(',', ':'))
        candidates.setdefault(key, []).append(row)
    selected = []
    for key, atoms in candidates.items():
        assert len({atom['selected_altloc'] for atom in atoms}) == len(atoms), (name, key)
        eligible = [atom for atom in atoms if atom['occupancy'] is None or atom['occupancy'] > 0]
        if not eligible:
            continue
        # The published policy: known positive occupancy, then blank/A/lexical altloc.
        def rank(atom):
            altloc = atom['selected_altloc']
            return (atom['occupancy'] is None, -(atom['occupancy'] or 0),
                    0 if altloc == '' else 1 if altloc == 'A' else 2, altloc)
        chosen = min(eligible, key=rank)
        selected.append({'key': key, **{field: chosen[field] for field in SOURCE_FIELDS[1:-1]}, 'index': len(selected) + 1})
    assert selected, (name, model_id, author_chain)
    return selected


def verify_sources(report, expected_sources):
    for role in ('mobile', 'reference'):
        expected = expected_sources[role]
        actual = report['selected_atoms'][role]
        assert len(actual) == len(expected) == report[role]['length'], role
        assert report[role]['model_id'] == expected[0]['model_id'], role
        assert report[role]['auth_asym_id'] == expected[0]['auth_asym_id'], role
        for source, original in zip(actual, expected):
            assert set(source) == set(SOURCE_FIELDS), (role, source)
            for field in SOURCE_FIELDS:
                if field in ('x', 'y', 'z'):
                    assert abs(source[field] - original[field]) < 1e-9, (role, field, source, original)
                else:
                    assert source[field] == original[field], (role, field, source, original)
    previous = {'mobile': 0, 'reference': 0}
    for pair in report['pairs']:
        for role in ('mobile', 'reference'):
            source = pair[role]
            index = source['index']
            assert type(index) is int and previous[role] < index <= len(expected_sources[role]), (role, index)
            assert source == report['selected_atoms'][role][index - 1], (role, source)
            previous[role] = index


def verify_csv(report, artifact):
    reader = csv.DictReader(io.StringIO(artifact.decode('utf-8-sig')))
    assert reader.fieldnames == [f'{role}_{field}' for role in ('mobile', 'reference') for field in SOURCE_FIELDS] + ['distance_angstrom']
    rows = list(reader)
    assert len(rows) == len(report['pairs']) == report['metrics']['aligned_length']
    for row, pair in zip(rows, report['pairs']):
        for role in ('mobile', 'reference'):
            for field in SOURCE_FIELDS:
                original = pair[role][field]
                actual = row[f'{role}_{field}']
                if field in ('x', 'y', 'z'):
                    assert abs(float(actual) - original) < 1e-9, (role, field, row)
                else:
                    assert actual == ('' if original is None else str(original)), (role, field, row)
        assert abs(float(row['distance_angstrom']) - pair['distance_angstrom']) < 1e-9


def verify_geometry(report, artifact, expected_sources):
    verify_sources(report, expected_sources)
    rotation = np.array(report['transform']['rotation'], dtype=float)
    translation = np.array(report['transform']['translation'], dtype=float)
    assert rotation.shape == (3, 3) and translation.shape == (3,)
    assert np.isfinite(rotation).all() and np.isfinite(translation).all()
    assert np.allclose(rotation @ rotation.T, np.eye(3), atol=1e-6, rtol=0)
    assert abs(np.linalg.det(rotation) - 1) < 1e-6
    distances = []
    for pair in report['pairs']:
        mobile = np.array([pair['mobile'][c] for c in ('x', 'y', 'z')])
        reference = np.array([pair['reference'][c] for c in ('x', 'y', 'z')])
        distance = float(np.linalg.norm(rotation @ mobile + translation - reference))
        assert abs(distance - pair['distance_angstrom']) < 2e-5
        distances.append(distance)
    assert len(distances) == report['metrics']['aligned_length']
    rmsd = float(np.sqrt(np.mean(np.square(distances))))
    assert abs(rmsd - report['metrics']['recomputed_rmsd_angstrom']) < 2e-5
    # Check every derived atom, including residues omitted from the alignment.
    structure = gemmi.make_structure_from_block(gemmi.cif.read_string(artifact.decode()).sole_block())
    assert len(structure) == 1
    atoms = {}
    for chain in structure[0]:
        assert chain.name in {'M', 'R'}
        for residue in chain:
            assert len(residue) == 1 and residue.seqid.icode.strip() == ''
            atom = residue[0]
            assert atom.name == 'CA' and atom.element.name == 'C' and atom.altloc == '\x00'
            identity = (chain.name, residue.seqid.num)
            assert identity not in atoms, identity
            atoms[identity] = (atom, residue.name)
    assert len(atoms) == sum(len(rows) for rows in expected_sources.values())
    for role, chain in [('mobile', 'M'), ('reference', 'R')]:
        for source in expected_sources[role]:
            xyz = np.array([source[c] for c in ('x', 'y', 'z')])
            expected = rotation @ xyz + translation if role == 'mobile' else xyz
            atom, residue_name = atoms[chain, source['index']]
            assert residue_name == source['comp_id']
            assert np.allclose([atom.pos.x, atom.pos.y, atom.pos.z], expected, atol=2e-5, rtol=0)
    return rmsd


def main():
    if port_busy(3000) or port_busy(8000):
        raise SystemExit('Stop StructuraLab before isolated alignment acceptance.')
    QA.mkdir(parents=True, exist_ok=False)
    original = (ROOT / 'tests/fixtures/1CRN.pdb').read_bytes()
    transformed, known_r, known_t = transformed_pdb(original)
    truncated = ('REMARK 999 TRUNCATED COORDINATES SOFTWARE TEST\n' + '\n'.join(line for line in original.decode().splitlines() if line.startswith('ATOM  ') and int(line[22:26]) <= 30) + '\nEND\n').encode()
    data = {'1CRN.pdb': original, '1CRN.cif': (ROOT/'tests/fixtures/1CRN.cif').read_bytes(), '1D3Z.cif': (ROOT/'tests/fixtures/1D3Z.cif').read_bytes(), 'rigid-test.pdb': transformed, 'truncated-test.pdb': truncated}
    report = {'scope': 'actual native US-align, independent geometry, exported overlay and real process restart', 'qa_data_dir': str(QA), 'cases': [], 'result': 'failed'}
    results, tasks = {}, []
    run('start')
    try:
        with httpx.Client(base_url='http://localhost:3000/api', timeout=60, trust_env=False) as client:
            definitions = checked(client.get('/tools'))
            aligner = next(t for t in definitions if t['tool_id'] == 'usalign_pairwise')
            assert aligner['available'], aligner
            project = checked(client.post('/projects', json={'name': 'Alignment acceptance QA'}), 201)
            files = {name: checked(client.post('/files', data={'project_id': project['id']}, files={'file': (name, content)}), 201) for name, content in data.items()}
            cases = [('cross-format', '1CRN.pdb', '1CRN.cif', '1', '1'), ('known-rigid-transform', 'rigid-test.pdb', '1CRN.pdb', '1', '1'), ('unequal-length', 'truncated-test.pdb', '1CRN.pdb', '1', '1'), ('NMR-models', '1D3Z.cif', '1D3Z.cif', '2', '1')]
            for label, mobile_name, ref_name, mobile_model, ref_model in cases:
                mobile, reference = files[mobile_name], files[ref_name]
                params = {'mobile_model_id': mobile_model, 'mobile_auth_asym_id': 'A', 'reference_model_id': ref_model, 'reference_auth_asym_id': 'A', 'atom_selection': 'CA', 'alignment_mode': 'rigid', 'altloc_policy': 'highest_occupancy'}
                task = checked(client.post('/tasks', json={'tool_id': 'usalign_pairwise', 'file_id': mobile['id'], 'reference_file_id': reference['id'], 'parameters': params}), 202)
                task = wait(client, task['id']); tasks.append(task)
                assert {i['role']: i['sha256'] for i in task['inputs']} == {'mobile': mobile['sha256'], 'reference': reference['sha256']}
                assert task['parameters'] == params
                artifacts = {}
                for result in task['results']:
                    response = client.get(result['download_url'].removeprefix('/api'))
                    assert response.status_code == 200
                    assert hashlib.sha256(response.content).hexdigest() == result['sha256']
                    results[result['id']] = response.content
                    artifacts[result['name']] = response.content
                    raw = client.get(f"/results/{result['id']}/raw")
                    assert raw.status_code == 200 and raw.content == response.content
                assert set(artifacts) == {'alignment.json', 'residue_pairs.csv', 'transform.json', 'usalign_stdout.txt', 'overlay.cif', 'provenance.json'}
                parsed = json.loads(artifacts['alignment.json'])
                provenance = json.loads(artifacts['provenance.json'])
                assert {i['role']: i['sha256'] for i in provenance['inputs']} == {'mobile': mobile['sha256'], 'reference': reference['sha256']}
                expected_sources = {
                    'mobile': fixture_ca_sources(data[mobile_name], mobile_name, mobile_model, 'A'),
                    'reference': fixture_ca_sources(data[ref_name], ref_name, ref_model, 'A'),
                }
                for role, file in [('mobile', mobile), ('reference', reference)]:
                    assert parsed[role]['file_id'] == file['id'] and parsed[role]['input_sha256'] == file['sha256']
                rmsd = verify_geometry(parsed, artifacts['overlay.cif'], expected_sources)
                verify_csv(parsed, artifacts['residue_pairs.csv'])
                exported_transform = json.loads(artifacts['transform.json'])
                assert all(exported_transform[key] == value for key, value in parsed['transform'].items())
                assert exported_transform['raw_usalign_matrix'].strip()
                metrics = parsed['metrics']
                if label in {'cross-format', 'known-rigid-transform'}:
                    assert metrics['aligned_length'] == 46 and rmsd < .002
                    assert metrics['tm_score_mobile'] > .999 and metrics['tm_score_reference'] > .999
                if label == 'known-rigid-transform':
                    assert np.allclose(parsed['transform']['rotation'], known_r.T, atol=1e-4)
                    assert np.allclose(parsed['transform']['translation'], -known_r.T @ known_t, atol=.002)
                if label == 'unequal-length':
                    assert parsed['mobile']['length'] == 30 and parsed['reference']['length'] == 46
                    assert metrics['aligned_length'] == 30 and rmsd < .002
                    assert metrics['tm_score_mobile'] > .999
                    assert abs(metrics['tm_score_reference'] - 30/46) < .0001
                if label == 'NMR-models':
                    assert parsed['mobile']['model_id'] == '2' and parsed['reference']['model_id'] == '1'
                    assert parsed['mobile']['length'] == parsed['reference']['length'] == 76
                report['cases'].append({'case': label, 'task_id': task['id'], 'metrics': metrics, 'independent_rmsd': rmsd,
                                        'source_atoms_verified': {role: len(rows) for role, rows in expected_sources.items()},
                                        'csv_pairs_verified': len(parsed['pairs']), 'tool': parsed['tool']})
        run('stop'); run('start')
        with httpx.Client(base_url='http://localhost:3000/api', timeout=60, trust_env=False) as client:
            for name, file in files.items():
                assert client.get(f"/files/{file['id']}/download").content == data[name]
            for result_id, content in results.items():
                assert client.get(f'/results/{result_id}/download').content == content
            for original_task in tasks:
                task = checked(client.get('/tasks/' + original_task['id']))
                assert task['status'] == 'completed' and task['inputs'] == original_task['inputs'] and task['parameters'] == original_task['parameters']
                assert original_task['logs'] and task['logs'] == original_task['logs']
        report.update(result='passed', restart='all originals, two-input tasks, logs and result bytes persisted', original_count=len(files), task_count=len(tasks), artifact_count=len(results))
    finally:
        run('stop')
        (ROOT/'.runtime/alignment-smoke-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()
