"""Whole-workbench release gate after major changes; services must be stopped."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time
from manage import ROOT, config, port_busy


def fingerprint(data_dir):
    database = data_dir / 'structuralab.sqlite3'
    if not database.exists():
        return {'exists': False}
    with sqlite3.connect(f'{database.as_uri()}?mode=ro', uri=True) as connection:
        tables = [r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        records = {t: sorted(connection.execute(f'SELECT * FROM "{t}"').fetchall(), key=repr) for t in tables}
    hashes = {}
    for directory in ('originals', 'results', 'view_artifacts'):
        for path in sorted((data_dir / directory).glob('*')):
            if path.is_file():
                with path.open('rb') as stream:
                    hashes[str(path.relative_to(data_dir))] = hashlib.file_digest(stream, 'sha256').hexdigest()
    serialized = json.dumps(records, sort_keys=True, ensure_ascii=False).encode()
    return {'exists': True, 'row_counts': {k: len(v) for k, v in records.items()}, 'records_sha256': hashlib.sha256(serialized).hexdigest(), 'file_sha256': hashes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start-after', action='store_true')
    args = parser.parse_args()
    if port_busy(3000) or port_busy(8000):
        raise SystemExit('Stop StructuraLab first. No running service was changed.')
    stamp = time.strftime('%Y%m%d-%H%M%S')
    archive = ROOT / '.runtime' / ('acceptance-' + stamp)
    archive.mkdir(parents=True, exist_ok=False)
    started_unix = time.time()
    data_dir = Path(config()['STRUCTURALAB_DATA_DIR']).resolve()
    before = fingerprint(data_dir)
    node = shutil.which('node')
    if not node:
        raise SystemExit('Node.js unavailable')
    web = ROOT / 'apps/web'
    env = {**config(), 'NEXT_TELEMETRY_DISABLED': '1'}
    commands = [
        ('dependencies', [sys.executable, '-m', 'pip', 'check'], ROOT),
        ('unit-scientific', [sys.executable, '-m', 'pytest', 'tests', '-q', f'--junitxml={archive / "backend-tests.xml"}'], ROOT),
        ('frontend-state', [node, '--test', 'tests/pending-operation.test.mjs'], web),
        ('typescript', [node, str(web / 'node_modules/typescript/bin/tsc'), '--noEmit'], web),
        ('production-build', [node, str(web / 'node_modules/next/dist/bin/next'), 'build'], web),
        ('files-restart', [sys.executable, 'scripts/verify_local.py'], ROOT),
        ('science-restart', [sys.executable, 'scripts/verify_scientific.py'], ROOT),
        ('alignment-restart', [sys.executable, 'scripts/verify_alignment.py'], ROOT),
        ('msa-restart', [sys.executable, 'scripts/verify_msa.py'], ROOT),
        ('preparation-restart', [sys.executable, 'scripts/verify_preparation.py'], ROOT),
        ('views-restart', [sys.executable, 'scripts/verify_views.py'], ROOT),
        ('acquisition-restart', [sys.executable, 'scripts/verify_acquisition.py'], ROOT),
        ('browser-webgl', [sys.executable, 'scripts/verify_browser.py'], ROOT),
    ]
    report = {'started_at': stamp, 'scope': 'complete workbench regression', 'archive': str(archive), 'real_data_dir': str(data_dir), 'original_store': before, 'gates': [], 'result': 'running'}
    try:
        for name, command, cwd in commands:
            print(f'Checking {name} ...', flush=True)
            start = time.monotonic()
            log = archive / (name + '.log')
            with log.open('wb') as output:
                result = subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
            gate = {'name': name, 'exit_code': result.returncode, 'seconds': round(time.monotonic() - start, 2), 'log': str(log)}
            report['gates'].append(gate)
            (archive / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
            if result.returncode:
                raise RuntimeError(f'{name} failed; inspect {log}')
            print(f'Passed {name} ({gate["seconds"]}s)', flush=True)
        after = fingerprint(data_dir)
        report['real_data_unchanged'] = before == after
        report['original_store'] = before
        if before != after:
            raise RuntimeError('Real workspace changed during isolated QA; investigate before release.')
        report['result'] = 'passed'
        if args.start_after:
            subprocess.run([sys.executable, 'scripts/manage.py', 'start'], cwd=ROOT, check=True)
            report['production_started'] = True
        print(f'Whole workbench passed: {archive / "report.json"}', flush=True)
    except Exception as exc:
        report.update(result='failed', error=str(exc))
        raise
    finally:
        # Preserve this run's evidence even when a later check fails; never copy stale prior reports.
        for name in ('browser-tests.xml', 'phase1-smoke-report.json', 'scientific-smoke-report.json', 'alignment-smoke-report.json', 'msa-smoke-report.json', 'preparation-smoke-report.json', 'view-exports-smoke-report.json', 'acquisition-smoke-report.json', 'browser-run.json'):
            source = ROOT / '.runtime' / name
            if source.exists() and source.stat().st_mtime >= started_unix:
                shutil.copy2(source, archive / name)
        for source in (ROOT / '.runtime').glob('*.png'):
            if source.stat().st_mtime >= started_unix:
                (archive / 'screenshots').mkdir(exist_ok=True)
                shutil.copy2(source, archive / 'screenshots' / source.name)
        if any(gate['name'] == 'browser-webgl' for gate in report['gates']):
            artifacts = ROOT / '.runtime/browser-artifacts'
            if artifacts.is_dir():
                shutil.copytree(artifacts, archive / 'browser-artifacts')
        try:
            if 'real_data_unchanged' not in report:
                report['real_data_unchanged'] = before == fingerprint(data_dir)
        except Exception as exc:
            report['real_data_verification_error'] = str(exc)
        report['finished_at'] = time.strftime('%Y-%m-%dT%H:%M:%S%z')
        (archive / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
        (ROOT / '.runtime/latest-acceptance.json').write_text(json.dumps({'report': str(archive / 'report.json'), 'result': report['result']}, indent=2), encoding='utf8')


if __name__ == '__main__':
    main()
