import tempfile
from pathlib import Path
import unittest

from story_data_release import SERVERS, asset_limits, reject_regressions


def snapshot(paths):
    return {'servers': {server: {'readablePaths': paths} for server in SERVERS}}


class ReleaseGateTests(unittest.TestCase):
    def test_keeps_previous_on_removal(self):
        reject_regressions(snapshot(['a']), snapshot(['a', 'b']))
        with self.assertRaisesRegex(ValueError, 'removed 1 known readable'):
            reject_regressions(snapshot(['a', 'b']), snapshot(['b']))

    def test_asset_size_limit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with (root / 'large.json').open('wb') as f:
                f.truncate(25 * 1024**2)
            asset_limits(root)
            with (root / 'large.json').open('ab') as f:
                f.write(b'x')
            with self.assertRaisesRegex(ValueError, 'large.json'):
                asset_limits(root)


if __name__ == '__main__':
    unittest.main()
