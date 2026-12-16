#!/usr/bin/env python3
"""Check public cache metadata against the authenticated deployment before recording it."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import urlsplit

PAGES = 'https://aurorasilicon.org/nixos-aurora'
NARINFO = re.compile(r'[0-9a-df-np-sv-z]{32}\.narinfo')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def plan(site, mirror, outputs):
    names = set(outputs.read_text().splitlines())
    if not names or not all(NARINFO.fullmatch(n) for n in names):
        raise ValueError('Missing or invalid hardware output list')
    files = ['cache/nix-cache-info', *('cache/' + n for n in sorted(names))]
    # R2 rewrites the URL field to a relative NAR path, so its hashes differ.
    return {
        'pages': {p: digest((site / p).read_bytes()) for p in ['channels.json', 'cache.pub', *files]},
        'mirror': {p: digest((mirror / p).read_bytes()) for p in files},
    }


def fetch(url):
    headers = ['-H', 'Cache-Control: no-cache', '-H', 'Pragma: no-cache'] if urlsplit(url).query else []
    return subprocess.check_output([
        'curl', '--fail', '--silent', '--show-error', '--proto', '=https',
        '--connect-timeout', '5', '--max-time', '15', '--max-filesize', '4194304',
        *headers, url,
    ], timeout=20)


def verify(base, expected, *, delays=(0, 5, 10, 20, 40, 80, 120)):
    parsed = urlsplit(base)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
        raise ValueError('Expected a public HTTPS cache base')
    if 'cache/nix-cache-info' not in expected or not any(
            NARINFO.fullmatch(p.removeprefix('cache/')) for p in expected):
        raise ValueError('Empty cache metadata plan')

    def matches(path):
        url = base.rstrip('/') + '/' + path
        try:
            # Check a fresh cache key and the ordinary URL Nix requests.
            return all(digest(fetch(u)) == expected[path] for u in
                       (url + '?verify=' + str(time.time_ns()), url))
        except (subprocess.SubprocessError, OSError):
            return False

    pending = list(expected)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for delay in delays:
            if delay:
                time.sleep(delay)
            pending = [p for p, ok in zip(pending, pool.map(matches, pending)) if not ok]
            if not pending:
                print(f'Verified {len(expected)} public metadata files on {parsed.hostname}')
                return
            print(f'{len(pending)} stale or missing on {parsed.hostname}, including {pending[0]}', flush=True)
    raise SystemExit('Public cache does not match the authenticated deployment')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    build = commands.add_parser('plan')
    build.add_argument('outputs', type=Path)
    check = commands.add_parser('verify')
    check.add_argument('--mirror')
    args = parser.parse_args()
    receipt = Path('cache-readback.json')
    if args.command == 'plan':
        receipt.write_text(json.dumps(plan(Path('site'), Path('r2-mirror'), args.outputs)))
    else:
        targets = json.loads(receipt.read_text())
        verify(PAGES, targets['pages'])
        if args.mirror is not None:
            verify((args.mirror or 'https://pkgs.aurorasilicon.org').rstrip('/') + '/nixos-aurora',
                   targets['mirror'])


if __name__ == '__main__':
    main()
