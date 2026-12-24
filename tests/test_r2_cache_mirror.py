import collections
import concurrent.futures
import datetime
import hashlib
import http.client
import http.server
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest import mock
from urllib.parse import parse_qs, unquote, urlsplit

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
PREFIX = 'nixos-aurora/cache'
ENVIRONMENT = {
    'AWS_ACCESS_KEY_ID': 'test-access', 'AWS_SECRET_ACCESS_KEY': 'test-secret',
    'R2_ACCOUNT_ID': 'a' * 32, 'R2_BUCKET': 'aurora-pkgs', 'R2_PREFIX': PREFIX, 'GH_TOKEN': 'test-token',
}


def nix32(digest):
    number = int.from_bytes(digest, 'little')
    return ''.join(module.NIX32[number >> 5 * n & 31] for n in reversed(range(52)))


class FakeR2(http.server.ThreadingHTTPServer):
    """An in-memory bucket that lists one object per page."""

    daemon_threads = True

    def __init__(self):
        super().__init__(('127.0.0.1', 0), FakeR2Handler)
        self.lock = threading.Lock()
        self.objects = {}        # key -> (body, headers)
        self.requests = []       # (method, key)
        self.connections = 0
        self.failures = collections.defaultdict(list)  # (method, key) -> statuses to answer first; None hangs up


class FakeR2Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        with self.server.lock:
            self.server.connections += 1

    def reply(self, status, body=b'', headers=None):
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        if 'content-length' not in (headers or {}):
            self.send_header('content-length', str(len(body)))
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def answer(self):
        body = self.rfile.read(int(self.headers.get('content-length', 0)))
        url = urlsplit(self.path)
        key = unquote(url.path).removeprefix('/aurora-pkgs').removeprefix('/')
        server = self.server
        with server.lock:
            server.requests.append((self.command, key))
            failures = server.failures[self.command, key]
            failure = failures.pop(0) if failures else False
        if failure is None:
            self.close_connection = True
            return
        if failure:
            self.reply(failure, b'<Error><Code>SlowDown</Code><Message>Try later</Message>'
                                b'<StringToSign>echoed request</StringToSign></Error>')
        elif self.headers['x-amz-content-sha256'] != hashlib.sha256(body).hexdigest():
            self.reply(400, b'<Error><Code>XAmzContentSHA256Mismatch</Code></Error>')
        elif self.command == 'PUT':
            with server.lock:
                server.objects[key] = body, {
                    name: self.headers[name] for name in ('content-type', 'cache-control', 'x-amz-meta-sha256')}
            self.reply(200)
        elif self.command == 'HEAD':
            stored = server.objects.get(key)
            if stored is None:
                self.reply(404)
            else:
                self.reply(200, headers={**stored[1], 'content-length': str(len(stored[0]))})
        else:
            query = parse_qs(url.query)
            keys = sorted(name for name in server.objects if name.startswith(query['prefix'][0]))
            # Opaque tokens hold characters that must be escaped in the query and its signature.
            start = int(query.get('continuation-token', ['0+/='])[0].removesuffix('+/='))
            contents = ''.join(
                f'<Contents><Key>{name}</Key><Size>{len(server.objects[name][0])}</Size>'
                f'<ETag>&quot;{hashlib.md5(server.objects[name][0]).hexdigest()}&quot;</ETag></Contents>'
                for name in keys[start:start + 1])
            more = start + 1 < len(keys)
            following = f'<NextContinuationToken>{start + 1}+/=</NextContinuationToken>' if more else ''
            self.reply(200, ('<?xml version="1.0" encoding="UTF-8"?>'
                             '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                             f'<IsTruncated>{str(more).lower()}</IsTruncated>{contents}{following}'
                             '</ListBucketResult>').encode())

    do_GET = do_HEAD = do_PUT = answer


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

    def test_command_line_passes_every_upload_option(self):
        command = ['r2-cache-mirror.py', 'upload', '--plan', 'p', '--cache', 'c', '--work', 'w', '--jobs', '3']
        cases = {
            'normal': ([], (3, None, False, 64)),
            'full check': (['--verify-all'], (3, None, True, 64)),
            'all': (['--verify-all', '--request-jobs', '9', '--manifest-sha256', 'f'], (3, 'f', True, 9)),
        }
        for label, (options, expected) in cases.items():
            with self.subTest(label), mock.patch.object(module.sys, 'argv', command + options), \
                    mock.patch.object(module, 'upload', autospec=True) as upload:
                module.main()
                upload.assert_called_once_with(Path('p'), Path('c'), Path('w'), *expected)

    def test_only_the_manual_workflow_runs_the_full_check(self):
        workflows = Path(__file__).resolve().parents[1] / '.github/workflows'
        for name, full in {'mirror-cache-r2.yml': True, 'deploy-cache.yml': False}.items():
            with self.subTest(name):
                text = (workflows / name).read_text().replace('\\\n', ' ')
                uploads = [line for line in text.splitlines() if 'r2-cache-mirror.py upload ' in line]
                self.assertEqual(['--verify-all' in line.split() for line in uploads], [full])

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


class SignatureTests(unittest.TestCase):
    def test_matches_the_examples_in_the_s3_documentation(self):
        # https://docs.aws.amazon.com/AmazonS3/latest/API/sig-v4-header-based-auth.html
        def signature(method, path, query, headers, payload=b''):
            signed = module.sign(
                method, 'examplebucket.s3.amazonaws.com', path, query, headers, hashlib.sha256(payload).hexdigest(),
                ('AKIAIOSFODNN7EXAMPLE', 'wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY'), 'us-east-1',
                datetime.datetime(2013, 5, 24, tzinfo=datetime.timezone.utc))
            return signed['authorization']

        self.assertEqual(
            signature('GET', '/test.txt', '', {'range': 'bytes=0-9'}),
            'AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request,'
            'SignedHeaders=host;range;x-amz-content-sha256;x-amz-date,'
            'Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41')
        self.assertTrue(signature(
            'PUT', '/test%24file.text', '',
            {'date': 'Fri, 24 May 2013 00:00:00 GMT', 'x-amz-storage-class': 'REDUCED_REDUNDANCY'},
            b'Welcome to Amazon S3.',
        ).endswith('Signature=98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd'))
        self.assertTrue(signature('GET', '/', 'max-keys=2&prefix=J', {}).endswith(
            'Signature=34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7'))


class BucketTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.body = self.root / 'body'
        self.body.write_bytes(b'narinfo')
        self.sha256 = hashlib.sha256(b'narinfo').hexdigest()

        self.r2 = FakeR2()
        self.addCleanup(self.r2.server_close)
        self.addCleanup(self.r2.shutdown)
        threading.Thread(target=self.r2.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True).start()
        sleep = mock.patch.object(module.time, 'sleep')
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)
        environment = mock.patch.dict(module.os.environ, ENVIRONMENT)
        environment.start()
        self.addCleanup(environment.stop)
        connect = mock.patch.object(module.Bucket, 'connect', self.connect)
        connect.start()
        self.addCleanup(connect.stop)
        self.opened = []
        self.addCleanup(lambda: [connection.close() for connection in self.opened])
        self.bucket = module.Bucket('a' * 32, 'aurora-pkgs', PREFIX)

    def connect(self, *_):
        connection = http.client.HTTPConnection(*self.r2.server_address, timeout=10)
        self.opened.append(connection)
        return connection

    def put(self, name='x'):
        self.bucket.put(name, self.body, 'text/plain', 'no-store', self.sha256)

    def store(self, name, body, sha256=None):
        self.r2.objects[f'{PREFIX}/{name}'] = body, {
            'x-amz-meta-sha256': sha256 or hashlib.sha256(body).hexdigest()}

    def test_lists_size_and_etag_on_every_page_after_a_retry(self):
        for name in ('a.narinfo', 'nar/b', 'nix-cache-info'):
            self.store(name, name.encode())
        self.r2.objects[f'{PREFIX}-other/nar/x'] = b'outside the prefix', {}
        self.r2.failures['GET', ''] = [503]
        # Without the MD5 every narinfo would look changed and be uploaded again.
        self.assertEqual(self.bucket.existing(), {
            f'{PREFIX}/{name}': (len(name), hashlib.md5(name.encode()).hexdigest())
            for name in ('a.narinfo', 'nar/b', 'nix-cache-info')})
        self.assertEqual(self.r2.requests, [('GET', '')] * 4)
        self.sleep.assert_called_once()

    def test_refuses_a_listing_that_is_not_one(self):
        # Reading it as an empty bucket would copy the whole cache again.
        with mock.patch.object(self.bucket, '_request', return_value=({}, b'<html/>')):
            with self.assertRaisesRegex(module.S3Error, 'html'):
                self.bucket.existing()

    def test_head_reads_size_and_sha256(self):
        self.store('nar/a', b'12345', 'f' * 64)
        self.assertEqual(self.bucket.head_sha256('nar/a'), (5, 'f' * 64))

    def test_head_of_an_unreadable_object_asks_for_a_new_copy(self):
        self.assertEqual(self.bucket.head_sha256('nar/gone'), (None, None))
        self.assertEqual(len(self.r2.requests), 1)
        self.sleep.assert_not_called()
        self.store('nar/a', b'12345')
        self.r2.failures['HEAD', f'{PREFIX}/nar/a'] = [500] * module.S3_RETRIES
        self.assertEqual(self.bucket.head_sha256('nar/a'), (None, None))
        self.assertEqual(len(self.r2.requests), 1 + module.S3_RETRIES)

    def test_put_sends_the_whole_file_and_its_headers_again_after_a_failure(self):
        self.r2.failures['PUT', f'{PREFIX}/x'] = [503, 429]
        self.put()
        self.assertEqual(self.r2.objects[f'{PREFIX}/x'], (b'narinfo', {
            'content-type': 'text/plain', 'cache-control': 'no-store', 'x-amz-meta-sha256': self.sha256}))
        delays = [call.args[0] for call in self.sleep.call_args_list]
        self.assertEqual(len(delays), 2)
        self.assertTrue(2 <= delays[0] <= 3 and 4 <= delays[1] <= 6, delays)

    def test_put_reports_why_it_failed_after_the_last_retry(self):
        self.r2.failures['PUT', f'{PREFIX}/x'] = [503] * module.S3_RETRIES
        with self.assertRaises(module.S3Error) as raised:
            self.put()
        self.assertEqual(str(raised.exception), f'PUT /aurora-pkgs/{PREFIX}/x: HTTP 503: SlowDown: Try later')
        self.assertEqual(len(self.r2.requests), module.S3_RETRIES)
        self.assertEqual(self.sleep.call_count, module.S3_RETRIES - 1)

    def test_put_reports_a_connection_that_always_fails(self):
        self.r2.failures['PUT', f'{PREFIX}/x'] = [None] * module.S3_RETRIES
        with self.assertRaisesRegex(module.S3Error, f'PUT /aurora-pkgs/{PREFIX}/x: RemoteDisconnected'):
            self.put()
        self.assertEqual(len(self.r2.requests), module.S3_RETRIES)

    def test_reuses_connections_across_threads(self):
        for _ in range(3):
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(self.put, [f'x{n}' for n in range(40)]))
        self.assertEqual(len(self.r2.requests), 120)
        self.assertLessEqual(self.r2.connections, 4)

    def test_replaces_a_connection_the_server_closed_without_waiting(self):
        self.put()
        self.r2.failures['PUT', f'{PREFIX}/x'] = [None]
        self.put()
        self.assertEqual(self.r2.connections, 2)
        self.sleep.assert_not_called()

    def test_replaces_a_connection_that_was_idle_too_long(self):
        self.put()
        used, connection = self.bucket.idle.pop()
        self.bucket.idle.append((used - module.S3_IDLE, connection))
        self.put()
        self.assertEqual((self.r2.connections, len(self.r2.requests)), (2, 2))

    def plan(self, *bodies):
        """Plan a cache holding one entry for each NAR body; return the arguments for upload and the NAR keys."""
        cache = self.root / 'cache'
        cache.mkdir()
        (cache / 'nix-cache-info').write_text('StoreDir: /nix/store\n')
        keys = []
        for number, body in enumerate(bodies):
            file_hash = nix32(hashlib.sha256(body).digest())
            keys.append(f'nar/{file_hash}.nar.zst')
            (cache / f'{number:032}.narinfo').write_text(
                TEXT.replace(FILE_HASH, file_hash).replace('FileSize: 599', f'FileSize: {len(body)}'))
        module.plan(cache, self.root / 'out')
        return (self.root / 'out/plan.json', self.root / 'out/cache', self.root / 'work', 2), keys

    def download(self, *bodies):
        """Stand in for curl, serving the NAR bodies by name."""
        served = {f'{nix32(hashlib.sha256(body).digest())}.nar.zst': body for body in bodies}

        def run(command, **_):
            Path(command[command.index('-o') + 1]).write_bytes(served[command[-1].rpartition('/')[2]])
            return subprocess.CompletedProcess(command, 0)

        return mock.patch.object(module.subprocess, 'run', side_effect=run)

    def test_upload_copies_only_what_is_missing_or_different(self):
        same, wrong, resized, missing = b'same', b'wrong', b'resized', b'missing'
        arguments, keys = self.plan(same, wrong, resized, missing)
        self.store(keys[0], same)
        self.store(keys[1], b'WRONG')
        self.store(keys[2], b'short', hashlib.sha256(resized).hexdigest())
        with self.download(wrong, resized, missing) as curl:
            module.upload(*arguments)
        self.assertEqual(curl.call_count, 3)
        for key, body in zip(keys, (same, wrong, resized, missing)):
            self.assertEqual(self.r2.objects[f'{PREFIX}/{key}'][0], body)
        self.assertEqual(self.r2.objects[f'{PREFIX}/{keys[3]}'][1], {
            'content-type': 'application/x-nix-nar', 'cache-control': module.IMMUTABLE,
            'x-amz-meta-sha256': hashlib.sha256(missing).hexdigest()})
        for item in json.loads(arguments[0].read_text())['metadata']:
            body, headers = self.r2.objects[f'{PREFIX}/{item["key"]}']
            self.assertEqual(body, (arguments[1] / item['key']).read_bytes())
            self.assertEqual(headers, {
                'content-type': item['content_type'], 'cache-control': item['cache_control'],
                'x-amz-meta-sha256': hashlib.sha256(body).hexdigest()})
        puts = [key.removeprefix(f'{PREFIX}/') for method, key in self.r2.requests if method == 'PUT']
        self.assertEqual(set(puts[:3]), set(keys[1:]))
        self.assertEqual(sorted(puts[3:7]), [f'{number:032}.narinfo' for number in range(4)])
        self.assertEqual(puts[7:], ['nix-cache-info'])

    def requests(self, method):
        """The keys requested with `method` since the last call, below the prefix and sorted."""
        found = sorted(key.removeprefix(f'{PREFIX}/') for used, key in self.r2.requests if used == method)
        self.r2.requests = [request for request in self.r2.requests if request[0] != method]
        return found

    def test_a_second_upload_sends_only_what_changed_unless_it_verifies_all(self):
        bodies = b'first', b'second'
        arguments, keys = self.plan(*bodies)
        narinfos = [f'{number:032}.narinfo' for number in range(2)]
        with self.download(*bodies):
            module.upload(*arguments)
        self.assertEqual(self.requests('PUT'), sorted([*narinfos, *keys, 'nix-cache-info']))

        with self.download() as curl:
            module.upload(*arguments)
            self.assertEqual((self.requests('HEAD'), self.requests('PUT')), ([], ['nix-cache-info']))
            module.upload(*arguments, verify_all=True)
            self.assertEqual((self.requests('HEAD'), self.requests('PUT')),
                             (sorted(keys), [*narinfos, 'nix-cache-info']))
        curl.assert_not_called()

        # Another narinfo with the size of the planned one: only it is sent, and only its NAR is checked.
        planned = self.r2.objects[f'{PREFIX}/{narinfos[1]}']
        self.store(narinfos[1], planned[0].replace(b'Sig: aurora', b'Sig: AURORA'))
        with self.download() as curl:
            module.upload(*arguments)
        curl.assert_not_called()
        self.assertEqual((self.requests('HEAD'), self.requests('PUT')), ([keys[1]], [narinfos[1], 'nix-cache-info']))
        self.assertEqual(self.r2.objects[f'{PREFIX}/{narinfos[1]}'], planned)

    def test_only_the_full_check_replaces_a_nar_with_another_sha256(self):
        arguments, keys = self.plan(b'right')
        with self.download(b'right'):
            module.upload(*arguments)
            self.store(keys[0], b'wrong')
            module.upload(*arguments)
            self.assertEqual(self.r2.objects[f'{PREFIX}/{keys[0]}'][0], b'wrong')
            module.upload(*arguments, verify_all=True)
        self.assertEqual(self.r2.objects[f'{PREFIX}/{keys[0]}'][0], b'right')

    def test_a_failed_nar_leaves_the_metadata_alone(self):
        arguments, keys = self.plan(b'missing')
        self.r2.failures['PUT', f'{PREFIX}/{keys[0]}'] = [500] * module.S3_RETRIES
        with self.download(b'missing'), self.assertRaises(module.S3Error):
            module.upload(*arguments)
        self.assertEqual({key for method, key in self.r2.requests if method == 'PUT'}, {f'{PREFIX}/{keys[0]}'})

    def test_a_failed_narinfo_leaves_nix_cache_info_alone(self):
        arguments, keys = self.plan(b'same')
        self.store(keys[0], b'same')
        self.r2.failures['PUT', f'{PREFIX}/{0:032}.narinfo'] = [500] * module.S3_RETRIES
        with self.assertRaises(module.S3Error):
            module.upload(*arguments)
        self.assertNotIn(f'{PREFIX}/nix-cache-info', self.r2.objects)


if __name__ == '__main__':
    unittest.main()
