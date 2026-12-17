"""Real RCSB import, independent coordinate distance, reuse and process-restart QA."""
from __future__ import annotations
import hashlib
import json
import math
import os
import subprocess
import sys
import time
from uuid import uuid4

import gemmi
import httpx
from manage import ROOT, port_busy


def checked(response, statuses=(200,)):
    assert response.status_code in statuses, f'{response.status_code}: {response.text[:1500]}'
    return response.json()


def completed(client, task):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        value = checked(client.get('/tasks/' + task['id']))
        if value['status'] in {'completed', 'failed', 'cancelled', 'interrupted'}:
            assert value['status'] == 'completed', value
            return value
        time.sleep(.2)
    raise AssertionError('Task did not reach a terminal status in 90 seconds')


def main():
    if port_busy(3000) or port_busy(8000):
        raise SystemExit('Stop the workbench before isolated acquisition QA.')
    qa = ROOT / '.runtime' / ('acquisition-qa-' + time.strftime('%Y%m%d-%H%M%S'))
    qa.mkdir(parents=True, exist_ok=False)
    env = {**os.environ, 'STRUCTURALAB_DATA_DIR': str(qa)}
    report = {'result': 'running', 'qa_data_dir': str(qa), 'checks': [], 'pdb_id': '1CRN'}
    def command(action):
        subprocess.run([sys.executable, 'scripts/manage.py', action], cwd=ROOT, env=env, check=True)
    command('start')
    try:
        with httpx.Client(base_url='http://localhost:3000/api', timeout=70, trust_env=False) as client:
            pid = checked(client.get('/projects'))[0]['id']
            payload = {'project_id': pid, 'pdb_id': '1crn', 'request_id': str(uuid4())}
            original = checked(client.post('/files/import-pdb', json=payload), (201,))
            replay = checked(client.post('/files/import-pdb', json=payload))
            assert original == replay
            raw = client.get(f"/files/{original['id']}/download")
            assert raw.status_code == 200
            digest = hashlib.sha256(raw.content).hexdigest()
            assert digest == original['sha256']
            assert original['import_source']
            block = gemmi.cif.read_string(raw.content.decode('utf8')).sole_block()
            assert block.find_value('_entry.id').upper() == '1CRN'
            table = block.find_mmcif_category('_atom_site.')
            coordinates = [tuple(float(row[name]) for name in ('Cartn_x','Cartn_y','Cartn_z')) for row in table]
            assert len(coordinates) == 327
            report['checks'].append('Live official RCSB 1CRN import; raw bytes, SHA, entry identity, 327 atom rows and idempotent replay verified')
            options = checked(client.get(f"/files/{original['id']}/atom-options"))
            assert options['input']['sha256'] == digest
            params = {'model_id': options['models'][0]['model_id'], 'atom_a_index': 1, 'atom_b_index': 2}
            source_task = completed(client, checked(client.post('/tasks', json={'tool_id':'atom_distance','file_id':original['id'],'parameters':params}), (202,)))
            blobs = {}
            for item in source_task['results']:
                response = client.get(item['download_url'].removeprefix('/api'))
                assert response.status_code == 200
                assert hashlib.sha256(response.content).hexdigest() == item['sha256']
                blobs[item['name']] = response.content
            measurement = json.loads(blobs['distance.json'])
            independent = math.sqrt(sum((b-a)**2 for a,b in zip(coordinates[0],coordinates[1])))
            assert math.isclose(measurement['distance_angstrom'], independent, rel_tol=0, abs_tol=1e-12)
            assert {'distance.json','selected_atoms.csv','provenance.json'} == set(blobs)
            report['checks'].append('Distance JSON/CSV/provenance persisted; distance independently calculated from raw mmCIF XYZ within 1e-12 angstrom')
            draft = checked(client.get(f"/tasks/{source_task['id']}/reuse-draft", params={'project_id':pid}))
            reuse_payload = {'project_id':pid, 'draft_fingerprint':draft['draft_fingerprint'], 'parameters':{**params, 'atom_b_index':3}, 'request_id':str(uuid4())}
            new_task = completed(client, checked(client.post(f"/tasks/{source_task['id']}/reuse",json=reuse_payload),(202,)))
            replay_task = checked(client.post(f"/tasks/{source_task['id']}/reuse",json=reuse_payload))
            assert replay_task['id'] == new_task['id'] != source_task['id']
            assert checked(client.get('/tasks/'+source_task['id'])) == source_task
            assert new_task['parameters']['atom_b_index'] == 3 and new_task['reuse']
            second_result = next(item for item in new_task['results'] if item['name']=='distance.json')
            second = checked(client.get(second_result['raw_url'].removeprefix('/api')))
            assert math.isclose(second['distance_angstrom'], math.dist(coordinates[0], coordinates[2]), rel_tol=0, abs_tol=1e-12)
            report['checks'].append('Reuse edited one atom, created distinct task and result; same request replays once and old task remains byte-for-byte JSON equal')
            summary = completed(client, checked(client.post('/tasks', json={'tool_id':'structure_summary','file_id':original['id'],'parameters':{}}),(202,)))
            assert summary['results']
            report['checks'].append('Imported structure also executes the existing structure-summary tool')
        command('stop'); command('start')
        with httpx.Client(base_url='http://localhost:3000/api', timeout=30, trust_env=False) as client:
            assert checked(client.get('/files/'+original['id'])) == original
            assert checked(client.get('/tasks/'+source_task['id'])) == source_task
            assert checked(client.get('/tasks/'+new_task['id'])) == new_task
            assert hashlib.sha256(client.get(f"/files/{original['id']}/download").content).hexdigest() == digest
            for item in source_task['results']:
                assert client.get(item['download_url'].removeprefix('/api')).content == blobs[item['name']]
        report['checks'].append('Real frontend/API restart preserved import provenance, source SHA, both task records and original result bytes')
        report.update(result='passed', original_file=original, task_ids=[source_task['id'],new_task['id'],summary['id']], independent_distance_angstrom=independent)
    except Exception as exc:
        report.update(result='failed',error=str(exc))
        raise
    finally:
        command('stop')
        report['finished_at'] = time.strftime('%Y-%m-%dT%H:%M:%S%z')
        text = json.dumps(report, ensure_ascii=False, indent=2)
        (qa/'report.json').write_text(text,encoding='utf8')
        (ROOT/'.runtime/acquisition-smoke-report.json').write_text(text,encoding='utf8')
    print(json.dumps(report,ensure_ascii=True,indent=2))


if __name__ == '__main__':
    main()
