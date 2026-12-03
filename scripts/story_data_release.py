"""Decide whether a snapshot is new and verify the final Pages asset bundle."""

import argparse
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SERVERS = {'zh_CN', 'en_US', 'ja_JP', 'ko_KR', 'zh_TW'}
VERSION_KEYS = ('appCommit', 'rawCommit', 'imageCommit', 'converterCommit')


def fetch_manifest(url, allow_missing):
    try:
        request = Request(url, headers={'User-Agent': 'ASTR snapshot sync', 'Cache-Control': 'no-cache'})
        with urlopen(request, timeout=20) as response:
            if response.headers.get_content_type() != 'application/json':
                if allow_missing and response.headers.get_content_type() == 'text/html':
                    return None  # Existing preview SPA without a data manifest.
                raise ValueError('Deployed manifest did not return JSON')
            data = json.load(response)
    except HTTPError as error:
        if allow_missing and error.code == 404:
            return None
        raise
    if (data.get('schemaVersion') != 1 or set(data.get('servers', {})) != SERVERS
            or any(not isinstance(data.get(key), str) for key in VERSION_KEYS)):
        raise ValueError('Unexpected deployed manifest schema')
    return data


def reject_regressions(previous, current):
    if previous is None:
        return
    for server in sorted(SERVERS):
        old = set(previous['servers'][server]['readablePaths'])
        new = set(current['servers'][server]['readablePaths'])
        removed = sorted(old - new)
        if removed:
            raise ValueError(f'{server} removed {len(removed)} known readable paths: {removed[:10]}')


def asset_limits(root):
    files = [item for item in root.rglob('*') if item.is_file()]
    oversized = [str(item.relative_to(root)) for item in files if item.stat().st_size > 25 * 1024 ** 2]
    print(f'Pages package: {len(files)} files, {sum(item.stat().st_size for item in files):,} bytes')
    if len(files) > 20_000 or oversized:
        raise ValueError(f'Pages limits exceeded: {len(files)} files; oversized files: {oversized}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--previous', type=Path, required=True)
    commands = parser.add_subparsers(dest='command', required=True)
    compare = commands.add_parser('compare')
    compare.add_argument('--url', required=True)
    compare.add_argument('--allow-missing', action='store_true', help='Only for intentional preview bootstrap')
    for key in VERSION_KEYS:
        compare.add_argument('--' + key, required=True)
    check = commands.add_parser('check')
    check.add_argument('--root', type=Path, required=True)
    args = parser.parse_args()
    if args.command == 'compare':
        previous = fetch_manifest(args.url, args.allow_missing)
        args.previous.write_text(json.dumps(previous), encoding='utf-8')
        print('skip' if previous and all(previous[key] == getattr(args, key) for key in VERSION_KEYS) else 'run')
        return
    previous = json.loads(args.previous.read_text(encoding='utf-8'))
    current = json.loads((args.root / 'data/manifest.json').read_text(encoding='utf-8'))
    reject_regressions(previous, current)
    asset_limits(args.root)
    forbidden = (b'r2.m31ns.top', b'050644zf/ArknightsStoryJson', b'Kengxxiao/ArknightsGameData')
    for item in args.root.rglob('*'):
        if item.is_file() and not item.relative_to(args.root).parts[0] == 'data' and item.suffix in {'.html', '.js', '.css'}:
            body = item.read_bytes().lower()
            for value in forbidden:
                if value.lower() in body:
                    raise ValueError(f'{item}: forbidden legacy source {value.decode()}')


if __name__ == '__main__':
    main()
