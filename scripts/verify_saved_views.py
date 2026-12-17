"""Restore pre-existing saved views from an isolated copy of a prior QA store."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time
from manage import ROOT, port_busy
from verify_workbench import fingerprint

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--data', type=Path, required=True)
args = parser.parse_args()
source = args.data.resolve()
if port_busy(3000) or port_busy(8000):
    raise SystemExit('Stop StructuraLab before isolated compatibility verification.')
if not (source / 'structuralab.sqlite3').is_file():
    raise SystemExit('Existing QA database required.')
before = fingerprint(source)
target = ROOT / '.runtime' / ('legacy-views-' + time.strftime('%Y%m%d-%H%M%S'))
shutil.copytree(source, target)
with sqlite3.connect(target / 'structuralab.sqlite3') as db:
    db.row_factory = sqlite3.Row
    rows = [dict(row) for row in db.execute('SELECT id, project_id, source_kind, state FROM view_exports ORDER BY created_at')]
selected = []
for kind in ('original', 'prepared'):
    record = next((r for r in rows if r['source_kind'] == kind), None)
    if not record: raise SystemExit(f'Missing saved {kind} view in prior QA data.')
    record['state'] = json.loads(record['state'])
    selected.append(record)
fixture = target / 'compatibility-input.json'
fixture.write_text(json.dumps(selected), encoding='utf8')
env = {**os.environ, 'STRUCTURALAB_DATA_DIR': str(target)}
result = {'prior_store':str(source),'isolated_store':str(target),'result':'failed'}
try:
    subprocess.run([sys.executable, 'scripts/manage.py', 'start'], cwd=ROOT, env=env, check=True)
    checked = subprocess.run([shutil.which('node'), 'scripts/verify-saved-views.mjs', str(fixture)], cwd=ROOT/'apps/web', env=env)
    result.update(exit_code=checked.returncode,result='passed' if checked.returncode == 0 else 'failed')
finally:
    subprocess.run([sys.executable, 'scripts/manage.py', 'stop'], cwd=ROOT, env=env, check=True)
    result['prior_store_unchanged'] = before == fingerprint(source)
    if not result['prior_store_unchanged']: result['result'] = 'failed'
    (target/'compatibility-report.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    print(json.dumps(result,indent=2))
raise SystemExit(0 if result['result'] == 'passed' else 1)
