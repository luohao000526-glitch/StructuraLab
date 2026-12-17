"""Real HTTP scientific/task/restart acceptance using separate, retained QA data."""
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
from manage import port_busy

ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / '.runtime' / ('science-qa-' + time.strftime('%Y%m%d-%H%M%S'))
ENV = {**os.environ, 'STRUCTURALAB_DATA_DIR': str(QA)}
FIXTURES = ROOT / 'tests/fixtures'
EXPECTED = {
    '1CRN.pdb': (1, 327, 46), '1CRN.cif': (1, 327, 46),
    '1STP.cif': (1, 1001, 121), '1CA2.cif': (1, 2207, 256),
    '1D3Z.cif': (10, 12310, 760), 'identity.cif': (2, 18, 4),
}


def command(action):
    subprocess.run([sys.executable, str(ROOT / 'scripts/manage.py'), action], cwd=ROOT, env=ENV, check=True)


def checked(response, status=200):
    assert response.status_code == status, (response.status_code, response.text[:2000])
    return response.json()


def wait_task(client, task_id):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        task = checked(client.get('/tasks/' + task_id))
        if task['status'] in {'completed', 'failed', 'cancelled', 'interrupted'}:
            assert task['status'] == 'completed', task
            return task
        time.sleep(.1)
    raise AssertionError('Task did not complete within 60 seconds')


def main():
    if port_busy(3000) or port_busy(8000):
        raise RuntimeError('Stop StructuraLab before isolated scientific acceptance.')
    QA.mkdir(parents=True, exist_ok=False)
    report = {'scope': 'real fixture parsing, task artifacts and actual service restart', 'qa_data_dir': str(QA), 'checks': [], 'structures': {}, 'result': 'failed'}
    originals, downloads, task_ids = {}, {}, []
    command('start')
    try:
        with httpx.Client(base_url='http://localhost:3000/api', timeout=60, trust_env=False) as client:
            health = checked(client.get('/health'))
            assert health['phase'] == '1-7', health
            project = checked(client.post('/projects', json={'name': 'Scientific acceptance QA', 'description': 'Isolated public PDB fixtures and synthetic identity tests'}), 201)
            parsed = {}
            for name, counts in EXPECTED.items():
                path = ROOT / 'tests/browser-fixtures/identity.cif' if name == 'identity.cif' else FIXTURES / name
                content = path.read_bytes()
                file = checked(client.post('/files', data={'project_id': project['id']}, files={'file': (name, content)}), 201)
                originals[file['id']] = content
                data = checked(client.get(f"/files/{file['id']}/structure"))
                assert data['input_sha256'] == hashlib.sha256(content).hexdigest()
                assert tuple(data['summary'][key] for key in ('model_count', 'atom_count', 'polymer_residue_count')) == counts, (name, data['summary'])
                assert client.get(f"/files/{file['id']}/raw").content == content
                parsed[name] = (file, data)
                report['structures'][name] = {'sha256': file['sha256'], 'summary': data['summary'], 'metadata': data['metadata']}
            assert parsed['1CRN.pdb'][1]['summary'] == parsed['1CRN.cif'][1]['summary']
            assert any(r['comp_id'] == 'BTN' for r in parsed['1STP.cif'][1]['ligands'])
            assert any(r['comp_id'] == 'ZN' for r in parsed['1CA2.cif'][1]['metals'])
            report['checks'].append('Five public structures and synthetic auth/label/insertion/model fixture parsed with expected counts and original hashes')
            fasta = b'>synthetic_A\nACDEFGHIKLMNPQRSTVWY\n>synthetic_B\nGAS\n'
            sequence = checked(client.post('/files', data={'project_id': project['id']}, files={'file': ('synthetic.fasta', fasta)}), 201)
            originals[sequence['id']] = fasta
            assert checked(client.get(f"/files/{sequence['id']}/sequence"))['summary'] == {'record_count': 2, 'residue_count': 23}
            definitions = checked(client.get('/tools'))
            assert {'structure_summary', 'residue_mapping', 'sequence_summary'} <= {d['tool_id'] for d in definitions}
            cases = [('structure_summary', parsed['1CA2.cif'][0]), ('residue_mapping', parsed['identity.cif'][0]), ('sequence_summary', sequence)]
            for tool, file in cases:
                task = checked(client.post('/tasks', json={'tool_id': tool, 'file_id': file['id'], 'parameters': {}}), 202)
                task = wait_task(client, task['id'])
                task_ids.append(task['id'])
                assert len(task['logs']) >= 3 and len(task['results']) == 2, task
                contents = {}
                for result in task['results']:
                    response = client.get(result['download_url'].removeprefix('/api'))
                    assert response.status_code == 200
                    assert hashlib.sha256(response.content).hexdigest() == result['sha256']
                    assert len(response.content) == result['size']
                    downloads[result['download_url']] = response.content
                    contents[result['name']] = response.content
                provenance = json.loads(contents['provenance.json'])
                assert provenance['input']['sha256'] == file['sha256']
                assert provenance['parameters'] == {} and provenance['parser_version'] != 'not-reported'
                assert all(provenance['runtime_versions'].values())
                artifact = contents[provenance['artifact']['name']]
                assert hashlib.sha256(artifact).hexdigest() == provenance['artifact']['sha256']
                if tool == 'residue_mapping':
                    rows = list(csv.DictReader(io.StringIO(artifact.decode('utf-8-sig'))))
                    assert len(rows) == 4
                    assert {(r['model_id'], r['auth_asym_id'], r['label_asym_id'], r['auth_seq_id'], r['label_seq_id'], r['insertion_code']) for r in rows} == {(str(m), 'A', 'X', '101', str(i), ins) for m in (1, 2) for i, ins in ((1, ''), (2, 'A'))}
                    assert [r['observed_sequence_index'] for r in rows] == ['1', '2', '1', '2']
                else:
                    result = json.loads(artifact)
                    assert result['input_sha256'] == file['sha256']
            report['checks'].append('All three registered tools completed with persistent logs, SHA-verified artifacts, runtime provenance and exact CSV identities')
        command('stop')
        command('start')
        with httpx.Client(base_url='http://localhost:3000/api', timeout=60, trust_env=False) as client:
            assert len(checked(client.get('/files', params={'project_id': project['id']}))) == 7
            for file_id, content in originals.items():
                assert client.get(f'/files/{file_id}/download').content == content
            for url, content in downloads.items():
                assert client.get(url.removeprefix('/api')).content == content
            for task_id in task_ids:
                task = checked(client.get('/tasks/' + task_id))
                assert task['status'] == 'completed' and len(task['results']) == 2 and len(task['logs']) >= 3
        report['checks'].append('Real web/API process restart preserved 7 originals, 3 completed tasks, 6 result/provenance files and logs byte-for-byte')
        report.update(result='passed', project_id=project['id'], task_ids=task_ids)
    finally:
        command('stop')
        (ROOT / '.runtime/scientific-smoke-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()
