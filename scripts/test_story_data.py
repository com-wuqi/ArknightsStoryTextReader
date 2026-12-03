import json
from pathlib import Path
import tempfile
import unittest

from story_data import inspect_stories, story_path, write_json


class StoryValidationTests(unittest.TestCase):
    def test_path_traversal_is_rejected(self):
        for name in ('../hidden', '/absolute', 'foo//bar', 'foo\\bar', 'foo/./bar'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                story_path(name)

    def test_distinguishes_expected_and_unexpected_missing_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw, output = root / 'raw', root / 'output'
            raw.mkdir()
            (raw / 'exists.txt').write_text('story', encoding='utf-8')
            (raw / 'skipped.txt').write_text('story', encoding='utf-8')
            write_json(output / 'exists.json', {'lang': 'zh_CN', 'storyName': 'Title',
                                               'storyList': [{'prop': 'name', 'attributes': {}}]})
            catalog = {'event': {'infoUnlockDatas': [{'storyTxt': name} for name in
                       ('exists', 'placeholder', 'skipped', '', 'missing')]}}
            counts, errors = inspect_stories('zh_CN', catalog, {}, raw, output,
                                              {'placeholder': 'Upstream placeholder'})
            self.assertEqual(counts['readablePaths'], ['exists'])
            self.assertEqual(len(counts['unavailable']), 2)
            self.assertEqual([(item['path'], item['reason']) for item in errors],
                             [('skipped', 'missing converted story'), ('missing', 'missing raw story')])

    def test_rogue_extra_uses_lowercase_artifact_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw, output = root / 'raw', root / 'output'
            name = 'obt/roguelike/ro1/example'
            (raw / name).parent.mkdir(parents=True)
            (raw / f'{name}.txt').write_text('story', encoding='utf-8')
            write_json(output / f'{name}.json', {'lang': 'zh_CN', 'storyName': 'Example',
                                                  'storyList': [{'prop': 'name', 'attributes': {}}]})
            counts, errors = inspect_stories('zh_CN', {}, {'entry': {'contentPath': 'Obt/Roguelike/RO1/example'}},
                                              raw, output, {})
            self.assertEqual(errors, [])
            self.assertEqual(counts['readable'], 1)

    def test_seed_json_is_deterministic_and_unicode_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'data' / 'file.json'
            write_json(dest, {'title': '藏宝屋'})
            self.assertEqual(dest.read_text(encoding='utf-8'), '{"title":"藏宝屋"}\n')
            self.assertEqual(json.loads(dest.read_bytes())['title'], '藏宝屋')


if __name__ == '__main__':
    unittest.main()
