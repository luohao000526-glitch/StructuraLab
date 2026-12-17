"""Real browser checks using an isolated data directory and existing Edge."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import socket

ROOT = Path(__file__).resolve().parents[1]
env = {**os.environ, 'STRUCTURALAB_DATA_DIR': str(ROOT / '.runtime' / ('browser-qa-' + time.strftime('%Y%m%d-%H%M%S'))), 'STRUCTURALAB_E2E': '1'}
for port in (3000, 8000):
    with socket.socket() as sock:
        sock.settimeout(.5)
        if sock.connect_ex(('127.0.0.1', port)) == 0:
            raise SystemExit('Stop StructuraLab before running isolated browser checks.')
subprocess.run([sys.executable, str(ROOT / 'scripts/manage.py'), 'start'], env=env, cwd=ROOT, check=True)
try:
    result = subprocess.run([shutil.which('node'), str(ROOT / 'apps/web/node_modules/@playwright/test/cli.js'), 'test'], cwd=ROOT / 'apps/web', env=env)
    (ROOT / '.runtime/browser-run.json').write_text(json.dumps({'data_dir': env['STRUCTURALAB_DATA_DIR'], 'exit_code': result.returncode}), encoding='utf-8')
finally:
    subprocess.run([sys.executable, str(ROOT / 'scripts/manage.py'), 'stop'], cwd=ROOT, env=env, check=True)
raise SystemExit(result.returncode)
