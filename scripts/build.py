#!/usr/bin/env python3
"""Assemble an app-local plugin from locked native inputs and this checkout's Python."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import tempfile
from urllib.parse import urlsplit
from urllib.request import urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT / 'runtime.json').read_bytes())
MAX_BYTES = 160 * 1024 * 1024
MAX_EXPANDED = 512 * 1024 * 1024
ENTRY = {'windows': 'python.exe', 'linux': 'bin/python3.10',
         'android': 'lib/libpython3.10.so', 'ios': 'site-packages/requests/__init__.py'}


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf-8')


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def targets():
    return json.loads((ROOT / 'locks/base-runtimes.json').read_bytes())['targets']


def validate_identity(version, commit):
    if not re.fullmatch(r'1\.\d+\.\d+', version) or not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('Invalid compatible version or source commit')


def check_input(path, record):
    if path.stat().st_size != record['size'] or file_hash(path) != record['sha256']:
        raise ValueError('Locked runtime size or SHA-256 mismatch: ' + path.name)


def fetch(record, cache, offline=False):
    uri = urlsplit(record['url'])
    if (uri.scheme != 'https' or uri.netloc != 'github.com' or uri.query or uri.fragment
            or not uri.path.startswith('/' + CONFIG['repository'] + '/releases/download/runtime-inputs-v1/')):
        raise ValueError('Untrusted runtime input URL')
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / uri.path.rsplit('/', 1)[-1]
    if path.is_file():
        check_input(path, record)
    elif offline:
        raise FileNotFoundError('Missing locked offline input: ' + str(path))
    else:
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            candidate = Path(tmp) / path.name
            received = 0
            with urlopen(record['url'], timeout=60) as response, candidate.open('wb') as stream:
                for chunk in iter(lambda: response.read(1024 * 512), b''):
                    received += len(chunk)
                    if received > record['size'] or received > MAX_BYTES:
                        raise ValueError('Oversized runtime input')
                    stream.write(chunk)
            check_input(candidate, record)
            candidate.replace(path)
    return path


def safe_path(name):
    path = PurePosixPath(name)
    if (not name or path.is_absolute() or path.as_posix() != name or '\\' in name or ':' in name
            or any(part in ('', '.', '..') for part in name.split('/'))
            or any(ord(char) < 32 for char in name)):
        raise ValueError('Invalid plugin path: ' + repr(name))


def read_archive(path, system):
    files = {}
    seen = set()
    total = 0
    if path.stat().st_size > MAX_BYTES:
        raise ValueError('Oversized runtime ZIP')
    with zipfile.ZipFile(path) as archive:
        if len(archive.infolist()) > 20000:
            raise ValueError('Too many runtime entries')
        for entry in archive.infolist():
            name = entry.filename.rstrip('/') if entry.is_dir() else entry.filename
            safe_path(name)
            mode = stat.S_IFMT(entry.external_attr >> 16)
            key = name if system == 'linux' else name.casefold()
            if key in seen or entry.flag_bits & 1 or mode not in (0, stat.S_IFREG, stat.S_IFDIR):
                raise ValueError('Duplicate, encrypted or non-regular runtime entry')
            seen.add(key)
            if entry.is_dir():
                continue
            total += entry.file_size
            if entry.file_size < 0 or total > MAX_EXPANDED:
                raise ValueError('Oversized expanded runtime')
            data = archive.read(entry)
            if system == 'ios':
                if Path(name).suffix.lower() in {'.so', '.dylib', '.fwork', '.exe', '.dll', '.pyd', '.a', '.pyc'}:
                    raise ValueError('Native or compiled resource in iOS ZIP: ' + name)
                if data.startswith((b'MZ', b'\x7fELF', b'\xcf\xfa\xed\xfe', b'\xfe\xed\xfa\xcf', b'\xca\xfe\xba\xbe')) or b'\0' in data:
                    raise ValueError('Binary resource in iOS ZIP: ' + name)
            if Path(name).suffix.lower() in {'.apk', '.ipa', '.dex', '.jks', '.keystore'}:
                raise ValueError('Forbidden runtime payload: ' + name)
            files[name] = data
    regular = {name if system == 'linux' else name.casefold() for name in files}
    for name in files:
        for index in range(1, len(name.split('/'))):
            parent = '/'.join(name.split('/')[:index])
            if (parent if system == 'linux' else parent.casefold()) in regular:
                raise ValueError('Runtime file/directory collision')
    return files


def write_zip(path, files, executable):
    with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name, data in sorted(files.items()):
            safe_path(name)
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | (0o755 if name == executable else 0o644)) << 16
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)


def package(target, base, record, output, version, commit):
    validate_identity(version, commit)
    check_input(base, record)
    system, abi = record['system'], record['abi']
    if target != system + '-' + abi:
        raise ValueError('Target does not match the locked ABI')
    files = read_archive(base, system)
    metadata = json.loads(files['plugin.json'])
    if metadata.get('pythonVersion') != record['pythonVersion'] or metadata.get('abi') != abi or ENTRY[system] not in files:
        raise ValueError('Base runtime identity does not match lock')
    if not any(name.startswith('licenses/') for name in files):
        raise ValueError('Base runtime licenses are missing')
    worker = (ROOT / 'python/worker.py').read_bytes()
    if len(worker) > 1024 * 1024:
        raise ValueError('Worker exceeds supported size')
    compile(worker, 'worker.py', 'exec', dont_inherit=True)
    files['worker.py'] = worker
    metadata = dict(schemaVersion=1, runtimeApi=CONFIG['runtimeApi'], version=version,
                    pythonVersion=record['pythonVersion'], abi=abi, sourceCommit=commit,
                    baseArchiveSha256=record['sha256'], workerSha256=hashlib.sha256(worker).hexdigest())
    files['plugin.json'] = json_bytes(metadata)
    files['licenses/AIBOX-python-runtime.txt'] = (ROOT / 'LICENSE').read_bytes()
    output.mkdir(parents=True, exist_ok=True)
    name = f'aibox-python-{system}-{abi}.zip'
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        staged = Path(tmp) / name
        write_zip(staged, files, ENTRY[system] if system in ('windows', 'linux') else None)
        asset = dict(url=f'https://github.com/{CONFIG["repository"]}/releases/download/v{version}/{name}',
                     size=staged.stat().st_size, sha256=file_hash(staged))
        manifest = dict(schemaVersion=1, runtimeApi=CONFIG['runtimeApi'], version=version,
                        pythonVersion=record['pythonVersion'], sourceCommit=commit, artifacts={abi: asset})
        (Path(tmp) / 'target.json').write_bytes(json_bytes(dict(target=target, system=system, manifest=manifest)))
        staged.replace(output / name)
        (Path(tmp) / 'target.json').replace(output / 'target.json')
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', required=True, choices=tuple(targets()))
    parser.add_argument('--version', required=True)
    parser.add_argument('--commit')
    parser.add_argument('--cache', type=Path, default=ROOT / '.cache')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--offline', action='store_true')
    args = parser.parse_args()
    commit = args.commit or subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    record = targets()[args.target]
    base = fetch(record, args.cache, args.offline)
    manifest = package(args.target, base, record, args.output or ROOT / 'dist' / args.target, args.version, commit)
    print(json.dumps(manifest, indent=2))


if __name__ == '__main__':
    main()
