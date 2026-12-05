#!/usr/bin/env python3
"""Check platform payloads and execute the bundled worker on desktop runners."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import ssl
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build


def check(target, directory):
    record = build.targets()[target]
    system, abi = record['system'], record['abi']
    manifest = json.loads((directory / 'target.json').read_bytes())['manifest']
    path = directory / f'aibox-python-{system}-{abi}.zip'
    asset = manifest['artifacts'][abi]
    if path.stat().st_size != asset['size'] or build.file_hash(path) != asset['sha256']:
        raise ValueError('Built package digest mismatch')
    files = build.read_archive(path, system)
    metadata = json.loads(files['plugin.json'])
    if metadata['workerSha256'] != hashlib.sha256(files['worker.py']).hexdigest():
        raise ValueError('Worker digest mismatch')
    if system == 'android':
        elf_class, machine = {'arm64-v8a': (2, 183), 'armeabi-v7a': (1, 40), 'x86_64': (2, 62)}[abi]
        count = 0
        for name, data in files.items():
            if data.startswith(b'\x7fELF'):
                if data[4] != elf_class or struct.unpack_from('<H', data, 18)[0] != machine:
                    raise ValueError('Wrong Android ELF ABI: ' + name)
                count += 1
            if name.endswith('.pyc') and data[:4] != bytes.fromhex('6f0d0d0a'):
                raise ValueError('Wrong Python bytecode: ' + name)
        if count < 60:
            raise ValueError('Android standard library extensions are incomplete')
        print(f'{target}: {count} native libraries, 3.10 bytecode, worker and ZIP verified')
        return
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / 'relocated plugin'
        for name, data in files.items():
            dest = stage / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        if system == 'ios':
            subprocess.run([sys.executable, '-I', '-B', __file__, '--ios-resource', str(stage)], check=True, timeout=30)
            print(f'{target}: text-only resources, source syntax, CA trust and dependency imports verified')
            return
        host = {'win32': 'windows', 'linux': 'linux'}.get(sys.platform)
        host_abi = {'amd64': 'x64', 'x86_64': 'x64', 'aarch64': 'arm64', 'arm64': 'arm64'}.get(platform.machine().lower())
        if (host, host_abi) != (system, abi):
            raise ValueError('Desktop smoke must execute on the corresponding native runner')
        executable = stage / build.ENTRY[system]
        if system == 'linux':
            executable.chmod(0o700)
        source = stage / 'smoke-source.py'
        source.write_text('''from base.spider import Spider as Base
from Crypto.Cipher import AES
from lxml import etree
import requests
class Spider(Base):
    def homeContent(self, filters):
        return {'xml': etree.fromstring(b'<x>ok</x>').xpath('string(.)'),
                'aes': AES.new(bytes(16), AES.MODE_ECB).encrypt(bytes(16)).hex(),
                'query': requests.Request('GET', 'https://example.test/', params={'q': 'a b'}).prepare().path_url}
''', encoding='utf-8')
        messages = [{'id': 1, 'op': 'prepare'}, {'id': 2, 'op': 'invoke', 'request': {'path': str(source), 'action': 'home'}}]
        env = dict(os.environ, PYTHONPATH='/absent', PYTHONHOME='/absent', PATH='')
        result = subprocess.run([str(executable), '-E', '-B', '-u', '-X', 'utf8', str(stage / 'worker.py'), '--stdio'],
                                input=''.join(json.dumps(message) + '\n' for message in messages).encode(),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=35, check=True)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        if len(replies) != 2 or record['pythonVersion'] not in replies[0].get('result', ''):
            raise ValueError('Interpreter self-check failed: ' + repr(replies))
        if replies[1].get('result') != {'xml': 'ok', 'aes': '66e94bd4ef8a2c3b884cfa59ca342b2e', 'query': '/?q=a+b'}:
            raise ValueError('Source dispatch failed: ' + repr(replies))
        print(json.dumps(dict(target=target, selfCheck=replies[0]['result'], spider=replies[1]['result'])))


def ios_resources(stage):
    site = stage / 'site-packages'
    for file in stage.rglob('*.py'):
        compile(file.read_bytes(), str(file), 'exec')
    sys.path.insert(0, str(site))
    import requests
    import certifi
    from Crypto.Util.Padding import pad, unpad
    for module in (requests, certifi):
        if not Path(module.__file__).is_relative_to(site):
            raise ValueError('Dependency loaded outside installed resources')
    if not ssl.create_default_context(cafile=certifi.where()).cert_store_stats()['x509_ca']:
        raise ValueError('iOS certificate set is empty')
    if unpad(pad(b'runtime', 16), 16) != b'runtime':
        raise ValueError('iOS Crypto Python resources failed')
    spec = importlib.util.spec_from_file_location('aibox_runtime_smoke', stage / 'worker.py')
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    source = stage / 'smoke-source.py'
    source.write_text("from base.spider import Spider as Base\nclass Spider(Base):\n    def homeContent(self, f): return {'list': ['local']}\n", encoding='utf-8')
    if worker.dispatch({'path': str(source), 'action': 'home'}) != {'list': ['local']}:
        raise ValueError('iOS worker source protocol failed')


def main():
    if sys.argv[1:2] == ['--ios-resource']:
        ios_resources(Path(sys.argv[2]))
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target', required=True, choices=tuple(build.targets()))
    parser.add_argument('--input', type=Path, required=True)
    args = parser.parse_args()
    check(args.target, args.input)


if __name__ == '__main__':
    main()
