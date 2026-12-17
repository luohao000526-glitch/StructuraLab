"""Structure preparation API, immutable originals and derived-result identity."""
import hashlib
import json
from pathlib import Path
import threading
import time

from fastapi.testclient import TestClient
import pytest

from apps.api.main import create_app
from apps.api.registry import APP_VERSION
from apps.api import registry
from apps.api import tasks as task_module
from engines.preparation import prepare
from engines.structure import parser

FIXTURES = Path(__file__).parent / 'fixtures'
DEFAULTS = {'model_ids': None, 'chain_keys': None, 'component_kinds': ['polymer', 'ligand', 'metal', 'water'],
            'comp_ids': None, 'altloc_policy': 'all', 'altloc_label': None}
MIMES = {'prepared.cif': 'chemical/x-mmcif', 'preparation.json': 'application/json', 'atom_changes.csv': 'text/csv', 'provenance.json': 'application/json'}


def atom(serial, name, comp='ALA', sequence=1, alt='', occupancy=1.0, record='ATOM', element='C'):
    return f'{record:<6}{serial:5d} {name:^4}{alt:1}{comp:>3} A{sequence:4d}    {serial:8.3f}{2.0:8.3f}{3.0:8.3f}{occupancy:6.2f}{10.0:6.2f}          {element:>2}  '


ALT_PDB = ('HEADER    SYNTHETIC API PREPARATION FIXTURE\n' + '\n'.join([
    atom(1, 'N', element='N'), atom(2, 'CA', alt='A', occupancy=.7), atom(3, 'CB', alt='A', occupancy=.7),
    atom(4, 'CA', alt='B', occupancy=.3), atom(5, 'CB', alt='B', occupancy=.3),
    atom(6, 'O', 'HOH', 2, record='HETATM', element='O'), atom(7, 'ZN', 'ZN', 3, record='HETATM', element='ZN'),
    atom(8, 'C1', 'LIG', 4, record='HETATM'), 'END']) + '\n').encode('ascii')


def upload(client, name='1CRN.pdb', content=None):
    response = client.post('/api/files', data={'project_id': client.get('/api/projects').json()[0]['id']},
                           files={'file': (name, (FIXTURES / name).read_bytes() if content is None else content)})
    assert response.status_code == 201, response.text
    return response.json()


def submit(client, file, parameters=None, **extra):
    return client.post('/api/tasks', json={'tool_id': 'structure_prepare', 'file_id': file['id'],
                                          'parameters': {} if parameters is None else parameters, **extra})


def wait(client, task_id):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        task = client.get(f'/api/tasks/{task_id}').json()
        if task['status'] in task_module.TERMINAL:
            return task
        time.sleep(.02)
    pytest.fail(f'Preparation did not finish: {task}')


@pytest.fixture
def available(monkeypatch):
    monkeypatch.setattr(registry, 'preparation_status', lambda: {'available': True, 'reason': None, 'version': '0.1.0'})


def test_inspection_defaults_versions_and_project_isolation(tmp_path, available):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        file = upload(client, 'synthetic.pdb', ALT_PDB)
        response = client.get(f"/api/files/{file['id']}/preparation-options")
        assert response.status_code == 200, response.text
        options = response.json()
        assert options['file_id'] == options['input']['file_id'] == file['id']
        assert options['input']['sha256'] == file['sha256'] and options['input']['atom_count'] == 8
        assert options['altloc_labels'] == ['A', 'B']
        assert {item['kind'] for item in options['components']} == {'polymer', 'ligand', 'metal', 'water'}
        assert all(len(json.loads(item['key'])) == 4 for item in options['chains'])
        response = submit(client, file)
        assert response.status_code == 202, response.text
        task = response.json()
        assert task['parameters'] == DEFAULTS and task['tool_version'] == '0.1.0'
        assert task['reference_file_id'] is None
        assert task['inputs'] == [{'role': 'primary', 'file_id': file['id'], **{key: file[key] for key in ('sha256', 'name', 'format', 'version')}}]
        tools = {tool['tool_id']: tool for tool in client.get('/api/tools').json()}
        assert {key: tool['version'] for key, tool in tools.items()} == {
            'structure_summary': '0.2.0', 'residue_mapping': '0.2.0', 'sequence_summary': '0.2.0',
            'usalign_pairwise': '0.1.0', 'mafft_msa': '0.1.0', 'structure_prepare': '0.1.0', 'atom_distance': '0.1.0'}
        assert tools['structure_prepare']['execution_backend'] == 'local-python-thread'
        assert tools['structure_prepare']['resource_requirements']['max_atom_rows'] == 100000
        assert client.get('/api/health').json()['version'] == APP_VERSION
        other = client.post('/api/projects', json={'name': 'Other project'}).json()['id']
        assert client.get('/api/tasks', params={'project_id': other}).json() == []
        assert client.get(f"/api/files/{file['id']}/download").content == ALT_PDB


@pytest.mark.parametrize('parameters', [
    {'model_ids': []}, {'model_ids': [1]}, {'model_ids': ['1', '1']}, {'model_ids': '1'},
    {'chain_keys': []}, {'chain_keys': [None]}, {'chain_keys': ['x', 'x']},
    {'comp_ids': []}, {'comp_ids': ['ALA', 'ALA']}, {'comp_ids': ['']},
    {'component_kinds': []}, {'component_kinds': None}, {'component_kinds': ['polymer', 'polymer']},
    {'component_kinds': ['protein']}, {'altloc_policy': 'random'}, {'altloc_policy': True},
    {'altloc_policy': 'label'}, {'altloc_policy': 'label', 'altloc_label': ''},
    {'altloc_policy': 'label', 'altloc_label': '?'}, {'altloc_policy': 'label', 'altloc_label': '.'},
    {'altloc_policy': 'label', 'altloc_label': 1}, {'altloc_policy': 'all', 'altloc_label': 'A'},
    {'altloc_policy': 'highest_occupancy', 'altloc_label': 'A'}, {'delete_water': True},
])
def test_strict_parameters_rejected_before_queuing(tmp_path, available, parameters):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        assert submit(client, upload(client), parameters).status_code == 422
        assert client.get('/api/tasks').json() == []


@pytest.mark.parametrize('parameters', [
    {'model_ids': ['unknown']}, {'chain_keys': ['["1","A"]']}, {'comp_ids': ['ala']},
    {'component_kinds': ['water'], 'comp_ids': ['ALA']}, {'altloc_policy': 'label', 'altloc_label': 'C'},
])
def test_actual_input_and_empty_selection_validated_before_queue(tmp_path, available, parameters):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        file = upload(client, 'synthetic.pdb', ALT_PDB)
        assert submit(client, file, parameters).status_code == 422
        assert client.get('/api/tasks').json() == []


def test_chain_model_conflicts_are_rejected(tmp_path, available):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        file = upload(client, '1D3Z.cif')
        options = client.get(f"/api/files/{file['id']}/preparation-options").json()
        chain = next(chain for chain in options['chains'] if chain['model_id'] == '2')
        assert submit(client, file, {'model_ids': ['1'], 'chain_keys': [chain['key']]}).status_code == 422
        assert client.get('/api/tasks').json() == []


def test_wrong_format_second_input_missing_and_unavailable_engine(tmp_path, available, monkeypatch):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        file = upload(client)
        sequence = upload(client, 'synthetic.fa', b'>a\nACGT\n')
        assert client.get(f"/api/files/{sequence['id']}/preparation-options").status_code == 422
        assert submit(client, sequence).status_code == 422
        assert submit(client, file, reference_file_id=file['id']).status_code == 422
        assert client.get('/api/files/missing/preparation-options').status_code == 404
        assert client.get('/api/results/missing/structure').status_code == 404
        monkeypatch.setattr(registry, 'preparation_status', lambda: {'available': False, 'reason': 'Synthetic engine unavailable'})
        assert submit(client, file).status_code == 503
        assert client.get(f"/api/files/{file['id']}/preparation-options").status_code == 503
        capability = next(item for item in client.get('/api/capabilities').json() if item['id'] == 'preparation')
        assert capability['available'] is False and capability['status'] == 'planned'


@pytest.mark.parametrize('change', ['corrupt', 'missing'])
def test_inspection_and_submit_share_original_integrity_boundary(tmp_path, available, change):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        file = upload(client)
        path = client.app.state.store.path(file['id'])
        if change == 'corrupt':
            path.write_bytes(b'synthetic external corruption')
        else:
            path.unlink()
        assert submit(client, file).status_code == 409
        assert client.get(f"/api/files/{file['id']}/preparation-options").status_code == 409
        assert client.get('/api/tasks').json() == []


def test_queued_input_reverified_and_version_recovery(tmp_path, available):
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        file = upload(client)
        task = submit(client, file).json()
        obsolete = submit(client, file).json()
        with client.app.state.store.connect() as connection:
            connection.execute("UPDATE tasks SET tool_version='obsolete' WHERE id=?", (obsolete['id'],))
        client.app.state.store.path(file['id']).write_bytes(b'changed after queuing')
    with TestClient(create_app(tmp_path)) as client:
        failed = wait(client, task['id'])
        assert failed['status'] == 'failed' and 'SHA-256' in failed['error'] and failed['results'] == []
        interrupted = client.get(f"/api/tasks/{obsolete['id']}").json()
        assert interrupted['status'] == 'interrupted' and interrupted['started_at'] is None and interrupted['results'] == []


def test_raw_original_bytes_revalidated_and_cancellation_drops_outputs(tmp_path, available, monkeypatch):
    entered = threading.Event()
    validations = []
    original_validate = prepare.validate_input

    def validate(content, format, parameters):
        validations.append(content)
        return original_validate(content, format, parameters)

    def forbidden_parser(*args):
        raise AssertionError('Preparation must use verified source bytes, not a structure report roundtrip')

    def execute(content, format, parameters, work_dir, cancelled=None):
        assert content == ALT_PDB and format == 'pdb' and parameters == DEFAULTS
        assert Path(work_dir).is_dir()
        entered.set()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if cancelled():
                raise prepare.PreparationCancelled('Synthetic cancellation acknowledged')
            time.sleep(.01)
        raise AssertionError('Cancellation did not reach preparation')

    monkeypatch.setattr(prepare, 'validate_input', validate)
    monkeypatch.setattr(prepare, 'prepare_structure', execute)
    monkeypatch.setattr(task_module, 'parse_file', forbidden_parser)
    with TestClient(create_app(tmp_path)) as client:
        file = upload(client, 'synthetic.pdb', ALT_PDB)
        response = submit(client, file)
        assert response.status_code == 202, response.text
        assert entered.wait(4)
        task_id = response.json()['id']
        assert client.post(f'/api/tasks/{task_id}/cancel').json()['status'] in {'cancelling', 'cancelled'}
        task = wait(client, task_id)
        assert task['status'] == 'cancelled' and task['results'] == []
        assert validations == [ALT_PDB, ALT_PDB]
        assert list(client.app.state.store.scratch.iterdir()) == []
        assert client.get(f"/api/files/{file['id']}/download").content == ALT_PDB


@pytest.mark.parametrize('name,parameters', [('1CRN.pdb', {}), ('1CA2.cif', {'component_kinds': ['polymer', 'metal']}),
                                          ('1D3Z.cif', {'model_ids': ['2']}),
                                          ('synthetic.pdb', {'component_kinds': ['polymer'], 'altloc_policy': 'highest_occupancy'})])
def test_real_preparation_derived_parse_four_artifacts_and_restart(tmp_path, name, parameters):
    original = ALT_PDB if name == 'synthetic.pdb' else (FIXTURES / name).read_bytes()
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        file = upload(client, name, original)
        before_files = client.get('/api/files').json()
        response = submit(client, file, parameters)
        assert response.status_code == 202, response.text
    with TestClient(create_app(tmp_path)) as client:
        task = wait(client, response.json()['id'])
        assert task['status'] == 'completed', task
        assert task['parameters'] == {**DEFAULTS, **parameters} and task['tool_version'] == '0.1.0'
        artifacts = {item['name']: item for item in task['results']}
        assert set(artifacts) == set(MIMES)
        contents = {}
        for artifact_name, artifact in artifacts.items():
            download = client.get(artifact['download_url']); raw = client.get(artifact['raw_url'])
            assert download.status_code == raw.status_code == 200
            assert download.content == raw.content
            assert download.headers['content-type'].split(';')[0] == raw.headers['content-type'].split(';')[0] == MIMES[artifact_name]
            assert hashlib.sha256(download.content).hexdigest() == artifact['sha256'] == raw.headers['x-content-sha256']
            contents[artifact_name] = download.content
        report = json.loads(contents['preparation.json']); provenance = json.loads(contents['provenance.json'])
        assert report['input']['file_id'] == file['id'] and report['input']['sha256'] == file['sha256']
        assert report['parameters'] == provenance['parameters'] == task['parameters']
        assert provenance['input']['file_id'] == file['id'] and provenance['input']['sha256'] == file['sha256']
        for key in ('tool', 'conformer_decisions', 'annotations', 'warnings', 'limitations'):
            assert provenance[key] == report[key]
        assert provenance['runtime_versions']['structuralab'] == APP_VERSION
        assert len(provenance['artifacts']) == 3
        for item in provenance['artifacts']:
            assert hashlib.sha256(contents[item['name']]).hexdigest() == item['sha256']
        prepared = artifacts['prepared.cif']
        response = client.get(f"/api/results/{prepared['id']}/structure")
        assert response.status_code == 200, response.text
        derived = response.json()
        assert derived['summary']['atom_count'] == report['metrics']['output_atoms']
        assert derived['result_id'] == prepared['id'] and derived['task_id'] == task['id'] and derived['project_id'] == file['project_id']
        assert derived['input_sha256'] == prepared['sha256'] and derived['original_input_sha256'] == file['sha256']
        assert derived['original_file_id'] == file['id'] and derived['source_type'] == 'derived' and 'file_id' not in derived
        if parameters.get('model_ids'):
            assert [model['model_id'] for model in derived['models']] == ['2']
        if parameters.get('component_kinds'):
            assert derived['summary']['water_count'] == 0
        if parameters.get('altloc_policy'):
            assert derived['summary']['atom_count'] == 3
        assert client.get('/api/files').json() == before_files
        assert client.get(f"/api/files/{file['id']}/download").content == original
        assert list(client.app.state.store.scratch.iterdir()) == []
        assert client.get(f"/api/results/{artifacts['preparation.json']['id']}/structure").status_code == 422
    with TestClient(create_app(tmp_path, start_worker=False)) as client:
        assert client.get(f"/api/tasks/{task['id']}").json() == task
        assert client.get(f"/api/results/{prepared['id']}/structure").json() == derived
        for artifact_name, artifact in artifacts.items():
            assert client.get(artifact['download_url']).content == contents[artifact_name]
        assert client.get('/api/files').json() == before_files


@pytest.fixture
def prepared_client(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        file = upload(client)
        response = submit(client, file)
        assert response.status_code == 202, response.text
        task = wait(client, response.json()['id'])
        assert task['status'] == 'completed', task
        artifact = next(item for item in task['results'] if item['name'] == 'prepared.cif')
        yield client, task, artifact


@pytest.mark.parametrize('change', ['corrupt', 'missing'])
def test_result_integrity_is_shared_by_raw_download_and_structure(prepared_client, change):
    client, task, artifact = prepared_client
    path = client.app.state.store.result_path(artifact['id'])
    if change == 'corrupt':
        path.write_bytes(b'external result corruption')
    else:
        path.unlink()
    for suffix in ('raw', 'download', 'structure'):
        assert client.get(f"/api/results/{artifact['id']}/{suffix}").status_code == 409
    assert list(client.app.state.store.scratch.iterdir()) == []


def test_derived_parser_uses_the_same_verified_bytes_during_external_change(prepared_client, monkeypatch):
    client, task, artifact = prepared_client
    source_path = client.app.state.store.result_path(artifact['id'])
    original = source_path.read_bytes()
    parse = parser.parse_structure

    def changed_after_verification(path, format):
        assert Path(path) != source_path and Path(path).read_bytes() == original
        source_path.write_bytes(b'changed only after verified bytes captured')
        return parse(path, format)

    monkeypatch.setattr(parser, 'parse_structure', changed_after_verification)
    response = client.get(f"/api/results/{artifact['id']}/structure")
    assert response.status_code == 200 and response.json()['input_sha256'] == hashlib.sha256(original).hexdigest()
    assert response.json()['summary']['atom_count'] == 327
    assert client.get(artifact['raw_url']).status_code == 409
    assert list(client.app.state.store.scratch.iterdir()) == []


def test_derived_parser_failure_and_noncompleted_or_other_tool_guards(prepared_client):
    client, task, artifact = prepared_client
    content = b'data_invalid\n_unfinished.value\n'
    client.app.state.store.result_path(artifact['id']).write_bytes(content)
    with client.app.state.store.connect() as connection:
        connection.execute('UPDATE results SET size=?,sha256=? WHERE id=?', (len(content), hashlib.sha256(content).hexdigest(), artifact['id']))
    assert client.get(f"/api/results/{artifact['id']}/structure").status_code == 422
    assert list(client.app.state.store.scratch.iterdir()) == []
    with client.app.state.store.connect() as connection:
        connection.execute("UPDATE tasks SET tool_id='structure_summary' WHERE id=?", (task['id'],))
    assert client.get(f"/api/results/{artifact['id']}/structure").status_code == 422
    with client.app.state.store.connect() as connection:
        connection.execute("UPDATE tasks SET status='failed' WHERE id=?", (task['id'],))
    for suffix in ('structure', 'raw', 'download'):
        assert client.get(f"/api/results/{artifact['id']}/{suffix}").status_code == 404


@pytest.mark.parametrize('corruption', ['incomplete', 'wrong-sha', 'wrong-parameters', 'wrong-version', 'wrong-mime'])
def test_invalid_engine_results_fail_without_publication(tmp_path, available, monkeypatch, corruption):
    def execute(content, format, parameters, work_dir, cancelled=None):
        report = {'input': {'sha256': hashlib.sha256(content).hexdigest(), 'format': format}, 'parameters': parameters,
                  'tool': {'name': 'Synthetic test stub', 'version': '0.1.0'}, 'conformer_decisions': [], 'annotations': [], 'warnings': [], 'limitations': []}
        artifacts = [{'name': name, 'content': b'synthetic', 'media_type': mime} for name, mime in MIMES.items() if name != 'provenance.json']
        if corruption == 'incomplete': artifacts.pop()
        elif corruption == 'wrong-sha': report['input']['sha256'] = 'wrong'
        elif corruption == 'wrong-parameters': report['parameters'] = {'altloc_policy': 'random'}
        elif corruption == 'wrong-version': report['tool']['version'] = 'old'
        else: artifacts[0]['media_type'] = 'text/html'
        return {'report': report, 'artifacts': artifacts}

    monkeypatch.setattr(prepare, 'prepare_structure', execute)
    with TestClient(create_app(tmp_path)) as client:
        response = submit(client, upload(client))
        assert response.status_code == 202, response.text
        task = wait(client, response.json()['id'])
        assert task['status'] == 'failed' and '结构准备' in task['error'] and task['results'] == []
        assert list(client.app.state.store.results.iterdir()) == []


@pytest.mark.parametrize('change', ['declared-sha', 'artifact-bytes', 'missing-output', 'missing-atom-count', 'wrong-atom-count'])
def test_report_output_digest_must_match_prepared_bytes(tmp_path, monkeypatch, change):
    original = prepare.prepare_structure

    def inconsistent(*args, **kwargs):
        output = original(*args, **kwargs)
        if change == 'declared-sha':
            output['report']['output']['sha256'] = '0' * 64
        elif change == 'artifact-bytes':
            next(item for item in output['artifacts'] if item['name'] == 'prepared.cif')['content'] = b'changed after preparation'
        elif change == 'missing-output':
            output['report'].pop('output')
        elif change == 'missing-atom-count':
            output['report']['output'].pop('atom_count')
        else:
            output['report']['output']['atom_count'] += 1
            output['report']['metrics']['output_atoms'] += 1
        return output

    monkeypatch.setattr(prepare, 'prepare_structure', inconsistent)
    with TestClient(create_app(tmp_path)) as client:
        response = submit(client, upload(client))
        assert response.status_code == 202, response.text
        task = wait(client, response.json()['id'])
        assert task['status'] == 'failed' and '结构准备报告的输出' in task['error'] and task['results'] == []
        assert list(client.app.state.store.results.iterdir()) == []
