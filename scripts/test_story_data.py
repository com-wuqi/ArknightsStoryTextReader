import json
from pathlib import Path
import tempfile
import unittest

from story_data import (
    CORE_TABLES, FEATURE_TABLES, INDICES, collect_server, inspect_stories, read_json, story_path, write_json,
)


VALID_STORY = {'lang': 'zh_CN', 'storyName': 'Title', 'storyList': [{'prop': 'name', 'attributes': {}}]}


def catalog_entries(*stories):
    return {'event': {'infoUnlockDatas': list(stories)}}


class StoryValidationTests(unittest.TestCase):
    def test_path_traversal_is_rejected(self):
        for name in ('../hidden', '/absolute', 'foo//bar', 'foo\\bar', 'foo/./bar'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                story_path(name)

    def test_missing_raw_requires_exact_numeric_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pending = [{'storyTxt': 'pending', 'storyCanEnter': 0}, {'storyTxt': 'decimal', 'storyCanEnter': 0.0}]
            invalid = [{'storyTxt': f'missing-{i}', 'storyCanEnter': value}
                       for i, value in enumerate((False, True, '0', 1, 0.01, None))]
            invalid.append({'storyTxt': 'unset', 'unavailable': True})
            catalog = catalog_entries(*pending, *invalid)

            counts, errors = inspect_stories('zh_CN', catalog, {}, root / 'raw', root / 'output')

            self.assertEqual(counts['readablePaths'], [])
            self.assertEqual([story['path'] for story in counts['unavailable']], ['pending', 'decimal'])
            self.assertEqual([(story['path'], story['reason']) for story in errors],
                             [(story['storyTxt'], 'missing raw story') for story in invalid])
            self.assertTrue(all(story.get('unavailable') is True for story in pending))
            self.assertTrue(all('unavailable' not in story for story in invalid))

    def test_empty_paths_require_explicit_signal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pending, missing = {'storyTxt': '', 'storyCanEnter': 0}, {}
            extras = {'entry': {'contentPath': ''}}
            counts, errors = inspect_stories('zh_CN', catalog_entries(pending, missing), extras,
                                             root / 'raw', root / 'output')
            self.assertTrue(pending['unavailable'])
            self.assertNotIn('unavailable', missing)
            self.assertEqual(counts['unavailable'], [
                {'kind': 'catalog', 'path': None, 'reason': 'empty upstream path (storyCanEnter=0)'}])
            self.assertEqual([(story['kind'], story['path'], story['reason']) for story in errors],
                             [('catalog', None, 'empty upstream path'), ('extras', None, 'empty upstream path')])

    def test_present_raw_requires_valid_conversion_even_with_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw, output = root / 'raw', root / 'output'
            raw.mkdir()
            expected_errors = {'missing-json': 'missing converted story', 'malformed': 'invalid story JSON',
                               'non-object': 'invalid story schema', 'wrong-lang': 'invalid story schema',
                               'empty-story': 'invalid story schema', 'bad-line': 'invalid story schema'}
            entries = [{'storyTxt': name, 'storyCanEnter': 0, 'unavailable': True}
                       for name in ('readable-zero', *expected_errors)]
            for entry in entries:
                (raw / f'{entry["storyTxt"]}.txt').write_text('story', encoding='utf-8')
            write_json(output / 'readable-zero.json', VALID_STORY)
            write_json(output / 'non-object.json', [])
            write_json(output / 'wrong-lang.json', {**VALID_STORY, 'lang': 'en_US'})
            write_json(output / 'empty-story.json', {**VALID_STORY, 'storyList': []})
            write_json(output / 'bad-line.json', {**VALID_STORY, 'storyList': [{'prop': 'name'}]})
            (output / 'malformed.json').write_text('{', encoding='utf-8')

            counts, errors = inspect_stories('zh_CN', catalog_entries(*entries), {}, raw, output)

            self.assertEqual(counts['readablePaths'], ['readable-zero'])
            self.assertEqual(counts['unavailable'], [])
            self.assertEqual({story['path']: story['reason'] for story in errors}, expected_errors)
            self.assertTrue(all('unavailable' not in entry for entry in entries))

    def test_collect_server_writes_reader_availability_from_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw, output, dest = root / 'raw', root / 'output', root / 'dest'
            raw_story = raw / 'gamedata/story'
            raw_story.mkdir(parents=True)
            (raw_story / 'readable.txt').write_text('story', encoding='utf-8')
            write_json(output / 'gamedata/story/readable.json', VALID_STORY)
            for index in INDICES:
                write_json(output / f'{index}.json', {})
            excel = output / 'gamedata/excel'
            for name in (*CORE_TABLES, *FEATURE_TABLES):
                write_json(excel / f'{name}.json', {'storylines': {}, 'storylineStorySets': {}})
            catalog = catalog_entries({'storyTxt': 'readable', 'storyCanEnter': 0},
                                      {'storyTxt': 'pending', 'storyCanEnter': 0})
            write_json(excel / 'story_review_table.json', catalog)

            counts, errors = collect_server('zh_CN', raw, output, dest)
            published = read_json(dest / 'gamedata/excel/story_review_table.json')

            self.assertEqual(errors, [])
            self.assertEqual(counts['readablePaths'], ['readable'])
            self.assertEqual(published, catalog_entries({'storyTxt': 'readable', 'storyCanEnter': 0},
                                                       {'storyTxt': 'pending', 'storyCanEnter': 0, 'unavailable': True}))

    def test_rogue_extra_uses_lowercase_artifact_but_preserves_manifest_identifier(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw, output = root / 'raw', root / 'output'
            name = 'Obt/Roguelike/RO1/example'
            artifact = name.lower()
            (raw / artifact).parent.mkdir(parents=True)
            (raw / f'{artifact}.txt').write_text('story', encoding='utf-8')
            write_json(output / f'{artifact}.json', VALID_STORY)
            counts, errors = inspect_stories('zh_CN', {}, {'entry': {'contentPath': name}}, raw, output)
            self.assertEqual(errors, [])
            self.assertEqual(counts['readable'], 1)
            self.assertEqual(counts['readablePaths'], [name])

    def test_seed_json_is_deterministic_and_unicode_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'data' / 'file.json'
            write_json(dest, {'title': '藏宝屋'})
            self.assertEqual(dest.read_text(encoding='utf-8'), '{"title":"藏宝屋"}\n')
            self.assertEqual(json.loads(dest.read_bytes())['title'], '藏宝屋')


if __name__ == '__main__':
    unittest.main()
