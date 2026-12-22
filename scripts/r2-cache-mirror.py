#!/usr/bin/env python3
"""Mirror an authenticated Nix cache to an S3-compatible bucket (Cloudflare R2).

GitHub Pages answers bursts of narinfo lookups with HTTP 429, and anonymous
release-asset downloads are throttled, so the cache is served as plain static
files from an R2 bucket behind a custom domain: `nix-cache-info`,
`<hash>.narinfo`, and `nar/<FileHash>.nar.<ext>`, the layout `nix copy --to
file://` writes.

  plan    rewrite each narinfo's URL to the bucket's relative `nar/<file>`,
          verify that all fields and `Sig:` lines are preserved, emit the
          upload plan, and write a SHA-256 manifest covering `plan.json` and
          every file under `cache/`.
  upload  verify the cross-job manifest digest (when provided) and re-validate
          every field of `plan.json`, copy every missing or mismatched NAR
          (checked against FileHash and FileSize), then upload the new or
          changed narinfo files, then `nix-cache-info` strictly last so a
          client never sees an entry whose NAR is not present yet.

`upload` uses the AWS CLI with R2's S3 endpoint. It reads AWS_ACCESS_KEY_ID,
AWS_SECRET_ACCESS_KEY, R2_ACCOUNT_ID, R2_BUCKET and R2_PREFIX from the
environment and GH_TOKEN for authenticated release downloads (passed to curl
via stdin config, never argv). The bucket is treated as single-writer.

One bucket listing decides what is left to do. A narinfo whose listed size and
MD5 (its ETag) equal the planned file is not uploaded again. It was uploaded
only after its NAR had been verified, so that NAR is skipped when its listed
size matches; every other existing NAR also needs matching `sha256` metadata.
`upload --verify-all` trusts no earlier run: it checks every NAR's metadata and
uploads every narinfo again (needed after a change of the metadata headers).
"""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cache_inputs import normalize_cache_info

REPOSITORY = 'aurora-silicon/nixos-aurora'
NIX32 = '0123456789abcdfghijklmnpqrsvwxyz'
NARINFO = re.compile(r'[a-z0-9]{32}\.narinfo')
TAG = re.compile(r'cache-[A-Za-z0-9._-]+')
NAR_NAME = re.compile(f'[{NIX32}]{{52}}\\.nar(?:\\.zst|\\.xz|\\.bz2|\\.gz)?')
HEX64 = re.compile(r'[0-9a-f]{64}')
ACCOUNT_ID = re.compile(r'[0-9a-f]{32}')
BUCKET_NAME = re.compile(r'[a-z0-9][a-z0-9-]{1,61}[a-z0-9]')
PREFIX_SEGMENT = re.compile(r'[A-Za-z0-9._-]+')
RELEASE = re.compile(
    r'https://github\.com/(?P<repository>aurora-silicon/nixos-aurora)/releases/download/'
    r'(?P<tag>cache-[A-Za-z0-9._-]+)/(?P<name>[^/]+)'
)
EXTENSIONS = {'zstd': '.zst', 'xz': '.xz', 'bzip2': '.bz2', 'gzip': '.gz', 'none': ''}
# Long-lived, never re-encoded on the wire: a NAR's name is its own hash.
IMMUTABLE = 'public, max-age=31536000, immutable, no-transform'
NARINFO_CACHE = 'public, max-age=3600, no-transform'
CACHE_INFO = 'public, max-age=300, no-transform'
ALLOWED_METADATA_TYPES = {
    'text/x-nix-narinfo': NARINFO_CACHE,
    'text/x-nix-cache-info': CACHE_INFO,
}
S3_RETRIES = 5


def nix32_decode(text):
    """Nix's base-32 (libutil hash.cc): the last character holds the lowest bits."""
    size = len(text) * 5 // 8
    out = bytearray(size)
    for n in range(len(text)):
        digit = NIX32.index(text[len(text) - n - 1])
        i, j = divmod(n * 5, 8)
        out[i] |= (digit << j) & 0xff
        if i < size - 1:
            out[i + 1] |= digit >> (8 - j)
        elif digit >> (8 - j):
            raise ValueError(f'invalid base-32 hash: {text}')
    return bytes(out)


def parse(text):
    """Parse a narinfo into (single_fields, sigs). Requires at least one Sig."""
    fields = {}
    sigs = []
    for line in text.splitlines():
        name, separator, value = line.partition(': ')
        if not separator:
            raise ValueError(f'malformed narinfo line: {line!r}')
        if name == 'Sig':
            if not value:
                raise ValueError('empty Sig line in narinfo')
            sigs.append(value)
        else:
            if name in fields:
                raise ValueError(f'duplicate narinfo field {name}')
            fields[name] = value
    if not sigs:
        raise ValueError('narinfo has no Sig line')
    return fields, sigs


def nar_entry(info, fields):
    """The bucket key and source of one narinfo's NAR."""
    algorithm, _, digest = fields['FileHash'].partition(':')
    if algorithm != 'sha256' or not re.fullmatch(f'[{NIX32}]{{52}}', digest):
        raise ValueError(f'{info.name}: FileHash must be a base-32 sha256')
    compression = fields.get('Compression', 'bzip2')
    if compression not in EXTENSIONS:
        raise ValueError(f'{info.name}: unknown compression {compression}')
    name = f'{digest}.nar{EXTENSIONS[compression]}'
    url = fields['URL']
    match = RELEASE.fullmatch(url)
    if match:
        if match['name'] != name:
            raise ValueError(f'{info.name}: {url} is not named after its FileHash')
        source = {'repository': match['repository'], 'tag': match['tag']}
    elif url == f'nar/{name}':
        source = None
    else:
        raise ValueError(f'{info.name}: URL {url} is neither an Aurora cache release nor nar/<FileHash>')
    size = int(fields['FileSize'])
    if size <= 0:
        raise ValueError(f'{info.name}: FileSize must be positive')
    return {
        'key': f'nar/{name}',
        'name': name,
        'size': size,
        'sha256': nix32_decode(digest).hex(),
        'source': source,
    }


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def manifest_digest(plan_path, cache):
    """Deterministic SHA-256 digest of plan.json and every file under cache."""
    if plan_path.is_symlink() or not plan_path.is_file():
        raise ValueError(f'invalid plan file: {plan_path}')
    if cache.is_symlink() or not cache.is_dir():
        raise ValueError(f'invalid cache directory: {cache}')
    lines = [f'{sha256_file(plan_path)}  plan.json\n']
    entries = sorted(cache.iterdir(), key=lambda p: p.name)
    for path in entries:
        if path.is_symlink() or not path.is_file():
            raise ValueError(f'unsafe entry in cache directory: {path.name}')
        if path.name != 'nix-cache-info' and not NARINFO.fullmatch(path.name):
            raise ValueError(f'unexpected file in cache directory: {path.name}')
        lines.append(f'{sha256_file(path)}  cache/{path.name}\n')
    payload = ''.join(lines).encode('utf-8')
    return hashlib.sha256(payload).hexdigest(), payload


def plan(cache, output):
    """Write the bucket's metadata to `output` and return the upload plan."""
    if (output / 'cache').exists():
        raise SystemExit(f'{output}/cache exists; use a new output directory')
    (output / 'cache').mkdir(parents=True)
    cache_info = cache / 'nix-cache-info'
    if cache_info.is_symlink() or not cache_info.is_file():
        raise ValueError('the cache has no nix-cache-info')
    nars, metadata = {}, []
    for info in sorted(cache.glob('*.narinfo')):
        if info.is_symlink() or not NARINFO.fullmatch(info.name):
            raise ValueError(f'unsafe narinfo name {info.name}')
        text = info.read_text()
        fields, sigs = parse(text)
        entry = nar_entry(info, fields)
        if entry['source'] is None:
            raise ValueError(f'{info.name}: its NAR is not in a release; nothing to copy it from')
        previous = nars.setdefault(entry['key'], entry)
        if (previous['size'], previous['sha256']) != (entry['size'], entry['sha256']):
            raise ValueError(f'{entry["key"]} is listed with two sizes')
        lines = text.splitlines(keepends=True)
        rewritten = ''.join(f'URL: {entry["key"]}\n' if line.startswith('URL: ') else line for line in lines)
        rewritten_fields, rewritten_sigs = parse(rewritten)
        if (rewritten_fields != dict(fields, URL=entry['key'])
                or rewritten_sigs != sigs
                or rewritten.count('URL: ') != 1):
            raise AssertionError(f'{info.name}: only the URL line may change')
        (output / 'cache' / info.name).write_text(rewritten)
        metadata.append({'key': info.name, 'content_type': 'text/x-nix-narinfo', 'cache_control': NARINFO_CACHE})
    if not metadata:
        raise ValueError('the cache has no narinfo files')
    (output / 'cache' / 'nix-cache-info').write_text(normalize_cache_info(cache_info.read_text()))
    metadata.append({'key': 'nix-cache-info', 'content_type': 'text/x-nix-cache-info', 'cache_control': CACHE_INFO})
    result = {
        'schema': 1,
        'nars': sorted(nars.values(), key=lambda item: item['key']),
        'metadata': metadata,
        'nar_bytes': sum(item['size'] for item in nars.values()),
    }
    plan_path = output / 'plan.json'
    plan_path.write_text(json.dumps(result, indent=1, sort_keys=True) + '\n')
    digest, payload = manifest_digest(plan_path, output / 'cache')
    (output / 'manifest.sha256').write_bytes(payload)
    result['manifest_sha256'] = digest
    return result


def validate_prefix(prefix):
    cleaned = prefix.strip('/')
    if not cleaned:
        return ''
    parts = cleaned.split('/')
    for part in parts:
        if part in ('.', '..') or not PREFIX_SEGMENT.fullmatch(part):
            raise SystemExit(f'unsafe R2_PREFIX segment: {part!r}')
    return '/'.join(parts)


def validate_plan(data, cache):
    """Re-validate plan.json across the job boundary before touching R2."""
    if not isinstance(data, dict) or data.get('schema') != 1:
        raise SystemExit('unknown plan schema')
    nars = data.get('nars')
    metadata = data.get('metadata')
    if not isinstance(nars, list) or not isinstance(metadata, list) or not metadata:
        raise ValueError('plan must contain nars and non-empty metadata lists')
    seen_nars = set()
    for entry in nars:
        if not isinstance(entry, dict):
            raise ValueError('malformed NAR entry in plan')
        name = entry.get('name')
        key = entry.get('key')
        size = entry.get('size')
        sha256 = entry.get('sha256')
        source = entry.get('source')
        if not isinstance(name, str) or not NAR_NAME.fullmatch(name):
            raise ValueError(f'invalid NAR name in plan: {name!r}')
        if key != f'nar/{name}':
            raise ValueError(f'invalid NAR key in plan: {key!r}')
        if key in seen_nars:
            raise ValueError(f'duplicate NAR key in plan: {key}')
        seen_nars.add(key)
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise ValueError(f'invalid NAR size for {name}: {size!r}')
        file_hash = name.split('.', 1)[0]
        if not isinstance(sha256, str) or not HEX64.fullmatch(sha256) or nix32_decode(file_hash).hex() != sha256:
            raise ValueError(f'NAR sha256 does not match FileHash for {name}')
        if not isinstance(source, dict) or source.get('repository') != REPOSITORY:
            raise ValueError(f'invalid NAR source repository for {name}: {source!r}')
        tag = source.get('tag')
        if not isinstance(tag, str) or not TAG.fullmatch(tag):
            raise ValueError(f'invalid NAR source tag for {name}: {tag!r}')
    seen_meta = set()
    cache_root = cache.resolve()
    for item in metadata:
        if not isinstance(item, dict):
            raise ValueError('malformed metadata entry in plan')
        key = item.get('key')
        content_type = item.get('content_type')
        cache_control = item.get('cache_control')
        if not isinstance(key, str) or (key != 'nix-cache-info' and not NARINFO.fullmatch(key)):
            raise ValueError(f'invalid metadata key in plan: {key!r}')
        if key in seen_meta:
            raise ValueError(f'duplicate metadata key in plan: {key}')
        seen_meta.add(key)
        expected_cc = ALLOWED_METADATA_TYPES.get(content_type)
        if expected_cc is None or cache_control != expected_cc:
            raise ValueError(f'invalid metadata headers for {key}: {content_type!r}, {cache_control!r}')
        if key == 'nix-cache-info' and content_type != 'text/x-nix-cache-info':
            raise ValueError('nix-cache-info must use text/x-nix-cache-info')
        if key != 'nix-cache-info' and content_type != 'text/x-nix-narinfo':
            raise ValueError(f'{key} must use text/x-nix-narinfo')
        path = cache / key
        if path.is_symlink() or not path.is_file() or path.resolve().parent != cache_root:
            raise ValueError(f'missing or unsafe metadata file in cache: {key}')
    if metadata[-1]['key'] != 'nix-cache-info':
        raise ValueError('nix-cache-info must be the final metadata entry in plan')


class Bucket:
    """The few S3 calls the mirror needs, through the AWS CLI."""

    def __init__(self, account, bucket, prefix):
        if not ACCOUNT_ID.fullmatch(account):
            raise SystemExit('R2_ACCOUNT_ID must be the 32-character account id')
        if not BUCKET_NAME.fullmatch(bucket):
            raise SystemExit(f'invalid R2_BUCKET name: {bucket!r}')
        self.bucket = bucket
        self.prefix = validate_prefix(prefix)
        self.base = [
            'aws', 's3api', '--endpoint-url', f'https://{account}.r2.cloudflarestorage.com',
            '--region', 'auto', '--output', 'json',
        ]
        # R2 rejects the CRC checksums newer AWS CLI releases send by default.
        self.env = dict(
            os.environ,
            AWS_REQUEST_CHECKSUM_CALCULATION='when_required',
            AWS_RESPONSE_CHECKSUM_VALIDATION='when_required',
        )

    def key(self, name):
        return f'{self.prefix}/{name}' if self.prefix else name

    def _run_retry(self, args, *, retries=S3_RETRIES, base_delay=2.0):
        for attempt in range(1, retries + 1):
            try:
                return subprocess.run(
                    self.base + args,
                    check=True,
                    capture_output=True,
                    text=True,
                    env=self.env,
                )
            except subprocess.CalledProcessError:
                if attempt == retries:
                    raise
                time.sleep(base_delay * (2 ** (attempt - 1)))

    def existing(self):
        """{key: (size, ETag)} of every object below the prefix."""
        present = {}
        token = None
        prefix = self.key('')
        while True:
            args = ['list-objects-v2', '--no-paginate', '--bucket', self.bucket, '--prefix', prefix]
            if token:
                args += ['--continuation-token', token]
            listed = self._run_retry(args).stdout
            page = json.loads(listed or '{}')
            for item in page.get('Contents', []):
                present[item['Key']] = (int(item['Size']), item.get('ETag', '').strip('"'))
            if not page.get('IsTruncated'):
                break
            token = page.get('NextContinuationToken')
            if not token:
                break
        return present

    def head_sha256(self, name):
        """Return (content_length, sha256_metadata) for an existing object, or (None, None)."""
        try:
            out = self._run_retry(['head-object', '--bucket', self.bucket, '--key', self.key(name)]).stdout
        except subprocess.CalledProcessError:
            return None, None
        meta = json.loads(out or '{}')
        length = meta.get('ContentLength')
        sha256 = (meta.get('Metadata') or {}).get('sha256')
        return (int(length) if length is not None else None), sha256

    def put(self, name, path, content_type, cache_control, sha256):
        self._run_retry([
            'put-object', '--bucket', self.bucket, '--key', self.key(name),
            '--body', str(path), '--content-type', content_type,
            '--cache-control', cache_control, '--metadata', f'sha256={sha256}',
        ])


def copy_nar(bucket, entry, work):
    source = entry['source']
    url = f'https://github.com/{source["repository"]}/releases/download/{source["tag"]}/{entry["name"]}'
    token = os.environ['GH_TOKEN']
    if any(ch in token for ch in '\r\n"\\'):
        raise ValueError('GH_TOKEN contains unsafe characters for curl config')
    with tempfile.TemporaryDirectory(dir=work) as directory:
        path = Path(directory) / entry['name']
        # The release download URL, not the REST API: thousands of NARs would
        # exhaust GITHUB_TOKEN's 1,000 API requests an hour. Pass the token via
        # curl stdin config (-K -) so it never appears in /proc/<pid>/cmdline
        # or CalledProcessError.cmd; curl drops it on the redirect to the asset host.
        curl_cfg = f'header = "Authorization: Bearer {token}"\n'
        subprocess.run(
            ['curl', '-fsSL', '--retry', '6', '--retry-all-errors', '--retry-delay', '5',
             '-K', '-', '-o', str(path), url],
            input=curl_cfg,
            text=True,
            check=True,
        )
        if path.stat().st_size != entry['size'] or sha256_file(path) != entry['sha256']:
            raise ValueError(f'{entry["name"]} does not match its FileHash and FileSize')
        bucket.put(entry['key'], path, 'application/x-nix-nar', IMMUTABLE, entry['sha256'])
    return entry['size']


def unchanged_metadata(bucket, cache, narinfos, present):
    """Names of the narinfo files the bucket already holds byte for byte."""
    unchanged = set()
    for item in narinfos:
        content = (cache / item['key']).read_bytes()
        planned = (len(content), hashlib.md5(content, usedforsecurity=False).hexdigest())
        if present.get(bucket.key(item['key'])) == planned:
            unchanged.add(item['key'])
    return unchanged


def upload(plan_path, cache, work, jobs, expected_manifest_sha256=None, verify_all=False):
    if expected_manifest_sha256 is not None:
        if not HEX64.fullmatch(expected_manifest_sha256):
            raise SystemExit('invalid --manifest-sha256')
        actual_digest, _ = manifest_digest(plan_path, cache)
        if actual_digest != expected_manifest_sha256:
            raise SystemExit(
                f'artifact manifest mismatch: expected {expected_manifest_sha256}, got {actual_digest}'
            )
    data = json.loads(plan_path.read_text())
    validate_plan(data, cache)
    env = os.environ
    missing = [name for name in ('AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'R2_ACCOUNT_ID', 'R2_BUCKET', 'GH_TOKEN')
               if not env.get(name)]
    if missing:
        raise SystemExit('upload needs ' + ', '.join(missing))
    bucket = Bucket(env['R2_ACCOUNT_ID'], env['R2_BUCKET'], env.get('R2_PREFIX', 'nixos-aurora/cache'))
    present = bucket.existing()
    narinfos = data['metadata'][:-1]
    cache_info = data['metadata'][-1]
    unchanged = set() if verify_all else unchanged_metadata(bucket, cache, narinfos, present)
    # NARs an earlier run verified before it uploaded the narinfo that names them.
    verified = {parse((cache / name).read_text())[0]['URL'] for name in unchanged}

    # Before skipping any other existing NAR, verify listed size and stored sha256 metadata.
    candidates = []
    todo = []
    for entry in data['nars']:
        if present.get(bucket.key(entry['key']), (None,))[0] != entry['size']:
            todo.append(entry)
        elif entry['key'] not in verified:
            candidates.append(entry)
    if candidates:
        def needs_replace(entry):
            length, stored_sha = bucket.head_sha256(entry['key'])
            return (length, stored_sha) != (entry['size'], entry['sha256'])

        with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
            mismatched = [entry for entry, bad in zip(candidates, pool.map(needs_replace, candidates)) if bad]
        todo.extend(mismatched)

    print(f'{len(data["nars"]) - len(todo)} NARs verified in the bucket; copying {len(todo)} '
          f'({sum(entry["size"] for entry in todo) / 1e9:.2f} GB)')
    work.mkdir(parents=True, exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        copied = sum(pool.map(lambda entry: copy_nar(bucket, entry, work), todo))

    # Upload the narinfo files after every NAR succeeded, then nix-cache-info strictly last.
    changed = [item for item in narinfos if item['key'] not in unchanged]

    def put_meta(item):
        path = cache / item['key']
        bucket.put(item['key'], path, item['content_type'], item['cache_control'], sha256_file(path))

    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(put_meta, changed))
    put_meta(cache_info)
    print(f'Copied {copied / 1e9:.2f} GB of NARs and {len(changed) + 1} metadata files '
          f'({len(unchanged)} unchanged) to '
          f'{env["R2_BUCKET"]}/{bucket.prefix}')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    planning = commands.add_parser('plan')
    planning.add_argument('--cache', type=Path, required=True, help='authenticated cache directory')
    planning.add_argument('--output', type=Path, required=True)
    planning.add_argument('--manifest-sha256-out', type=Path, help='optional file to write the manifest sha256 digest')
    uploading = commands.add_parser('upload')
    uploading.add_argument('--plan', type=Path, required=True)
    uploading.add_argument('--cache', type=Path, required=True, help='the planned (rewritten) cache directory')
    uploading.add_argument('--work', type=Path, required=True)
    uploading.add_argument('--jobs', type=int, default=6)
    uploading.add_argument('--manifest-sha256', help='expected SHA-256 digest of plan.json and cache/ from plan')
    uploading.add_argument('--verify-all', action='store_true',
                           help='check every NAR and upload every narinfo again, whatever an earlier run did')
    args = parser.parse_args()
    if args.command == 'plan':
        result = plan(args.cache, args.output)
        if args.manifest_sha256_out:
            args.manifest_sha256_out.write_text(result['manifest_sha256'] + '\n')
        print(f'{len(result["metadata"]) - 1} narinfo files, {len(result["nars"])} NARs '
              f'({result["nar_bytes"] / 1e9:.2f} GB), manifest {result["manifest_sha256"][:12]}')
    else:
        upload(args.plan, args.cache, args.work, args.jobs, args.manifest_sha256, args.verify_all)


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    main()
