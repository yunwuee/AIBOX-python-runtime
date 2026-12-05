import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))


class BuildTests(unittest.TestCase):
    def test_build_embeds_current_worker_and_is_reproducible(self):
        import build
        record = build.targets()['windows-x64']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / 'base.zip'
            with zipfile.ZipFile(base, 'w') as archive:
                archive.writestr('plugin.json', json.dumps(dict(schemaVersion=1, version='1.0.0', pythonVersion='3.10.11', abi='x64')))
                archive.writestr('python.exe', b'MZ' + bytes(126))
                archive.writestr('licenses/python.txt', 'Python license')
            record = dict(record, size=base.stat().st_size, sha256=build.file_hash(base))
            first = build.package('windows-x64', base, record, root / 'one', '1.0.42', 'a' * 40)
            second = build.package('windows-x64', base, record, root / 'two', '1.0.42', 'a' * 40)
            one = root / 'one' / 'aibox-python-windows-x64.zip'
            self.assertEqual(one.read_bytes(), (root / 'two' / one.name).read_bytes())
            with zipfile.ZipFile(one) as archive:
                self.assertEqual(archive.read('worker.py'), (ROOT / 'python/worker.py').read_bytes())
                metadata = json.loads(archive.read('plugin.json'))
                self.assertEqual(metadata['runtimeApi'], 1)
                self.assertEqual(metadata['version'], '1.0.42')
                self.assertEqual(metadata['sourceCommit'], 'a' * 40)
            artifact = first['artifacts']['x64']
            self.assertEqual(artifact['sha256'], hashlib.sha256(one.read_bytes()).hexdigest())
            self.assertIn('/AIBOX-python-runtime/releases/download/v1.0.42/', artifact['url'])
            self.assertEqual(first, second)

    def test_bad_base_digest_is_rejected(self):
        import build
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / 'base.zip'
            base.write_bytes(b'wrong')
            record = dict(build.targets()['windows-x64'], size=5, sha256='0' * 64)
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                build.package('windows-x64', base, record, Path(tmp) / 'out', '1.0.1', 'a' * 40)

    def test_unsafe_archive_and_ios_native_files_are_rejected(self):
        import build
        for name, data, system in [('x/../escape', b'text', 'linux'), ('native.so', b'\x7fELF', 'ios'), ('x.dylib', b'text', 'ios')]:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp) / 'base.zip'
                with zipfile.ZipFile(base, 'w') as archive:
                    archive.writestr(name, data)
                with self.assertRaises(ValueError):
                    build.read_archive(base, system)

    def test_linux_case_sensitive_files_are_distinct(self):
        import build
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'case.zip'
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('share/terminfo/2/2621A', b'upper')
                archive.writestr('share/terminfo/2/2621a', b'lower')
            self.assertEqual(len(build.read_archive(path, 'linux')), 2)
            with self.assertRaises(ValueError):
                build.read_archive(path, 'windows')

    def test_all_seven_targets_are_locked(self):
        import build
        self.assertEqual(set(build.targets()), {'android-arm64-v8a', 'android-armeabi-v7a', 'android-x86_64', 'windows-x64', 'linux-x64', 'linux-arm64', 'ios-universal'})
        for target, record in build.targets().items():
            self.assertEqual(target, record['system'] + '-' + record['abi'])
            self.assertRegex(record['sha256'], r'^[0-9a-f]{64}$')
            self.assertIn('/AIBOX-python-runtime/releases/download/runtime-inputs-v1/', record['url'])


if __name__ == '__main__':
    unittest.main()
