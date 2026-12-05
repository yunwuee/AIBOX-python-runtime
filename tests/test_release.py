import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))


class ReleaseTests(unittest.TestCase):
    def test_refuses_partial_release(self):
        import release
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, 'Missing'):
                release.assemble(Path(tmp), Path(tmp) / 'release', '1.0.42', 'a' * 40)

    def test_seven_matching_packages_produce_one_complete_manifest(self):
        import build
        import release
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for target, record in build.targets().items():
                system, abi = record['system'], record['abi']
                base = root / (target + '.zip')
                with zipfile.ZipFile(base, 'w') as archive:
                    archive.writestr('plugin.json', json.dumps(dict(schemaVersion=1, version='1.0.0', pythonVersion=record['pythonVersion'], abi=abi)))
                    archive.writestr(build.ENTRY[system], 'fixture')
                    archive.writestr('licenses/python.txt', 'Python license')
                record = dict(record, size=base.stat().st_size, sha256=build.file_hash(base))
                build.package(target, base, record, root / target, '1.0.42', 'a' * 40)
            output = root / 'release'
            manifest = release.assemble(root, output, '1.0.42', 'a' * 40)
            self.assertEqual(set(manifest['platforms']), {'android', 'windows', 'linux', 'ios'})
            self.assertEqual(sum(len(p['artifacts']) for p in manifest['platforms'].values()), 7)
            self.assertEqual(len(list(output.glob('*.zip'))), 7)
            self.assertEqual(manifest['sourceCommit'], 'a' * 40)
            self.assertEqual(len((output / 'SHA256SUMS.txt').read_text().splitlines()), 12)
            one = root / 'windows-x64' / 'target.json'
            data = json.loads(one.read_bytes())
            data['manifest']['sourceCommit'] = 'b' * 40
            one.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, 'commit'):
                release.assemble(root, root / 'wrong', '1.0.42', 'a' * 40)


if __name__ == '__main__':
    unittest.main()
