"""Generate and validate ASTR's static data contract from raw game data."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tempfile

SERVERS = {'zh_CN': 'cn', 'en_US': 'en', 'ja_JP': 'jp', 'ko_KR': 'kr', 'zh_TW': 'tw'}
CORE_TABLES = ('story_review_table', 'chapter_table', 'stage_table')
FEATURE_TABLES = ('story_review_meta_table', 'roguelike_topic_table')
OPTIONAL_TABLES = ('roguelike_table',)  # Standalone legacy relic viewer.
INDICES = ('chardict', 'charinfo', 'storyinfo', 'wordcount', 'extrastory')


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8')


def git(path, *args):
    return subprocess.check_output(['git', '-C', str(path), *args], text=True).strip()


def converter_workspace(converter, raw, work):
    for name in ('jsonconvert.py', 'func.py'):
        shutil.copy2(converter / name, work / name)
    # The archived Rogue 1 index uses `Obt/Roguelike/RO1/...` while the
    # checked-out files use lowercase. Adapt only ExtraStory path lookup;
    # this also gives its exported paths the same canonical URL on Windows/Linux.
    helpers = work / 'func.py'
    source = helpers.read_text(encoding='utf-8')
    original = '        self.storyName = extrainfo[\'desc\']\n'
    replacement = original + '''        extrainfo = dict(extrainfo)
        for key, prefix in (('contentPath', ''), ('breifPath', '[uc]')):
            value = extrainfo.get(key)
            if value and (self.root_dir / f'gamedata/story/{prefix}{value.lower()}.txt').is_file():
                extrainfo[key] = value.lower()
'''
    if source.count(original) != 1:
        raise ValueError('Pinned converter ExtraStory compatibility patch no longer matches')
    helpers.write_text(source.replace(original, replacement), encoding='utf-8')
    raw_link = work / 'ArknightsGameData'
    if os.name == 'nt':
        # Directory junctions do not require Windows symlink privileges.
        subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(raw_link), str(raw)],
                       check=True, stdout=subprocess.DEVNULL)
    else:
        raw_link.symlink_to(raw, target_is_directory=True)
    seed = work / 'ArknightsStoryJson'
    write_json(seed / 'log.json', {})
    for server in SERVERS:
        for index, initial in [('storyinfo', {}), ('wordcount', {}), ('extrastory', {'extra': []})]:
            write_json(seed / server / f'{index}.json', initial)
    return seed


def story_path(value):
    if not isinstance(value, str) or any(part in {'', '.', '..'} for part in value.split('/')) or '\\' in value:
        raise ValueError(f'Invalid story path: {value!r}')
    return PurePosixPath(value)


def inspect_stories(server, catalog, extras, raw_story, published_story):
    """Validate story content and annotate pending catalog entries for the reader."""
    counts = {'catalog': 0, 'extras': 0, 'readable': 0, 'unavailable': []}
    errors = []
    sources = [('catalog', item, item.get('storyTxt'))
               for event in catalog.values() for item in event['infoUnlockDatas']]
    sources.extend(('extras', item, item.get('contentPath')) for item in extras.values())
    verified = set()
    readable_paths = set()
    for kind, item, name in sources:
        counts[kind] += 1
        if kind == 'catalog':
            item.pop('unavailable', None)
        empty_path = name is None or name == ''
        path = None if empty_path else story_path(name)
        if path is not None and kind == 'extras':
            canonical = path.as_posix().lower()
            if (raw_story / f'{canonical}.txt').is_file():
                path = PurePosixPath(canonical)
        has_raw = path is not None and (raw_story / f'{path}.txt').is_file()
        if not has_raw:
            can_enter = item.get('storyCanEnter')
            reason = 'empty upstream path' if empty_path else 'missing raw story'
            # bool is a subclass of int, but false is not the upstream numeric signal.
            if type(can_enter) in (int, float) and can_enter == 0:
                counts['unavailable'].append({'kind': kind, 'path': name or None,
                                              'reason': f'{reason} (storyCanEnter=0)'})
                if kind == 'catalog':
                    item['unavailable'] = True
            else:
                errors.append({'server': server, 'kind': kind, 'path': name or None, 'reason': reason})
            continue
        dst = published_story / f'{path}.json'
        error = {'server': server, 'kind': kind, 'path': name}
        if not dst.is_file():
            errors.append({**error, 'reason': 'missing converted story'})
            continue
        if path not in verified:
            try:
                data = read_json(dst)
            except (json.JSONDecodeError, UnicodeDecodeError):
                errors.append({**error, 'reason': 'invalid story JSON'})
                continue
            if (not isinstance(data, dict) or data.get('lang') != server
                    or not isinstance(data.get('storyName'), str)
                    or not isinstance(data.get('storyList'), list) or not data['storyList']
                    or not all(isinstance(line, dict) and isinstance(line.get('prop'), str)
                               and isinstance(line.get('attributes'), dict) for line in data['storyList'])):
                errors.append({**error, 'reason': 'invalid story schema'})
                continue
            verified.add(path)
        counts['readable'] += 1
        # The release gate compares these identifiers with the deployed manifest.
        readable_paths.add(name)
    counts['readablePaths'] = sorted(readable_paths)
    return counts, errors


def collect_server(server, raw, output, dest):
    excel = output / 'gamedata/excel'
    if not dest.exists():
        dest.mkdir(parents=True)
    for index in INDICES:
        target = output / f'{index}.json'
        if not isinstance(read_json(target), dict):
            raise ValueError(f'{server}/{index}.json is not an object')
        shutil.copy2(target, dest / target.name)
    table_dest = dest / 'gamedata/excel'
    table_dest.mkdir(parents=True)
    tables = {}
    for table in (*CORE_TABLES, *FEATURE_TABLES):
        value = read_json(excel / f'{table}.json')
        if not isinstance(value, dict) or not value:
            raise ValueError(f'{server}/{table} is not a nonempty object')
        if table == 'stage_table':
            value = {key: value[key] for key in ('storylines', 'storylineStorySets')}
        tables[table] = value

    story = output / 'gamedata/story'
    meta = tables['story_review_meta_table']
    extras = meta.get('actArchiveResData', {}).get('avgs', {})
    counts, errors = inspect_stories(server, tables['story_review_table'], extras, raw / 'gamedata/story', story)
    for table, value in tables.items():
        write_json(table_dest / f'{table}.json', value)
    for table in OPTIONAL_TABLES:
        source = excel / f'{table}.json'
        if source.is_file():
            write_json(table_dest / source.name, read_json(source))
    shutil.copytree(story, dest / 'gamedata/story')
    return counts, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('converter', 'raw', 'data-dir', 'report'):
        parser.add_argument(f'--{option}', type=Path, required=True)
    parser.add_argument('--image-sha', required=True)
    parser.add_argument('--app-sha', required=True)
    args = parser.parse_args()
    if args.data_dir.exists():
        parser.error('--data-dir must not exist; refuses to reuse a previous snapshot')
    raw, converter = args.raw.resolve(), args.converter.resolve()
    raw_sha, converter_sha = git(raw, 'rev-parse', 'HEAD'), git(converter, 'rev-parse', 'HEAD')
    timestamp = int(git(raw, 'show', '-s', '--format=%ct'))
    manifest = {
        'schemaVersion': 1, 'appCommit': args.app_sha, 'rawCommit': raw_sha,
        'converterCommit': converter_sha, 'imageCommit': args.image_sha,
        'generatedAt': datetime.now(timezone.utc).isoformat(), 'servers': {},
    }
    issues = []
    with tempfile.TemporaryDirectory(prefix='astr-convert-') as tmp:
        work = Path(tmp)
        seed = converter_workspace(converter, raw, work)
        subprocess.run([sys.executable, 'jsonconvert.py', '--offline', '--all', '-q'], cwd=work, check=True)
        for server, raw_server in SERVERS.items():
            counts, errors = collect_server(server, raw / raw_server, seed / server, args.data_dir / server)
            manifest['servers'][server] = counts
            issues.extend(errors)
            print(f'{server}: {counts["readable"]}/{counts["catalog"] + counts["extras"]} readable; '
                  f'{len(counts["unavailable"])} pending, {len(errors)} errors')
    write_json(args.report, {**manifest, 'errors': issues})
    if issues:
        parser.exit(1, f'{len(issues)} unresolved story errors; see {args.report}\n')
    write_json(args.data_dir / 'manifest.json', manifest)
    write_json(args.data_dir / 'log.json', {'latestCommitTime': timestamp, 'rawCommit': raw_sha})


if __name__ == '__main__':
    main()
