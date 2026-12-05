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


class PublishTests(unittest.TestCase):
    def test_new_draft_uses_create_response_when_list_has_not_refreshed(self):
        import release
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'python-plugin-manifest.json').write_text(json.dumps({'version': '1.0.42', 'sourceCommit': 'a' * 40}))
            for index in range(12):
                (root / ('asset-' + str(index) + '.zip')).write_bytes(b'fixture')
            assets = []
            calls = []
            remote = dict(id=42, tag_name='v1.0.42', draft=True, assets=assets)
            endpoint = 'repos/' + release.build.CONFIG['repository'] + '/releases'
            def api(*args):
                calls.append(args)
                if args[:2] == ('release', 'create'):
                    return 'https://github.com/example/releases/tag/v1.0.42'
                if args[:3] == ('api', '--method', 'POST'):
                    if args[3] == endpoint:
                        return json.dumps(remote)
                    self.assertIn('/releases/42/assets?name=', args[3])
                    path = Path(args[args.index('--input') + 1])
                    assets.append(dict(name=path.name, state='uploaded', size=path.stat().st_size,
                                       digest='sha256:' + release.build.file_hash(path)))
                    return json.dumps(assets[-1])
                if args[:3] == ('api', '--method', 'PATCH'):
                    self.assertEqual(args[3], endpoint + '/42')
                    remote['draft'] = False
                    return json.dumps(remote)
                self.assertEqual(args[0], 'api')
                if args[1] == endpoint + '?per_page=100':
                    return '[]'
                self.assertEqual(args[1], endpoint + '/42')
                return json.dumps(remote)
            with patch.object(release, 'gh', side_effect=api):
                release.publish(root, '1.0.42', 'a' * 40)
            self.assertFalse(remote['draft'])
            self.assertEqual(sum(call == ('api', endpoint + '?per_page=100') for call in calls), 1)
            self.assertFalse(any(call[0] == 'release' for call in calls))

    def test_retries_starter_assets_only_in_unpublished_drafts(self):
        import release
        from unittest.mock import patch
        for draft in (True, False):
            with self.subTest(draft=draft), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / 'python-plugin-manifest.json').write_text(json.dumps({'version': '1.0.42', 'sourceCommit': 'a' * 40}))
                for index in range(12):
                    (root / ('asset-' + str(index) + '.zip')).write_bytes(b'fixture')
                files = {path.name: path for path in root.iterdir()}
                assets = {name: dict(id=index, name=name, size=path.stat().st_size,
                                    digest='sha256:' + release.build.file_hash(path), state='uploaded')
                          for index, (name, path) in enumerate(files.items())}
                starter = assets['asset-0.zip']
                starter.update(size=0, digest=None, state='starter')
                remote = dict(id=42, tag_name='v1.0.42', draft=draft)
                calls = []
                def api(*args):
                    calls.append(args)
                    if args[:3] == ('api', '--method', 'DELETE'):
                        assets.pop('asset-0.zip')
                        return ''
                    if args[:3] == ('api', '--method', 'POST'):
                        path = Path(args[args.index('--input') + 1])
                        assets[path.name] = dict(name=path.name, size=path.stat().st_size,
                                                digest='sha256:' + release.build.file_hash(path), state='uploaded')
                        return ''
                    if args[:3] == ('api', '--method', 'PATCH'):
                        return ''
                    value = dict(remote, assets=list(assets.values()))
                    return json.dumps([value] if '?' in args[1] else value)
                with patch.object(release, 'gh', side_effect=api):
                    if draft:
                        release.publish(root, '1.0.42', 'a' * 40)
                        self.assertTrue(any(call[:3] == ('api', '--method', 'DELETE') for call in calls))
                    else:
                        with self.assertRaises(ValueError):
                            release.publish(root, '1.0.42', 'a' * 40)
                        self.assertFalse(any(call[:3] == ('api', '--method', 'DELETE') for call in calls))


if __name__ == '__main__':
    unittest.main()
