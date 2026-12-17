"""Actual MAFFT HTTP/restart acceptance with independent Biopython/CSV mapping checks."""
from __future__ import annotations
from collections import Counter
import csv
from datetime import datetime
import hashlib
import importlib.metadata
import io
import json
import math
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time

from Bio import AlignIO, SeqIO
import httpx
from manage import ROOT, port_busy

QA = ROOT / '.runtime' / ('msa-qa-' + time.strftime('%Y%m%d-%H%M%S'))
ENV = {**os.environ, 'STRUCTURALAB_DATA_DIR': str(QA)}
FIXTURES = ROOT / 'tests/msa-fixtures'
ARTIFACTS = {'msa.json', 'alignment.fasta', 'position_mapping.csv', 'sequence_metadata.csv', 'mafft_stderr.txt', 'provenance.json'}
MIMES = {'msa.json': 'application/json', 'alignment.fasta': 'text/plain', 'position_mapping.csv': 'text/csv',
         'sequence_metadata.csv': 'text/csv', 'mafft_stderr.txt': 'text/plain', 'provenance.json': 'application/json'}


def command(action):
    subprocess.run([sys.executable, str(ROOT / 'scripts/manage.py'), action], cwd=ROOT, env=ENV, check=True)


def checked(response, status=200):
    assert response.status_code == status, (response.status_code, response.text[:2500])
    return response.json()


def wait_task(client, task_id):
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        task = checked(client.get('/tasks/' + task_id))
        if task['status'] in {'completed', 'failed', 'cancelled', 'interrupted'}:
            assert task['status'] == 'completed', task
            return task
        time.sleep(.15)
    raise AssertionError('MAFFT task exceeded acceptance deadline')


def verify_provenance(source, artifacts, file, task, tool, parameters, app_version, report):
    """Cross-check persisted metadata against bytes and independently known context."""
    digest = hashlib.sha256(source).hexdigest()
    assert file['format'] == 'fasta' and file['sha256'] == digest and file['size'] == len(source)
    assert task['tool_id'] == tool['tool_id'] == 'mafft_msa'
    assert task['tool_version'] == tool['version'] == '0.1.0'
    assert task['status'] == 'completed' and task['error'] is None and task['logs']
    assert task['file_id'] == file['id'] and task['project_id'] == file['project_id']
    assert task['reference_file_id'] is None and task['input_sha256'] == digest
    expected_input = {'role': 'primary', 'file_id': file['id'], **{key: file[key] for key in ('sha256', 'name', 'format', 'version')}}
    assert task['inputs'] == [expected_input]
    assert parameters['sequence_type'] in {'protein', 'dna', 'rna'}
    assert set(parameters) == {'sequence_type', 'strategy', 'threads', 'preserve_case'}
    assert parameters['strategy'] == 'fft-ns-2' and type(parameters['threads']) is int and parameters['threads'] == 1
    assert parameters['preserve_case'] is True
    assert task['parameters'] == report['parameters'] == parameters

    provenance = json.loads(artifacts['provenance.json'])
    assert provenance['schema_version'] == '1'
    expected_provenance_input = {'role': 'primary', 'file_id': file['id'],
                                 **{key: file[key] for key in ('id', 'project_id', 'name', 'format', 'size', 'sha256', 'version', 'source_type')}}
    assert provenance['input'] == expected_provenance_input
    assert provenance['inputs'] == [expected_provenance_input]
    for key in ('tool_id', 'tool_version', 'parameters', 'created_at', 'started_at', 'finished_at'):
        assert provenance[key] == task[key], key
    assert provenance['task_id'] == task['id']
    timestamps = [datetime.fromisoformat(task[key]) for key in ('created_at', 'started_at', 'finished_at')]
    assert timestamps[0] <= timestamps[1] <= timestamps[2]
    assert provenance['runtime_versions'] == {'python': platform.python_version(), 'gemmi': importlib.metadata.version('gemmi'),
                                              'biopython': importlib.metadata.version('biopython'), 'structuralab': app_version}
    for key in ('method', 'tool', 'execution', 'policy', 'limitations'):
        assert provenance[key] == report[key], key

    # Validate hashes for all six persisted results; the sidecar describes the
    # other five, since a JSON document cannot embed its own content digest.
    results = task['results']
    assert len(results) == len(ARTIFACTS) and {row['name'] for row in results} == ARTIFACTS
    assert len({row['id'] for row in results}) == len(results)
    expected_artifacts = {}
    for name, content in artifacts.items():
        expected_artifacts[name] = {'name': name, 'sha256': hashlib.sha256(content).hexdigest(), 'size': len(content), 'media_type': MIMES[name]}
    for row in results:
        assert all(row[key] == value for key, value in expected_artifacts[row['name']].items()), row['name']
        assert row['kind'] == ('provenance' if row['name'] == 'provenance.json' else 'result')
        assert row['format'] == Path(row['name']).suffix[1:]
        assert row['download_url'] == f"/api/results/{row['id']}/download" and row['raw_url'] == f"/api/results/{row['id']}/raw"
    descriptors = provenance['artifacts']
    assert len(descriptors) == 5 and {row['name'] for row in descriptors} == ARTIFACTS - {'provenance.json'}
    for descriptor in descriptors:
        assert descriptor == expected_artifacts[descriptor['name']], descriptor['name']
    assert provenance['artifact'] == descriptors[0]

    runtime = tool['runtime']
    assert tool['available'] is True and runtime['available'] is True
    assert report['tool']['name'] == 'MAFFT' and report['tool']['wrapper_version'] == tool['version']
    for key in ('version', 'runtime_sha256', 'archive_sha256', 'source_url', 'license'):
        assert report['tool'][key] == runtime[key], key
    for key in ('runtime_sha256', 'archive_sha256'):
        assert re.fullmatch('[0-9a-f]{64}', runtime[key]), key
    assert runtime['version'] and runtime['source_url'] and runtime['license']

    execution = report['execution']
    kind = parameters['sequence_type']
    expected_argv = [str(ROOT / 'tools/mafft/runtime/mafft-win/usr/bin/bash.exe'), '--noprofile', '--norc', '/usr/bin/mafft',
                     '--retree', '2', '--maxiterate', '0', '--thread', '1', '--inputorder',
                     '--amino' if kind == 'protein' else '--nuc', '--anysymbol', 'input.fasta']
    assert execution['argv'] == expected_argv
    assert type(execution['exit_code']) is int and execution['exit_code'] == 0
    assert execution['timeout_seconds'] == 120 and execution['windows_job_kill_on_close'] is True
    assert math.isfinite(execution['elapsed_seconds']) and execution['elapsed_seconds'] >= 0
    assert re.fullmatch('[0-9a-f]{64}', execution['stdout_sha256'])
    assert execution['stderr_sha256'] == hashlib.sha256(artifacts['mafft_stderr.txt']).hexdigest()
    # Raw native stdout is not exported; its recorded digest cannot be compared
    # to the rewrapped alignment.fasta. Stderr is exported byte-for-byte.
    native_strategy = re.search(r'Strategy:\s*\n\s*(FFT-NS-[12])\b', artifacts['mafft_stderr.txt'].decode('utf-8', errors='replace'))
    expected_strategy = 'FFT-NS-1' if len(report['records']) == 2 else 'FFT-NS-2'
    assert native_strategy and native_strategy.group(1) == expected_strategy
    assert execution['requested_strategy'] == 'FFT-NS-2' and execution['reported_strategy'] == expected_strategy
    assert report['method'] == f'MAFFT {expected_strategy} multiple sequence alignment'
    if len(report['records']) == 2:
        assert any('FFT-NS-1' in warning for warning in report['warnings'])
    policy = report['policy']
    for key, expected in {'sequence_type': kind, 'strategy': 'FFT-NS-2', 'threads': 1, 'max_seconds': 120,
                          'min_records': 2, 'max_records': 100, 'max_symbols_per_record': 5000, 'max_total_symbols': 50000,
                          'max_alignment_cells': 1000000, 'max_header_characters': 1000,
                          'gap_positions': None, 'gaps_stops_input': 'rejected',
                          'case': 'preserved exactly; scoring is case insensitive',
                          'direction': 'as supplied; no reverse complement'}.items():
        assert policy[key] == expected, key
    alphabets = {'protein': 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'dna': 'ACGTRYSWKMBDHVN', 'rna': 'ACGURYSWKMBDHVN'}
    assert policy['alphabet'] == ''.join(sorted(alphabets[kind]))


def verify_restart(before, after):
    assert before['status'] == 'completed' and before['logs']
    assert after == before, 'Complete task records changed across restart'


def verify_artifacts(source: bytes, artifacts: dict[str, bytes], file: dict, task: dict, tool: dict, parameters: dict, app_version: str):
    """Use original FASTA and actual exported alignment, not the report's maps, as oracle."""
    assert set(artifacts) == ARTIFACTS
    records = list(SeqIO.parse(io.StringIO(source.decode('utf-8-sig')), 'fasta'))
    headers = [line[1:] for line in source.decode('utf-8-sig').splitlines() if line.startswith('>')]
    alignment = AlignIO.read(io.StringIO(artifacts['alignment.fasta'].decode('utf8')), 'fasta')
    report = json.loads(artifacts['msa.json'])
    assert report['schema_version'] == '1'
    assert len(alignment) == len(records) == len(report['records'])
    width = alignment.get_alignment_length()
    assert width > 0 and width * len(records) <= 1_000_000
    expected_mapping, expected_metadata, source_total, gap_total = {}, [], 0, 0
    gaps = []
    for index, (original, aligned, row) in enumerate(zip(records, alignment, report['records']), 1):
        key = f'seq_{index:06d}'
        sequence, source_sequence = str(aligned.seq), str(original.seq)
        assert aligned.id == key and aligned.description == key
        assert row['row_id'] == key and row['record_index'] == index
        assert row['source_id'] == original.id and row['source_header'] == headers[index-1]
        assert sequence.replace('-', '') == source_sequence
        assert row['source_sequence'] == source_sequence and row['aligned_sequence'] == sequence
        assert row['source_length'] == len(source_sequence)
        source_total += len(source_sequence)
        inverse, forward, source_position = [], [], 0
        for column, symbol in enumerate(sequence, 1):
            if symbol == '-':
                position = None; gaps.append((index, column))
            else:
                source_position += 1; position = source_position; forward.append(column)
                assert symbol == source_sequence[position-1]
            inverse.append(position)
            expected_mapping[(key, str(column))] = {'row_id': key, 'record_index': str(index), 'alignment_column': str(column), 'source_position': str(position) if position is not None else '', 'symbol': symbol, 'is_gap': str(position is None).lower()}
        assert row['source_to_alignment'] == forward
        assert row['alignment_to_source'] == inverse
        assert row['gap_count'] == sequence.count('-')
        gap_total += row['gap_count']
        expected_metadata.append({'row_id': key, 'record_index': str(index), 'source_id': original.id, 'source_header': headers[index-1], 'source_length': str(len(source_sequence))})
    mapping = list(csv.DictReader(io.StringIO(artifacts['position_mapping.csv'].decode('utf-8-sig'))))
    assert len(mapping) == width * len(records)
    assert len({(row['row_id'], row['alignment_column']) for row in mapping}) == len(mapping)
    assert {(row['row_id'], row['alignment_column']): row for row in mapping} == expected_mapping
    metadata = list(csv.DictReader(io.StringIO(artifacts['sequence_metadata.csv'].decode('utf-8-sig'))))
    assert metadata == expected_metadata
    metrics = report['metrics']
    assert metrics['sequence_count'] == len(records) and metrics['column_count'] == width
    assert metrics['total_source_symbols'] == source_total and metrics['gap_count'] == gap_total
    assert abs(metrics['gap_fraction'] - gap_total/(width*len(records))) < 1e-10
    assert len(report['columns']) == width
    for column, stats in enumerate(report['columns'], 1):
        symbols = alignment[:, column-1]
        count = symbols.count('-')
        assert count < len(records), 'all-gap column'
        assert stats['column'] == column and stats['gap_count'] == count
        assert stats['non_gap_count'] == len(records)-count
        assert stats['counts'] == dict(Counter(symbol.upper() for symbol in symbols if symbol != '-'))
    assert report['input'] == {'file_id': file['id'], 'sha256': hashlib.sha256(source).hexdigest(),
                               'record_count': len(records), 'total_symbols': source_total}
    verify_provenance(source, artifacts, file, task, tool, parameters, app_version, report)
    return report, {'source_records': len(records), 'alignment_columns': width, 'verified_cells': width*len(records), 'verified_source_positions': source_total, 'gap_cells': len(gaps)}


def main():
    if port_busy(3000) or port_busy(8000):
        raise SystemExit('Stop StructuraLab before isolated MSA acceptance.')
    QA.mkdir(parents=True, exist_ok=False)
    cases = [('cytochrome-c-public.fasta', 'protein'), ('protein-positions.fasta', 'protein'), ('dna-iupac.fasta', 'dna'), ('rna-iupac.fasta', 'rna'), ('protein-ambiguity.fasta', 'protein')]
    report = {'scope': 'actual native MAFFT, independent source/cell/CSV checks and real process restart', 'qa_data_dir': str(QA), 'cases': [], 'result': 'failed'}
    originals, results, completed, previous_alignment = {}, {}, [], None
    command('start')
    try:
        with httpx.Client(base_url='http://localhost:3000/api', timeout=150, trust_env=False) as client:
            definitions = checked(client.get('/tools'))
            mafft = next(tool for tool in definitions if tool['tool_id'] == 'mafft_msa')
            assert mafft['available'], mafft
            app_version = checked(client.get('/health'))['version']
            project = checked(client.post('/projects', json={'name': 'MAFFT full acceptance QA'}), 201)
            uploads = {}
            for filename, kind in cases:
                content = (FIXTURES/filename).read_bytes()
                file = checked(client.post('/files', data={'project_id': project['id']}, files={'file': (filename, content)}), 201)
                uploads[filename] = file; originals[file['id']] = content
            # Wrong type and missing explicit type are rejected without creating a task.
            bad_file = uploads['cytochrome-c-public.fasta']
            for parameters in ({}, {'sequence_type': 'dna'}, {'sequence_type': 'protein', 'threads': True}, {'sequence_type': 'protein', 'strategy': 'auto'}):
                assert client.post('/tasks', json={'tool_id': 'mafft_msa', 'file_id': bad_file['id'], 'parameters': parameters}).status_code == 422
            assert checked(client.get('/tasks', params={'project_id': project['id']})) == []
            for filename, kind in [*cases, cases[0]]:
                file = uploads[filename]; content = originals[file['id']]
                params = {'sequence_type': kind, 'strategy': 'fft-ns-2', 'threads': 1, 'preserve_case': True}
                task = checked(client.post('/tasks', json={'tool_id': 'mafft_msa', 'file_id': file['id'], 'parameters': {'sequence_type': kind}}), 202)
                task = wait_task(client, task['id']); completed.append(task)
                assert task['parameters'] == params and task['tool_version'] == '0.1.0'
                assert len(task['inputs']) == 1 and task['inputs'][0]['sha256'] == file['sha256']
                artifacts = {}
                for result in task['results']:
                    response = client.get(result['download_url'].removeprefix('/api'))
                    assert response.status_code == 200
                    assert len(response.content) == result['size']
                    assert hashlib.sha256(response.content).hexdigest() == result['sha256']
                    raw = client.get(f"/results/{result['id']}/raw")
                    assert raw.status_code == 200 and raw.content == response.content
                    assert response.headers['content-type'].split(';')[0] == raw.headers['content-type'].split(';')[0] == MIMES[result['name']]
                    assert response.headers['x-content-sha256'] == raw.headers['x-content-sha256'] == result['sha256']
                    artifacts[result['name']] = response.content; results[result['id']] = response.content
                parsed, checks = verify_artifacts(content, artifacts, file, task, mafft, params, app_version)
                assert parsed['parameters'] == params
                if 'sequence_type' in parsed:
                    assert parsed['sequence_type'] == kind
                if filename == 'cytochrome-c-public.fasta':
                    if previous_alignment is None: previous_alignment = artifacts['alignment.fasta']
                    else: assert previous_alignment == artifacts['alignment.fasta'], 'single-thread reproducibility'
                if filename == 'protein-positions.fasta':
                    assert checks['gap_cells'] > 0 and checks['alignment_columns'] > 80
                    assert parsed['records'][0]['source_id'] == parsed['records'][1]['source_id']
                    assert parsed['records'][0]['row_id'] != parsed['records'][1]['row_id']
                report['cases'].append({'file': filename, 'sequence_type': kind, 'task_id': task['id'], 'metrics': parsed['metrics'], 'checks': checks, 'tool': parsed['tool']})
        command('stop'); command('start')
        with httpx.Client(base_url='http://localhost:3000/api', timeout=30, trust_env=False) as client:
            for file_id, content in originals.items():
                response = client.get(f'/files/{file_id}/download'); assert response.status_code == 200 and response.content == content
            for result_id, content in results.items():
                response = client.get(f'/results/{result_id}/download'); assert response.status_code == 200 and response.content == content
            for before in completed:
                after = checked(client.get('/tasks/' + before['id']))
                verify_restart(before, after)
        report.update(result='passed', original_count=len(originals), task_count=len(completed), artifact_count=len(results), deterministic_repeat=True, restart='Originals, complete task records/logs and every result byte persisted')
    finally:
        command('stop')
        (ROOT/'.runtime/msa-smoke-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()
