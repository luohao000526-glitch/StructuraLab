"""Create a verified INTERNAL source archive; excludes user data and native binaries."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.manage import config
from apps.api.release_info import BUILD

DATA_ROOT = Path(config()['STRUCTURALAB_DATA_DIR']).resolve()
ROOT_FILES = {
    '.dockerignore', '.env.example', '.gitignore', '.gitattributes', 'README.md', 'requirements.txt',
    'LICENSE', 'THIRD_PARTY_NOTICES.md',
    'compose.yaml', 'Setup-StructuraLab.cmd', 'Start-StructuraLab.cmd',
    'Stop-StructuraLab.cmd', 'Verify-StructuraLab.cmd', 'Backup-StructuraLab.cmd',
    'Restore-StructuraLab.cmd', 'Migrate-StructuraLab.cmd', 'requirements-win-x64.lock', 'requirements-dev-win-x64.lock',
}
SOURCE_DIRS = {'apps', 'engines', 'infrastructure', 'scripts', 'tests', 'docs', 'packaging'}
EXCLUDED_PARTS = {
    'backups', 'wheelhouse', '.git', '.env', '.next', '.venv', '.runtime', '.checkpoints', 'node_modules',
    '__pycache__', '.pytest_cache', 'test-results', 'playwright-report',
    'validation-artifacts', 'screenshots',
    'data', 'originals', 'results', 'view_artifacts', '.aws', '.ssh',
    'secrets', 'credentials', 'tokens',
}
SOURCE_SUFFIXES = {
    '.py', '.ts', '.tsx', '.js', '.mjs', '.cjs', '.json', '.css', '.md', '.txt',
    '.ps1', '.cmd', '.yaml', '.yml', '.svg', '.pdb', '.cif', '.fasta', '.fa',
    '.png', '.ico', '.Dockerfile',
}
TOOL_METADATA = {
    'tools/mafft/README.md', 'tools/mafft/installation.json',
    'tools/usalign/README.md', 'tools/usalign/installation.json', 'tools/usalign/LICENSE',
}


def included(relative: Path) -> bool:
    resolved = (ROOT / relative).resolve()
    if ROOT not in resolved.parents:
        return False
    if resolved == DATA_ROOT or DATA_ROOT in resolved.parents:
        return False
    if any(part.lower() in EXCLUDED_PARTS or part.lower().startswith('.env') and part.lower() != '.env.example' for part in relative.parts):
        return False
    if relative.suffix in {'.json', '.txt', '.yaml', '.yml'} and re.search(r'(^|[._-])(secret|secrets|credential|credentials|token|tokens)([._-]|$)', relative.name, re.I):
        return False
    if len(relative.parts) == 1:
        return relative.name in ROOT_FILES
    if relative.as_posix() in TOOL_METADATA:
        return True
    return relative.parts[0] in SOURCE_DIRS and relative.suffix in SOURCE_SUFFIXES


def source_paths(directory: Path = ROOT):
    # Prune generated trees before descent, including all native tool payloads.
    for path in sorted(directory.iterdir()):
        if path.is_symlink() or getattr(path.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            continue
        relative = path.relative_to(ROOT)
        if path.is_dir():
            if path.resolve() == DATA_ROOT or DATA_ROOT in path.resolve().parents or path.name.lower() in EXCLUDED_PARTS or (directory == ROOT and path.name not in SOURCE_DIRS):
                continue
            yield from source_paths(path)
        elif included(relative):
            yield path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='New internal release directory; must not exist.')
    args = parser.parse_args()
    output = args.output.resolve()
    if output == ROOT or ROOT in output.parents:
        raise SystemExit('Choose a sibling internal-release directory outside the source tree.')
    output.mkdir(parents=True, exist_ok=False)
    paths = sorted(set(source_paths()) | {ROOT / name for name in TOOL_METADATA if (ROOT / name).is_file()})
    if not all(included(path.relative_to(ROOT)) for path in paths):
        raise SystemExit('An explicit metadata path overlaps an excluded location; no archive was written.')
    entries = []
    archive = output / f'StructuraLab-{BUILD}-internal-source.zip'
    with zipfile.ZipFile(archive, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zipout:
        for path in paths:
            data = path.read_bytes()
            name = path.relative_to(ROOT).as_posix()
            info=zipfile.ZipInfo(name,(2020,1,1,0,0,0))
            info.create_system=3
            info.external_attr=0o100644 << 16
            zipout.writestr(info,data,compress_type=zipfile.ZIP_DEFLATED,compresslevel=9)
            entries.append({'path': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    with zipfile.ZipFile(archive) as zipin:
        assert zipin.testzip() is None
        assert zipin.namelist() == [entry['path'] for entry in entries]
        for entry in entries:
            assert hashlib.sha256(zipin.read(entry['path'])).hexdigest() == entry['sha256']
    manifest = {
        'version': BUILD, 'audience': 'internal-only', 'artifact_kind': 'source-backup-not-installer',
        'archive': archive.name, 'bytes': archive.stat().st_size,
        'sha256': hashlib.sha256(archive.read_bytes()).hexdigest(), 'file_count': len(entries),
        'exclusion_checks': {'all_paths_pass': all(included(Path(entry['path'])) for entry in entries),
                             'configured_data_directory_excluded': True,
                             'forbidden_directory_and_sensitive_filename_rules': True},
        'scope_note': 'Internal source backup only. File membership was reviewed for this release; path rules are not a general secret-content detector.',
        'files': entries,
    }
    (output / 'release-manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf8')
    (output / 'README.md').write_text(
        f'# StructuraLab {BUILD} internal source backup\n\n'
        'For internal source recovery only; not a public installer or an open-source release.\n'
        'No research data, credentials, native tools or installed dependencies are included.\n'
        'Restore matching data separately. US-align and MAFFT require their documented native setup.\n'
        'Build and acceptance instructions are in the source README.md.\n\n'
        f'Archive SHA-256: `{manifest["sha256"]}`\n', encoding='utf8')
    print(json.dumps({key: value for key, value in manifest.items() if key != 'files'}, indent=2))


if __name__ == '__main__':
    main()
