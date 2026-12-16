import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import call, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('served', ROOT / 'scripts/verify-served-cache.py')
served = importlib.util.module_from_spec(spec)
spec.loader.exec_module(served)


class ServedCacheTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.site, self.mirror = root / 'site', root / 'mirror'
        self.info = 'a' * 32 + '.narinfo'
        self.outputs = root / 'list'
        self.outputs.write_text(self.info + '\n')
        for directory in (self.site, self.mirror):
            (directory / 'cache').mkdir(parents=True)
            (directory / 'cache/nix-cache-info').write_bytes(b'cache')
            (directory / 'cache' / self.info).write_text(directory.name)
        (self.site / 'channels.json').write_bytes(b'new')
        (self.site / 'cache.pub').write_bytes(b'key')
        self.plan = served.plan(self.site, self.mirror, self.outputs)

    def read(self, url):
        path = url.removeprefix(served.PAGES + '/').split('?')[0]
        return (self.site / path).read_bytes()

    def test_both_urls_and_distinct_mirror_bytes(self):
        name = 'cache/' + self.info
        self.assertNotEqual(self.plan['pages'][name], self.plan['mirror'][name])
        with patch.object(served, 'fetch', side_effect=self.read) as fetch:
            served.verify(served.PAGES, self.plan['pages'], delays=(0,))
        self.assertEqual(fetch.call_count, 8)
        for path in self.plan['pages']:
            url = served.PAGES + '/' + path
            fetch.assert_any_call(url)
            self.assertTrue(any(c.args[0].startswith(url + '?verify=') for c in fetch.call_args_list))

    def test_matching_cache_buster_cannot_mask_stale_public_url(self):
        for path in ('channels.json', 'cache/' + self.info):
            def stale(url):
                return b'old' if url.endswith('/' + path) else self.read(url)
            with self.subTest(path=path), patch.object(served, 'fetch', side_effect=stale):
                with self.assertRaisesRegex(SystemExit, 'does not match'):
                    served.verify(served.PAGES, self.plan['pages'], delays=(0, 0))

    def test_normal_get_uses_client_cache_policy(self):
        with patch.object(subprocess, 'check_output') as curl:
            served.fetch(served.PAGES + '/channels.json')
            self.assertNotIn('-H', curl.call_args.args[0])
            served.fetch(served.PAGES + '/channels.json?verify=1')
            self.assertIn('Cache-Control: no-cache', curl.call_args.args[0])

    def test_retry_only_missing_index(self):
        missing = [True]

        def fetch(url):
            if self.info in url and missing:
                missing.pop()
                raise subprocess.TimeoutExpired('curl', 15)
            return self.read(url)

        with patch.object(served, 'fetch', side_effect=fetch) as get:
            served.verify(served.PAGES, self.plan['pages'], delays=(0, 0))
        self.assertEqual(get.call_count, 9)

    def test_bad_output_list_stops_assembly(self):
        for names in ('', '../channels.json', 'x.narinfo'):
            self.outputs.write_text(names)
            with self.assertRaises(ValueError):
                served.plan(self.site, self.mirror, self.outputs)

    def test_client_mirror_is_required_even_without_an_upload(self):
        with patch('sys.argv', ['verify-served-cache.py', 'verify']), \
                patch.object(Path, 'read_text', return_value=json.dumps(self.plan)), \
                patch.object(served, 'verify') as check:
            served.main()
        self.assertEqual(check.call_args_list, [
            call(served.PAGES, self.plan['pages']),
            call(served.MIRROR, self.plan['mirror']),
        ])
        for module in ('aurora.nix', 'hardware.nix'):
            self.assertIn(served.MIRROR + '/cache', (ROOT / 'modules' / module).read_text())

    def test_record_requires_successful_public_verification(self):
        text = (ROOT / '.github/workflows/deploy-cache.yml').read_text()
        self.assertIn('verify-live:\n    needs: [deploy, mirror-r2]', text)
        self.assertIn('record:\n    needs: verify-live', text)
        self.assertIn("needs.verify-live.result == 'success'", text)
        self.assertIn('scripts/verify-served-cache.py verify', text)
