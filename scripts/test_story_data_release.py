from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
import unittest

from story_data_release import SERVERS, VERSION_KEYS


def snapshot(paths):
    return {'schemaVersion': 1, **{key: key for key in VERSION_KEYS},
            'servers': {server: {'readablePaths': paths} for server in SERVERS}}


def manifest_response(value):
    return 200, 'application/json', json.dumps(value).encode('utf-8')


SCRIPT = Path(__file__).with_name('story_data_release.py')
MIB = 1024**2


class ReleaseCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.previous = self.temp / 'previous.json'
        self.previous.write_text('null', encoding='utf-8')
        self.summary = self.temp / 'summary.md'
        self.report = self.temp / 'capacity.json'
        self.root = self.temp / 'dist'
        self.manifest = self.root / 'data/manifest.json'
        self.manifest.parent.mkdir(parents=True)
        self.manifest.write_text(json.dumps(snapshot(['故事'])), encoding='utf-8')

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), '--previous', str(self.previous), *map(str, args)],
            env={**os.environ, 'GITHUB_STEP_SUMMARY': str(self.summary), 'PYTHONUTF8': '1'},
            capture_output=True, encoding='utf-8', check=False,
        )

    def check(self):
        return self.run_cli('check', '--root', self.root, '--report', self.report)

    def test_manifest_accounts_for_its_final_utf8_size_when_it_is_largest(self):
        (self.root / 'index.html').write_bytes(b'1234')
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        manifest_bytes = self.manifest.read_bytes()
        bundle = json.loads(manifest_bytes)['bundle']
        self.assertEqual(bundle, {
            'fileCount': 2,
            'totalBytes': len(manifest_bytes) + 4,
            'largestFile': {'path': 'data/manifest.json', 'bytes': len(manifest_bytes)},
        })
        report = json.loads(self.report.read_text(encoding='utf-8'))
        self.assertEqual(report, {'bundle': bundle, 'warnings': [], 'errors': []})
        self.assertIn('data/manifest.json', self.summary.read_text(encoding='utf-8'))
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.manifest.read_bytes(), manifest_bytes)


    def test_file_size_warns_at_20_mib_and_rejects_only_above_25_mib(self):
        largest = self.root / 'large.bin'
        for size, warns, rejects in [(20 * MIB - 1, False, False), (20 * MIB, True, False),
                                     (25 * MIB, True, False), (25 * MIB + 1, True, True)]:
            with self.subTest(size=size):
                with largest.open('wb') as file:
                    file.truncate(size)
                result = self.check()
                self.assertEqual(result.returncode != 0, rejects, result.stderr)
                self.assertEqual('::warning::' in result.stderr, warns, result.stderr)
                report = json.loads(self.report.read_text(encoding='utf-8'))
                self.assertEqual(bool(report['warnings']), warns)
                self.assertEqual(bool(report['errors']), rejects)
                self.assertEqual(report['bundle']['largestFile'], {'path': 'large.bin', 'bytes': size})
                if not rejects:
                    self.assertEqual(report['bundle']['totalBytes'], size + self.manifest.stat().st_size)

    def test_file_count_warns_at_16000_and_rejects_only_above_20000(self):
        # The manifest itself is one of the counted files.
        count = 1
        for limit, warns, rejects in [(15_999, False, False), (16_000, True, False),
                                      (20_000, True, False), (20_001, True, True)]:
            with self.subTest(file_count=limit):
                for index in range(count, limit):
                    (self.root / f'{index}.bin').touch()
                count = limit
                result = self.check()
                self.assertEqual(result.returncode != 0, rejects, result.stderr)
                self.assertEqual('::warning::' in result.stderr, warns, result.stderr)
                report = json.loads(self.report.read_text(encoding='utf-8'))
                self.assertEqual(report['bundle']['fileCount'], limit)
                self.assertEqual(bool(report['warnings']), warns)
                self.assertEqual(bool(report['errors']), rejects)


    def test_bootstrap_forces_run_and_preserves_preview_regression_baseline(self):
        online = snapshot(['故事', 'known-preview-story'])
        responses = {'/preview': manifest_response(online)}
        url = self.serve(responses)
        for status in (404, 200):
            with self.subTest(status=status):
                responses['/production'] = (status, 'text/html', b'<html>Story reader</html>')
                result = self.compare(url + '/production', '--bootstrap-baseline-url', url + '/preview')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, 'run\n')
                self.assertEqual(json.loads(self.previous.read_text(encoding='utf-8')), online)
                checked = self.check()
                self.assertNotEqual(checked.returncode, 0)
                self.assertIn('removed 1 known readable', checked.stderr)

    def test_bootstrap_rejects_existing_production_or_unusable_preview(self):
        online = snapshot(['known-preview-story'])
        missing = (404, 'text/html', b'not found')
        responses = {}
        url = self.serve(responses)
        for production, preview, message in [
            (manifest_response(online), missing, 'Production manifest already exists'),
            ((500, 'text/html', b'unavailable'), manifest_response(online), 'HTTP Error 500'),
            ((201, 'text/html', b'unexpected'), manifest_response(online), 'unexpected HTTP 201'),
            ((200, 'text/plain', b'unexpected'), manifest_response(online), 'did not return JSON'),
            ((200, 'application/json', b'{'), manifest_response(online), 'Expecting property name'),
            (missing, missing, 'HTTP Error 404'),
            (missing, (200, 'text/html', b'<html>'), 'did not return JSON'),
            (missing, manifest_response(snapshot([])), 'Unexpected deployed manifest schema'),
            (missing, manifest_response({**online, 'rawCommit': 'old'}), 'refresh the preview'),
        ]:
            with self.subTest(message=message):
                responses.update({'/production': production, '/preview': preview})
                result = self.compare(url + '/production', '--bootstrap-baseline-url', url + '/preview')
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertEqual(result.stdout, '')
                self.assertEqual(self.previous.read_text(encoding='utf-8'), 'null')

    def test_first_preview_may_be_missing_but_normal_compare_is_strict(self):
        responses = {'/deployment': (404, 'text/plain', b'not found')}
        url = self.serve(responses) + '/deployment'
        result = self.compare(url)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        result = self.compare(url, '--allow-missing')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'run\n')
        self.assertEqual(self.previous.read_text(encoding='utf-8'), 'null')

    def test_skip_uses_online_capacity_and_keeps_stdout_machine_readable(self):
        online = {**snapshot(['故事']), 'bundle': {
            'fileCount': 16_000, 'totalBytes': 22_000_000,
            'largestFile': {'path': 'images/large.png', 'bytes': 20 * MIB},
        }}
        responses = {'/deployment': manifest_response(online)}
        url = self.serve(responses) + '/deployment'
        result = self.compare(url)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'skip\n')
        self.assertEqual(result.stderr.count('::warning::'), 2)
        summary = self.summary.read_text(encoding='utf-8')
        for detail in ('16,000 files', '22,000,000 bytes', 'images/large.png', '20,971,520 bytes'):
            self.assertIn(detail, summary)
        self.assertEqual(json.loads(self.previous.read_text(encoding='utf-8')), online)

    def test_skip_accepts_older_manifest_without_capacity(self):
        url = self.serve({'/deployment': manifest_response(snapshot(['故事']))}) + '/deployment'
        result = self.compare(url)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'skip\n')
        self.assertEqual(result.stderr, '')
        self.assertIn('bundle statistics unavailable', self.summary.read_text(encoding='utf-8'))

    def serve(self, responses):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                status, kind, body = responses[self.path]
                self.send_response(status)
                self.send_header('Content-Type', kind)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return f'http://127.0.0.1:{server.server_port}'

    def compare(self, url, *args):
        inputs = [value for key in VERSION_KEYS for value in (f'--{key}', key)]
        return self.run_cli('compare', '--url', url, *inputs, *args)


if __name__ == '__main__':
    unittest.main()
