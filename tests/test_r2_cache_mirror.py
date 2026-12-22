import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

spec = importlib.util.spec_from_file_location(
    'r2_cache_mirror',
    Path(__file__).resolve().parents[1] / 'scripts/r2-cache-mirror.py',
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

# A real entry of the live cache: the 599-byte NAR of unit-systemd-localed.service
# in cache-testing-20261018.2, whose sha256 was computed from the downloaded file.
FILE_HASH = '0cnyr6krn33ymivs46c9a62sj5q5s4bp7vd8ibzq4zv3xlmmv44b'
FILE_SHA256 = '8b905d2bed637f82ff8aa8ed7317d10517a985518919a277ac7e0c9ba7c9de32'
RELEASE = 'https://github.com/aurora-silicon/nixos-aurora/releases/download/cache-testing-20261018.2'
NAME = '00g6x5iwc7lc6d4nq7h8kpdgl6fn85vl.narinfo'
SIG1 = 'aurora-nixos-1:gJdnzsegH2tA3aTWji/uuibVoKD/3mRg1cqGTBr6i9rfelbBVkcZcwnzt9Oaq+PN0PqM/CvThZWG9mvUsG3iAA=='
SIG2 = 'aurora-nixos-2:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=='
TEXT = (
    f'StorePath: /nix/store/00g6x5iwc7lc6d4nq7h8kpdgl6fn85vl-unit-systemd-localed.service\n'
    f'URL: {RELEASE}/{FILE_HASH}.nar.zst\nCompression: zstd\nFileHash: sha256:{FILE_HASH}\n'
    'FileSize: 599\nNarHash: sha256:0q08r59vmvsfpri47sw59517gqimgdqi0z24dfnw4m7xq7a46j1m\nNarSize: 1304\n'
    'References: 8w0qabyr98chcmr4y9hh6h6l26albldx-systemd-261.3\n'
    'Deriver: y4nl68azh5735sr4vysd8ldyvd70msf5-unit-systemd-localed.service.drv\n'
    f'Sig: {SIG1}\n'
)


class R2CacheMirrorTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.cache = self.root / 'cache'
        self.cache.mkdir()
        (self.cache / 'nix-cache-info').write_text('StoreDir: /nix/store\nWantMassQuery: 1\nPriority: 41\n')
        (self.cache / NAME).write_text(TEXT)

    def test_decodes_nix_base32_like_nix(self):
        self.assertEqual(module.nix32_decode(FILE_HASH).hex(), FILE_SHA256)
        with self.assertRaises(ValueError):
            module.nix32_decode('z' * 52)

    def test_rewrites_only_the_url_preserves_sigs_and_writes_manifest(self):
        (self.cache / NAME).write_text(TEXT + f'Sig: {SIG2}\n')
        result = module.plan(self.cache, self.root / 'out')
        written = (self.root / 'out/cache' / NAME).read_text()
        self.assertEqual(written, (TEXT + f'Sig: {SIG2}\n').replace(f'{RELEASE}/', 'nar/'))
        fields, sigs = module.parse(written)
        self.assertEqual(sigs, [SIG1, SIG2])
        self.assertEqual(fields['URL'], f'nar/{FILE_HASH}.nar.zst')
        self.assertEqual(result['nars'], [{
            'key': f'nar/{FILE_HASH}.nar.zst', 'name': f'{FILE_HASH}.nar.zst', 'size': 599, 'sha256': FILE_SHA256,
            'source': {'repository': 'aurora-silicon/nixos-aurora', 'tag': 'cache-testing-20261018.2'},
        }])
        self.assertEqual([item['key'] for item in result['metadata']], [NAME, 'nix-cache-info'])
        self.assertTrue(all('no-transform' in item['cache_control'] for item in result['metadata']))
        digest, _ = module.manifest_digest(self.root / 'out/plan.json', self.root / 'out/cache')
        self.assertEqual(result['manifest_sha256'], digest)

    def test_requires_at_least_one_sig_line(self):
        unsigned = '\n'.join(line for line in TEXT.splitlines() if not line.startswith('Sig: ')) + '\n'
        (self.cache / NAME).write_text(unsigned)
        with self.assertRaises(ValueError):
            module.plan(self.cache, self.root / 'unsigned')

    def test_shared_nar_is_copied_once(self):
        other = 'b' * 32 + '.narinfo'
        (self.cache / other).write_text(TEXT.replace('00g6x5iwc7lc6d4nq7h8kpdgl6fn85vl', 'b' * 32))
        result = module.plan(self.cache, self.root / 'out')
        self.assertEqual(len(result['nars']), 1)
        self.assertEqual(len(result['metadata']), 3)

    def test_refuses_foreign_or_mismatched_urls(self):
        cases = {
            'foreign host': TEXT.replace(RELEASE, 'https://example.org/cache-testing-20261018.2'),
            'other repository': TEXT.replace('aurora-silicon/nixos-aurora', 'aurora-silicon/fedora-aurora'),
            'name is not the FileHash': TEXT.replace(f'/{FILE_HASH}.nar.zst', '/' + 'a' * 52 + '.nar.zst'),
            'compression mismatch': TEXT.replace('Compression: zstd', 'Compression: xz'),
            'already relative': TEXT.replace(f'{RELEASE}/', 'nar/'),
        }
        for label, text in cases.items():
            with self.subTest(label):
                (self.cache / NAME).write_text(text)
                with self.assertRaises(ValueError):
                    module.plan(self.cache, self.root / label.replace(' ', '-'))

    def test_refuses_unsafe_names_and_an_existing_output(self):
        (self.cache / 'x.narinfo').write_text(TEXT)
        with self.assertRaises(ValueError):
            module.plan(self.cache, self.root / 'out')
        (self.cache / 'x.narinfo').unlink()
        module.plan(self.cache, self.root / 'again')
        with self.assertRaises(SystemExit):
            module.plan(self.cache, self.root / 'again')

    def test_upload_requires_credentials_and_validates_bucket_and_manifest(self):
        result = module.plan(self.cache, self.root / 'out')
        saved = {name: module.os.environ.pop(name, None)
                 for name in ('AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'R2_ACCOUNT_ID', 'R2_BUCKET', 'GH_TOKEN')}
        self.addCleanup(lambda: module.os.environ.update({k: v for k, v in saved.items() if v is not None}))
        with self.assertRaises(SystemExit):
            module.upload(self.root / 'out/plan.json', self.root / 'out/cache', self.root / 'work', 1)
        with self.assertRaises(SystemExit):
            module.upload(
                self.root / 'out/plan.json', self.root / 'out/cache', self.root / 'work', 1,
                expected_manifest_sha256='0' * 64,
            )
        # Tampering with plan.json fails manifest check even with original digest.
        (self.root / 'out/plan.json').write_text((self.root / 'out/plan.json').read_text() + '\n')
        with self.assertRaises(SystemExit):
            module.upload(
                self.root / 'out/plan.json', self.root / 'out/cache', self.root / 'work', 1,
                expected_manifest_sha256=result['manifest_sha256'],
            )
        with self.assertRaises(SystemExit):
            module.Bucket('a' * 32, '../bad-bucket', 'nixos-aurora/cache')
        with self.assertRaises(SystemExit):
            module.Bucket('a' * 32, 'aurora-pkgs', 'nixos-aurora/../escape')

    def test_validate_plan_rejects_tampered_plan_fields(self):
        module.plan(self.cache, self.root / 'out')
        base = json.loads((self.root / 'out/plan.json').read_text())
        tampered_repo = json.loads(json.dumps(base))
        tampered_repo['nars'][0]['source']['repository'] = 'evil/repo'
        with self.assertRaises(ValueError):
            module.validate_plan(tampered_repo, self.root / 'out/cache')

        tampered_tag = json.loads(json.dumps(base))
        tampered_tag['nars'][0]['source']['tag'] = '../bad'
        with self.assertRaises(ValueError):
            module.validate_plan(tampered_tag, self.root / 'out/cache')

        tampered_meta = json.loads(json.dumps(base))
        tampered_meta['metadata'][0]['key'] = '../escape.narinfo'
        with self.assertRaises(ValueError):
            module.validate_plan(tampered_meta, self.root / 'out/cache')

        reordered_meta = json.loads(json.dumps(base))
        reordered_meta['metadata'].reverse()
        with self.assertRaises(ValueError):
            module.validate_plan(reordered_meta, self.root / 'out/cache')

    def test_copy_nar_passes_gh_token_via_stdin_never_argv(self):
        module.plan(self.cache, self.root / 'out')
        entry = json.loads((self.root / 'out/plan.json').read_text())['nars'][0]
        payload = b'x' * 599
        entry['sha256'] = module.hashlib.sha256(payload).hexdigest()
        seen = {}

        def fake_run(cmd, **kwargs):
            seen['cmd'] = cmd
            seen['input'] = kwargs.get('input')
            out_idx = cmd.index('-o') + 1
            Path(cmd[out_idx]).write_bytes(payload)
            return subprocess.CompletedProcess(cmd, 0)

        fake_bucket = mock.Mock()
        with mock.patch.dict(module.os.environ, {'GH_TOKEN': 'ghs_secret_token_123'}):
            with mock.patch.object(module.subprocess, 'run', side_effect=fake_run):
                size = module.copy_nar(fake_bucket, entry, self.root)
        self.assertEqual(size, 599)
        self.assertNotIn('ghs_secret_token_123', ' '.join(seen['cmd']))
        self.assertIn('-K', seen['cmd'])
        self.assertEqual(seen['input'], 'header = "Authorization: Bearer ghs_secret_token_123"\n')
        fake_bucket.put.assert_called_once()

    def test_upload_verifies_existing_sha256_retries_and_puts_cache_info_last(self):
        result = module.plan(self.cache, self.root / 'out')
        put_order = []
        head_calls = []

        class FakeBucket:
            def __init__(self, account, bucket, prefix):
                self.prefix = prefix

            def key(self, name):
                return f'{self.prefix}/{name}'

            def existing(self):
                # Same size as planned entry, but head_sha256 returns a mismatch so it must be replaced.
                return {f'{self.prefix}/nar/{FILE_HASH}.nar.zst': (599, 'e')}

            def head_sha256(self, name):
                head_calls.append(name)
                return 599, '0' * 64

            def put(self, name, path, content_type, cache_control, sha256):
                put_order.append(name)

        def fake_copy(bucket, entry, work):
            bucket.put(entry['key'], Path('/dev/null'), 'application/x-nix-nar', module.IMMUTABLE, entry['sha256'])
            return entry['size']

        env = {
            'AWS_ACCESS_KEY_ID': 'k', 'AWS_SECRET_ACCESS_KEY': 's',
            'R2_ACCOUNT_ID': 'a' * 32, 'R2_BUCKET': 'aurora-pkgs', 'GH_TOKEN': 'tok',
        }
        with mock.patch.dict(module.os.environ, env):
            with mock.patch.object(module, 'Bucket', FakeBucket):
                with mock.patch.object(module, 'copy_nar', side_effect=fake_copy):
                    module.upload(
                        self.root / 'out/plan.json', self.root / 'out/cache', self.root / 'work', 2,
                        expected_manifest_sha256=result['manifest_sha256'],
                    )
        self.assertEqual(head_calls, [f'nar/{FILE_HASH}.nar.zst'])
        self.assertEqual(put_order, [f'nar/{FILE_HASH}.nar.zst', NAME, 'nix-cache-info'])

    def run_upload(self, present, heads=None, **options):
        """Upload the planned cache to a bucket holding `present`; return (head calls, copies and puts)."""
        calls, writes = [], []

        class FakeBucket:
            def __init__(self, account, bucket, prefix):
                self.prefix = prefix

            def key(self, name):
                return f'{self.prefix}/{name}'

            def existing(self):
                return {self.key(name): value for name, value in present.items()}

            def head_sha256(self, name):
                calls.append(name)
                return (heads or {}).get(name, (None, None))

            def put(self, name, path, content_type, cache_control, sha256):
                writes.append(name)

        def fake_copy(bucket, entry, work):
            writes.append(entry['key'])
            return entry['size']

        env = {
            'AWS_ACCESS_KEY_ID': 'k', 'AWS_SECRET_ACCESS_KEY': 's',
            'R2_ACCOUNT_ID': 'a' * 32, 'R2_BUCKET': 'aurora-pkgs', 'GH_TOKEN': 'tok',
        }
        with mock.patch.dict(module.os.environ, env), mock.patch.object(module, 'Bucket', FakeBucket), \
                mock.patch.object(module, 'copy_nar', side_effect=fake_copy):
            module.upload(self.root / 'out/plan.json', self.root / 'out/cache', self.root / 'work', 1, **options)
        return calls, writes

    def test_upload_skips_what_the_bucket_already_holds(self):
        module.plan(self.cache, self.root / 'out')
        nar = f'nar/{FILE_HASH}.nar.zst'
        content = (self.root / 'out/cache' / NAME).read_bytes()
        same = (len(content), module.hashlib.md5(content).hexdigest())
        good = {nar: (599, FILE_SHA256)}
        everything = [NAME, 'nix-cache-info']
        cases = {
            'nothing changed': ({NAME: same, nar: (599, 'e')}, {}, [], ['nix-cache-info']),
            'new narinfo, NAR verified by its metadata': ({nar: (599, 'e')}, {}, [nar], everything),
            'narinfo with other content': ({NAME: (same[0], '0' * 32), nar: (599, 'e')}, {}, [nar], everything),
            'narinfo with another size': ({NAME: (1, same[1]), nar: (599, 'e')}, {}, [nar], everything),
            'NAR gone': ({NAME: same}, {}, [], [nar, 'nix-cache-info']),
            'NAR with another size': ({NAME: same, nar: (598, 'e')}, {}, [], [nar, 'nix-cache-info']),
            'empty bucket': ({}, {}, [], [nar, *everything]),
            'verify all': ({NAME: same, nar: (599, 'e')}, {'verify_all': True}, [nar], everything),
        }
        for label, (present, options, heads, writes) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.run_upload(present, good, **options), (heads, writes))

    def test_bucket_pagination_and_retry(self):
        bucket = module.Bucket('a' * 32, 'aurora-pkgs', 'nixos-aurora/cache')
        pages = [
            subprocess.CalledProcessError(1, ['aws']),
            subprocess.CompletedProcess(['aws'], 0, stdout=json.dumps({
                'Contents': [{'Key': 'nixos-aurora/cache/a.narinfo', 'Size': 10, 'ETag': '"0a"'}],
                'IsTruncated': True,
                'NextContinuationToken': 'tok2',
            })),
            subprocess.CompletedProcess(['aws'], 0, stdout=json.dumps({
                'Contents': [{'Key': 'nixos-aurora/cache/nar/b', 'Size': 20, 'ETag': '"0b"'}],
                'IsTruncated': False,
            })),
        ]
        with mock.patch.object(module.time, 'sleep'):
            with mock.patch.object(module.subprocess, 'run', side_effect=pages):
                found = bucket.existing()
        self.assertEqual(found, {
            'nixos-aurora/cache/a.narinfo': (10, '0a'), 'nixos-aurora/cache/nar/b': (20, '0b')})

    def test_publish_cache_inherits_secrets_for_deploy_cache_r2_mirror(self):
        workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/publish-cache.yml').read_text()
        self.assertIn('uses: ./.github/workflows/deploy-cache.yml\n    secrets: inherit\n', workflow)

    def test_plan_normalizes_bare_nix_cache_info_with_priority_50(self):
        (self.cache / 'nix-cache-info').write_text('StoreDir: /nix/store\n')
        module.plan(self.cache, self.root / 'out-norm')
        self.assertEqual(
            (self.root / 'out-norm/cache/nix-cache-info').read_text(),
            'StoreDir: /nix/store\nWantMassQuery: 1\nPriority: 50\n',
        )

    def test_plan_rejects_nix_cache_info_without_store_dir(self):
        (self.cache / 'nix-cache-info').write_text('Priority: 50\n')
        with self.assertRaisesRegex(ValueError, 'StoreDir: /nix/store'):
            module.plan(self.cache, self.root / 'out-bad')


if __name__ == '__main__':
    unittest.main()
