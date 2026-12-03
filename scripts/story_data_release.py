"""Decide whether a snapshot is new and verify the final Pages asset bundle."""

import argparse
import json
import os
from pathlib import Path
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SERVERS = {'zh_CN', 'en_US', 'ja_JP', 'ko_KR', 'zh_TW'}
VERSION_KEYS = ('appCommit', 'rawCommit', 'imageCommit', 'converterCommit')


def fetch_manifest(url, allow_missing):
    try:
        request = Request(url, headers={'User-Agent': 'ASTR snapshot sync', 'Cache-Control': 'no-cache'})
        with urlopen(request, timeout=20) as response:
            if response.status != 200:
                raise ValueError(f'Deployed manifest returned unexpected HTTP {response.status}')
            if response.headers.get_content_type() != 'application/json':
                if allow_missing and response.headers.get_content_type() == 'text/html':
                    return None  # Existing SPA without a data manifest.
                raise ValueError('Deployed manifest did not return JSON')
            data = json.load(response)
    except HTTPError as error:
        if allow_missing and error.code == 404:
            return None
        raise
    validate_manifest(data, 'deployed')
    return data


def validate_manifest(data, label):
    def nonempty(value):
        return isinstance(value, str) and bool(value.strip())

    def has_readable_paths(server):
        paths = server.get('readablePaths') if isinstance(server, dict) else None
        return isinstance(paths, list) and bool(paths) and all(nonempty(path) for path in paths)

    servers = data.get('servers') if isinstance(data, dict) else None
    if (not isinstance(servers, dict) or set(servers) != SERVERS
            or type(data.get('schemaVersion')) is not int or data['schemaVersion'] != 1
            or not all(nonempty(data.get(key)) for key in VERSION_KEYS)
            or not all(has_readable_paths(server) for server in servers.values())):
        raise ValueError(f'Unexpected {label} manifest schema')
    if 'bundle' in data:
        bundle = data['bundle']
        largest = bundle.get('largestFile') if isinstance(bundle, dict) else None
        if (not isinstance(largest, dict) or not nonempty(largest.get('path'))
                or any(character in largest['path'] for character in '\r\n')
                or not all(type(value) is int and value > 0 for value in
                           (bundle.get('fileCount'), bundle.get('totalBytes'), largest.get('bytes')))
                or largest['bytes'] > bundle['totalBytes']):
            raise ValueError(f'Unexpected {label} manifest bundle summary')


def reject_regressions(previous, current):
    if previous is None:
        return
    for server in sorted(SERVERS):
        old = set(previous['servers'][server]['readablePaths'])
        new = set(current['servers'][server]['readablePaths'])
        removed = sorted(old - new)
        if removed:
            raise ValueError(f'{server} removed {len(removed)} known readable paths: {removed[:10]}')


MANIFEST_PATH = 'data/manifest.json'
MIB = 1024**2


def bundle_summary(file_count, total_bytes, largest_path, largest_bytes):
    return {
        'fileCount': file_count, 'totalBytes': total_bytes,
        'largestFile': {'path': largest_path, 'bytes': largest_bytes},
    }


def summarize_bundle(root, manifest):
    files = {item.relative_to(root).as_posix(): item.stat().st_size
             for item in root.rglob('*') if item.is_file()}
    other_bytes = sum(size for path, size in files.items() if path != MANIFEST_PATH)
    largest = min(((path, size) for path, size in files.items() if path != MANIFEST_PATH),
                  key=lambda entry: (-entry[1], entry[0]), default=(MANIFEST_PATH, 0))
    # The manifest counts itself. Iterate from zero to stabilize the serialized
    # byte length even when the totals gain digits or the manifest becomes largest.
    manifest_size = 0
    while True:
        path, size = min((largest, (MANIFEST_PATH, manifest_size)), key=lambda entry: (-entry[1], entry[0]))
        bundle = bundle_summary(len(files), other_bytes + manifest_size, path, size)
        manifest['bundle'] = bundle
        body = (json.dumps(manifest, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
        if len(body) <= manifest_size:
            # A shorter path can shrink the JSON when the manifest overtakes
            # another file. Pad with JSON whitespace instead of oscillating.
            return bundle, body[:-1] + b' ' * (manifest_size - len(body)) + b'\n'
        manifest_size = len(body)


def describe_bundle(bundle):
    largest = bundle['largestFile']
    return (f"{bundle['fileCount']:,} files, {bundle['totalBytes']:,} bytes; "
            f"largest file: {largest['path']} ({largest['bytes']:,} bytes)")


def capacity_report(bundle):
    warnings, errors = [], []
    if bundle is None:
        return {'bundle': None, 'warnings': warnings, 'errors': errors}
    count, largest = bundle['fileCount'], bundle['largestFile']
    if count >= 16_000:
        warnings.append(f'Pages package has {count:,} files (warning: 16,000; limit: 20,000).')
    if largest['bytes'] >= 20 * MIB:
        warnings.append(f"Largest Pages file {largest['path']} has {largest['bytes']:,} bytes "
                        '(warning: 20 MiB; limit: 25 MiB).')
    if count > 20_000:
        errors.append(f'{count:,} files exceeds 20,000')
    if largest['bytes'] > 25 * MIB:
        errors.append(f"{largest['path']} ({largest['bytes']:,} bytes) exceeds 25 MiB")
    return {'bundle': bundle, 'warnings': warnings, 'errors': errors}


def summarize_step(label, report):
    bundle = report['bundle']
    if summary := os.getenv('GITHUB_STEP_SUMMARY'):
        with Path(summary).open('a', encoding='utf-8') as output:
            stats = describe_bundle(bundle) if bundle else 'bundle statistics unavailable (older manifest)'
            print(f'\n{label}: {stats}', file=output)
            for warning in report['warnings']:
                print(f'- Warning: {warning}', file=output)
            for error in report['errors']:
                print(f'- Limit exceeded: {error}', file=output)
    for warning in report['warnings']:
        # Escape GitHub workflow-command data (paths can also come from an online manifest).
        escaped = warning.replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A')
        print(f'::warning::{escaped}', file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--previous', type=Path, required=True)
    commands = parser.add_subparsers(dest='command', required=True)
    compare = commands.add_parser('compare')
    compare.add_argument('--url', required=True)
    first_publish = compare.add_mutually_exclusive_group()
    first_publish.add_argument('--allow-missing', action='store_true', help='Only for intentional preview bootstrap')
    first_publish.add_argument('--bootstrap-baseline-url', metavar='PREVIEW_MANIFEST_URL',
                               help='Use an existing preview manifest for a workflow-approved first production publish')
    for key in VERSION_KEYS:
        compare.add_argument('--' + key, required=True)
    check = commands.add_parser('check')
    check.add_argument('--root', type=Path, required=True)
    check.add_argument('--report', type=Path, help='Write a JSON capacity report outside the bundle')
    args = parser.parse_args()
    if args.command == 'compare':
        try:
            previous = fetch_manifest(args.url, args.allow_missing or bool(args.bootstrap_baseline_url))
            if args.bootstrap_baseline_url:
                if previous is not None:
                    raise ValueError('Production manifest already exists; bootstrap is not allowed')
                previous = fetch_manifest(args.bootstrap_baseline_url, allow_missing=False)
                mismatched = [key for key in VERSION_KEYS if previous[key] != getattr(args, key)]
                if mismatched:
                    raise ValueError('Preview baseline inputs differ: ' + ', '.join(mismatched)
                                     + '; refresh the preview and verify it before bootstrapping production')
        except (OSError, ValueError) as error:
            parser.exit(1, f'{error}\n')
        args.previous.write_text(json.dumps(previous), encoding='utf-8')
        unchanged = (not args.bootstrap_baseline_url and previous is not None
                     and all(previous[key] == getattr(args, key) for key in VERSION_KEYS))
        if unchanged:
            summarize_step('Online Pages package', capacity_report(previous.get('bundle')))
        print('skip' if unchanged else 'run')
        return
    if args.report and args.report.resolve().is_relative_to(args.root.resolve()):
        parser.error('--report must be outside --root so it does not change the published bundle')
    previous = json.loads(args.previous.read_text(encoding='utf-8'))
    manifest_path = args.root / MANIFEST_PATH
    current = json.loads(manifest_path.read_text(encoding='utf-8'))
    validate_manifest(current, 'local')
    if previous is not None:
        validate_manifest(previous, 'previous')
    reject_regressions(previous, current)
    bundle, manifest_bytes = summarize_bundle(args.root, current)
    report = capacity_report(bundle)
    if args.report:
        args.report.write_text(json.dumps(report) + '\n', encoding='utf-8')
    print(f'Pages package: {describe_bundle(bundle)}')
    summarize_step('Pages package', report)
    if report['errors']:
        parser.exit(1, 'Pages limits exceeded: ' + '; '.join(report['errors']) + '\n')
    forbidden = (b'r2.m31ns.top', b'050644zf/ArknightsStoryJson', b'Kengxxiao/ArknightsGameData')
    for item in args.root.rglob('*'):
        if item.is_file() and not item.relative_to(args.root).parts[0] == 'data' and item.suffix in {'.html', '.js', '.css'}:
            body = item.read_bytes().lower()
            for value in forbidden:
                if value.lower() in body:
                    raise ValueError(f'{item}: forbidden legacy source {value.decode()}')
    manifest_path.write_bytes(manifest_bytes)


if __name__ == '__main__':
    main()
