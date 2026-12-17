"""Acceptance-oracle adversarial cases; synthetic metadata, no native processes."""
from copy import deepcopy
import csv
import hashlib
import importlib.metadata
import io
import json
from pathlib import Path
import platform
import sys

import pytest

# Acceptance scripts are executable modules and import their adjacent manager.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from verify_msa import MIMES, ROOT, verify_artifacts, verify_restart


def csv_bytes(fields, rows):
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode('utf-8')


def seal(bundle, descriptors=True):
    """Keep byte hashes consistent so a bad claim cannot fail only on checksum."""
    artifacts, provenance = bundle['artifacts'], bundle['provenance']
    artifacts['msa.json'] = json.dumps(bundle['report'], ensure_ascii=False).encode('utf-8')
    if descriptors:
        provenance['artifacts'] = [{'name': name, 'sha256': hashlib.sha256(artifacts[name]).hexdigest(),
                                    'size': len(artifacts[name]), 'media_type': mime}
                                   for name, mime in MIMES.items() if name != 'provenance.json']
        provenance['artifact'] = deepcopy(provenance['artifacts'][0])
    artifacts['provenance.json'] = json.dumps(provenance, ensure_ascii=False).encode('utf-8')
    bundle['task']['results'] = [
        {'id': f'result-{index}', 'name': name, 'sha256': hashlib.sha256(artifacts[name]).hexdigest(),
         'size': len(artifacts[name]), 'media_type': mime, 'format': Path(name).suffix[1:],
         'kind': 'provenance' if name == 'provenance.json' else 'result',
         'download_url': f'/api/results/result-{index}/download', 'raw_url': f'/api/results/result-{index}/raw'}
        for index, (name, mime) in enumerate(MIMES.items())]


@pytest.fixture
def bundle():
    headers = ['duplicate  原始甲  ', 'duplicate second', 'third']
    sequences = ['AcDE', 'AcE', 'AcD']
    alignments = ['AcDE', 'Ac-E', 'AcD-']
    inverses = [[1, 2, 3, 4], [1, 2, None, 3], [1, 2, 3, None]]
    forwards = [[1, 2, 3, 4], [1, 2, 4], [1, 2, 3]]
    source = ('\ufeff' + ''.join(f'>{header}\r\n{sequence}\r\n' for header, sequence in zip(headers, sequences))).encode('utf-8')
    digest = hashlib.sha256(source).hexdigest()
    records = [{'row_id': f'seq_{i:06d}', 'record_index': i, 'source_id': header.split()[0], 'source_header': header,
                'source_sequence': sequence, 'aligned_sequence': aligned, 'source_length': len(sequence),
                'gap_count': aligned.count('-'), 'source_to_alignment': forward, 'alignment_to_source': inverse}
               for i, (header, sequence, aligned, forward, inverse) in enumerate(zip(headers, sequences, alignments, forwards, inverses), 1)]
    parameters = {'sequence_type': 'protein', 'strategy': 'fft-ns-2', 'threads': 1, 'preserve_case': True}
    file = {'id': 'file-original', 'project_id': 'project-original', 'name': 'synthetic.fa', 'format': 'fasta',
            'sha256': digest, 'size': len(source), 'version': 1, 'source_type': 'unknown'}
    runtime = {'available': True, 'version': 'synthetic-version', 'runtime_sha256': '1' * 64, 'archive_sha256': '2' * 64,
               'source_url': 'https://example.invalid/synthetic-test', 'license': 'Synthetic fixture, not a runtime'}
    tool = {'tool_id': 'mafft_msa', 'version': '0.1.0', 'available': True, 'runtime': runtime}
    stderr = b'Synthetic native-output fixture\nStrategy:\n FFT-NS-2\n'
    policy = {'sequence_type': 'protein', 'strategy': 'FFT-NS-2', 'threads': 1, 'max_seconds': 120,
              'min_records': 2, 'max_records': 100, 'max_symbols_per_record': 5000, 'max_total_symbols': 50000,
              'max_alignment_cells': 1000000, 'max_header_characters': 1000, 'gap_positions': None,
              'gaps_stops_input': 'rejected', 'case': 'preserved exactly; scoring is case insensitive',
              'direction': 'as supplied; no reverse complement', 'alphabet': 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'}
    execution = {'argv': [str(ROOT / 'tools/mafft/runtime/mafft-win/usr/bin/bash.exe'), '--noprofile', '--norc', '/usr/bin/mafft',
                          '--retree', '2', '--maxiterate', '0', '--thread', '1', '--inputorder', '--amino', '--anysymbol', 'input.fasta'],
                 'exit_code': 0, 'timeout_seconds': 120, 'windows_job_kill_on_close': True, 'elapsed_seconds': .25,
                 'stdout_sha256': '3' * 64, 'stderr_sha256': hashlib.sha256(stderr).hexdigest(),
                 'requested_strategy': 'FFT-NS-2', 'reported_strategy': 'FFT-NS-2'}
    report = {'schema_version': '1', 'input': {'file_id': file['id'], 'sha256': digest, 'record_count': 3, 'total_symbols': 10},
              'parameters': deepcopy(parameters), 'records': records,
              'metrics': {'sequence_count': 3, 'column_count': 4, 'total_source_symbols': 10, 'gap_count': 2, 'gap_fraction': 2/12},
              'columns': [{'column': i, 'gap_count': gap, 'non_gap_count': 3-gap, 'counts': {symbol: 3-gap}}
                          for i, symbol, gap in [(1, 'A', 0), (2, 'C', 0), (3, 'D', 1), (4, 'E', 1)]],
              'tool': {'name': 'MAFFT', 'wrapper_version': '0.1.0', **{key: value for key, value in runtime.items() if key != 'available'}},
              'method': 'MAFFT FFT-NS-2 multiple sequence alignment', 'execution': execution, 'policy': policy,
              'warnings': ['Synthetic fixture with duplicate headers'], 'limitations': ['Synthetic verification fixture only']}
    task = {'id': 'task-original', 'tool_id': 'mafft_msa', 'tool_version': '0.1.0', 'status': 'completed', 'error': None,
            'file_id': file['id'], 'project_id': file['project_id'], 'input_sha256': digest, 'reference_file_id': None,
            'inputs': [{'role': 'primary', 'file_id': file['id'], **{key: file[key] for key in ('sha256', 'name', 'format', 'version')}}],
            'parameters': deepcopy(parameters), 'created_at': '2026-01-01T00:00:00+00:00', 'started_at': '2026-01-01T00:00:01+00:00',
            'finished_at': '2026-01-01T00:00:02+00:00', 'logs': [{'timestamp': '2026-01-01T00:00:02+00:00', 'level': 'info', 'message': 'Synthetic completion'}]}
    provenance_input = {'role': 'primary', 'file_id': file['id'], **file}
    provenance = {'schema_version': '1', 'task_id': task['id'], 'input': deepcopy(provenance_input), 'inputs': [deepcopy(provenance_input)],
                  **{key: deepcopy(task[key]) for key in ('tool_id', 'tool_version', 'parameters', 'created_at', 'started_at', 'finished_at')},
                  **{key: deepcopy(report[key]) for key in ('method', 'tool', 'execution', 'policy', 'limitations')},
                  'runtime_versions': {'python': platform.python_version(), 'gemmi': importlib.metadata.version('gemmi'),
                                       'biopython': importlib.metadata.version('biopython'), 'structuralab': '0.4.0'}}
    mapping = [{'row_id': row['row_id'], 'record_index': row['record_index'], 'alignment_column': i,
                'source_position': '' if position is None else position, 'symbol': symbol, 'is_gap': str(position is None).lower()}
               for row in records for i, (symbol, position) in enumerate(zip(row['aligned_sequence'], row['alignment_to_source']), 1)]
    metadata_fields = ['row_id', 'record_index', 'source_id', 'source_header', 'source_length']
    artifacts = {'alignment.fasta': ''.join(f">{row['row_id']}\n{row['aligned_sequence']}\n" for row in records).encode('ascii'),
                 'position_mapping.csv': csv_bytes(list(mapping[0]), mapping),
                 'sequence_metadata.csv': csv_bytes(metadata_fields, [{key: row[key] for key in metadata_fields} for row in records]),
                 'mafft_stderr.txt': stderr}
    result = dict(source=source, artifacts=artifacts, file=file, task=task, tool=tool, parameters=parameters,
                  app_version='0.4.0', report=report, provenance=provenance)
    seal(result)
    return result


def verify(bundle):
    return verify_artifacts(**{key: bundle[key] for key in ('source', 'artifacts', 'file', 'task', 'tool', 'parameters', 'app_version')})


def test_valid_synthetic_bundle_checks_every_cell_and_metadata(bundle):
    _, checks = verify(bundle)
    assert checks == {'source_records': 3, 'alignment_columns': 4, 'verified_cells': 12, 'verified_source_positions': 10, 'gap_cells': 2}
    verify_restart(bundle['task'], deepcopy(bundle['task']))


@pytest.mark.parametrize('target,field,value', [
    ('report-input', 'record_count', 99), ('report-input', 'total_symbols', 99), ('report-input', 'file_id', 'other-file'),
    ('provenance-input', 'file_id', 'other-file'), ('provenance-input', 'project_id', 'other-project'),
    ('provenance', 'task_id', 'other-task'), ('provenance', 'tool_version', 'old'),
    ('provenance', 'finished_at', '2026-01-01T00:00:01+00:00'),
    ('file', 'size', 1), ('task', 'input_sha256', 'bad'), ('task', 'file_id', 'other-file'),
    ('task', 'project_id', 'other-project'), ('task', 'error', 'failed-but-completed'),
    ('task', 'reference_file_id', 'unexpected-reference'),
    ('tool-report', 'runtime_sha256', '0' * 64), ('tool-report', 'version', 'invented'),
    ('tool-report', 'wrapper_version', 'old'),
    ('execution', 'exit_code', 99), ('execution', 'stderr_sha256', '0' * 64),
    ('execution', 'windows_job_kill_on_close', False), ('execution', 'timeout_seconds', 999),
    ('execution', 'elapsed_seconds', float('nan')), ('execution', 'reported_strategy', 'FFT-NS-1'),
    ('policy', 'threads', 2), ('policy', 'alphabet', 'ACGT'),
])
def test_internally_rehashed_metadata_poisoning_is_rejected(bundle, target, field, value):
    locations = {'report-input': bundle['report']['input'], 'provenance-input': bundle['provenance']['input'],
                 'provenance': bundle['provenance'], 'file': bundle['file'], 'task': bundle['task'],
                 'tool-report': bundle['report']['tool'], 'execution': bundle['report']['execution'], 'policy': bundle['report']['policy']}
    locations[target][field] = value
    if target in {'tool-report', 'execution', 'policy'}:
        key = 'tool' if target == 'tool-report' else target
        bundle['provenance'][key] = deepcopy(bundle['report'][key])
    seal(bundle)
    with pytest.raises(AssertionError):
        verify(bundle)


@pytest.mark.parametrize('field,value', [('sha256', 'bad'), ('size', 1), ('media_type', 'text/html')])
def test_provenance_artifact_descriptors_must_match_actual_bytes(bundle, field, value):
    bundle['provenance']['artifacts'][0][field] = value
    bundle['provenance']['artifact'] = deepcopy(bundle['provenance']['artifacts'][0])
    seal(bundle, descriptors=False)
    with pytest.raises(AssertionError):
        verify(bundle)


def test_provenance_cannot_hide_duplicate_artifact_descriptors(bundle):
    bundle['provenance']['artifacts'][1] = deepcopy(bundle['provenance']['artifacts'][0])
    seal(bundle, descriptors=False)
    with pytest.raises(AssertionError):
        verify(bundle)


def test_execution_arguments_must_match_the_fixed_native_command(bundle):
    bundle['report']['execution']['argv'].extend(['--thread', '8'])
    bundle['provenance']['execution'] = deepcopy(bundle['report']['execution'])
    seal(bundle)
    with pytest.raises(AssertionError):
        verify(bundle)


@pytest.mark.parametrize('field,value', [('tool_version', 'old'), ('project_id', 'other-project'), ('input_sha256', 'bad'),
                                      ('created_at', 'other-time'), ('finished_at', 'other-time'), ('error', 'lost state')])
def test_restart_checks_fields_previously_omitted_from_the_gate(bundle, field, value):
    after = deepcopy(bundle['task'])
    after[field] = value
    with pytest.raises(AssertionError):
        verify_restart(bundle['task'], after)
