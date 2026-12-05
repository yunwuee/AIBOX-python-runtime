#!/usr/bin/env python3
"""Validate complete build artifacts and publish without exposing partial releases."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

import build


def assemble(source, output, version, commit):
    build.validate_identity(version, commit)
    expected = build.targets()
    records = {}
    for path in source.rglob('target.json'):
        data = json.loads(path.read_bytes())
        target = data['target']
        if target not in expected or target in records:
            raise ValueError('Unknown or duplicate build target: ' + target)
        records[target] = (path.parent, data)
    missing = set(expected) - records.keys()
    if missing:
        raise ValueError('Missing build targets: ' + ', '.join(sorted(missing)))
    platforms = {}
    packages = []
    worker = (build.ROOT / 'python/worker.py').read_bytes()
    for target, (directory, data) in sorted(records.items()):
        locked = expected[target]
        system, abi = locked['system'], locked['abi']
        manifest = data['manifest']
        if manifest.get('sourceCommit') != commit:
            raise ValueError('Plugin source commit mismatch: ' + target)
        if (data.get('system') != system or manifest.get('schemaVersion') != 1 or manifest.get('runtimeApi') != 1
                or manifest.get('version') != version or manifest.get('pythonVersion') != locked['pythonVersion']
                or set(manifest.get('artifacts', {})) != {abi}):
            raise ValueError('Plugin manifest identity mismatch: ' + target)
        name = f'aibox-python-{system}-{abi}.zip'
        asset = manifest['artifacts'][abi]
        path = directory / name
        if (asset['url'] != f'https://github.com/{build.CONFIG["repository"]}/releases/download/v{version}/{name}'
                or path.stat().st_size != asset['size'] or build.file_hash(path) != asset['sha256']):
            raise ValueError('Plugin artifact identity or digest mismatch: ' + target)
        files = build.read_archive(path, system)
        metadata = json.loads(files['plugin.json'])
        if (metadata.get('sourceCommit') != commit or metadata.get('version') != version
                or metadata.get('runtimeApi') != 1 or metadata.get('abi') != abi
                or files.get('worker.py') != worker):
            raise ValueError('Plugin contents or worker commit mismatch: ' + target)
        if build.ENTRY[system] not in files or not any(name.startswith('licenses/') for name in files):
            raise ValueError('Plugin entry or license missing: ' + target)
        platform = platforms.setdefault(system, dict(schemaVersion=1, runtimeApi=1, version=version,
                                                    pythonVersion=locked['pythonVersion'], sourceCommit=commit, artifacts={}))
        platform['artifacts'][abi] = asset
        packages.append(path)
    result = dict(schemaVersion=1, runtimeApi=1, version=version, sourceCommit=commit, platforms=platforms)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() and any(output.iterdir()):
        raise ValueError('Release output directory must be empty')
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp)
        for path in packages:
            shutil.copyfile(path, stage / path.name)
        for system, manifest in platforms.items():
            (stage / (system + '.json')).write_bytes(build.json_bytes(manifest))
        (stage / 'python-plugin-manifest.json').write_bytes(build.json_bytes(result))
        sums = ''.join(build.file_hash(path) + '  ' + path.name + '\n' for path in sorted(stage.iterdir()))
        (stage / 'SHA256SUMS.txt').write_text(sums, encoding='ascii', newline='\n')
        output.mkdir(parents=True, exist_ok=True)
        for path in stage.iterdir():
            path.replace(output / path.name)
    return result


def gh(*args):
    return subprocess.check_output(['gh', *map(str, args)], text=True, encoding='utf-8')


def publish(directory, version, commit):
    build.validate_identity(version, commit)
    repo = build.CONFIG['repository']
    tag = 'v' + version
    manifest = json.loads((directory / 'python-plugin-manifest.json').read_bytes())
    if manifest['sourceCommit'] != commit or manifest['version'] != version:
        raise ValueError('Release metadata does not match the requested commit')
    files = sorted(path for path in directory.iterdir() if path.is_file())
    if len(files) != 13:
        raise ValueError('Expected seven ZIPs, four platform manifests, root manifest and checksums')
    existing = json.loads(gh('api', f'repos/{repo}/releases?per_page=100'))
    release = next((item for item in existing if item['tag_name'] == tag), None)
    if release is None:
        notes = directory.parent / 'release-notes.md'
        notes.write_text(f'Python 插件 {version}，运行桥 API 1。\n\n'
                         f'源码提交：{commit}\n\n'
                         'Android 三种架构、Windows x64、Linux x64/ARM64 和 iOS 资源包均构建并检查成功。'
                         '修改 python/worker.py 后推送 main 可自动生成后续版本。客户端按系统及架构下载并在本机运行，支持离线复用。'
                         '\n\niOS 解释器和原生扩展继续由主应用签名，资源包不含可下载的 Mach-O。\n', encoding='utf-8')
        metadata = directory.parent / 'release-metadata.json'
        metadata.write_bytes(build.json_bytes(dict(tag_name=tag, target_commitish=commit,
                                                   name='Python 插件 ' + version, draft=True,
                                                   make_latest='false', body=notes.read_text(encoding='utf-8'))))
        release = json.loads(gh('api', '--method', 'POST', f'repos/{repo}/releases', '--input', metadata))
    assets = {asset['name']: asset for asset in release['assets']}
    for path in files:
        asset = assets.get(path.name)
        if asset and release['draft'] and asset.get('state') == 'starter':
            gh('api', '--method', 'DELETE', f'repos/{repo}/releases/assets/{asset["id"]}')
            asset = None
        if asset:
            if asset['size'] != path.stat().st_size or asset.get('digest') != 'sha256:' + build.file_hash(path):
                raise ValueError('Published asset differs; refusing overwrite: ' + path.name)
        else:
            if not release['draft']:
                raise ValueError('Published release is incomplete; refusing mutation')
            gh('api', '--method', 'POST',
               f'https://uploads.github.com/repos/{repo}/releases/{release["id"]}/assets?name={path.name}',
               '--input', path, '-H', 'Content-Type: application/octet-stream')
    final = json.loads(gh('api', f'repos/{repo}/releases/{release["id"]}'))
    if set(asset['name'] for asset in final['assets']) != {path.name for path in files}:
        raise ValueError('Remote release asset set does not match the verified build')
    for path in files:
        asset = next(item for item in final['assets'] if item['name'] == path.name)
        if asset['state'] != 'uploaded' or asset['size'] != path.stat().st_size or asset.get('digest') != 'sha256:' + build.file_hash(path):
            raise ValueError('Remote asset verification failed: ' + path.name)
    if final['draft']:
        gh('api', '--method', 'PATCH', f'repos/{repo}/releases/{release["id"]}',
           '-F', 'draft=false', '-f', 'make_latest=true')
    print(f'https://github.com/{repo}/releases/tag/{tag}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('assemble', 'publish'))
    parser.add_argument('--input', type=Path, default=build.ROOT / 'dist')
    parser.add_argument('--output', type=Path, default=build.ROOT / 'release')
    parser.add_argument('--version', required=True)
    parser.add_argument('--commit', required=True)
    args = parser.parse_args()
    if args.command == 'assemble':
        print(json.dumps(assemble(args.input, args.output, args.version, args.commit), indent=2))
    else:
        publish(args.output, args.version, args.commit)


if __name__ == '__main__':
    main()
