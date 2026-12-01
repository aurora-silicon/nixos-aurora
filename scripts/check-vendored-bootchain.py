#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check that the vendored bootchain.py and test_bootchain.py are
fedora-aurora's files byte for byte (fedora-aurora is their one home).

    check-vendored-bootchain.py MANIFEST [--against-main]

MANIFEST is a provenance JSON: "repository" (GitHub URL), "commit",
"source_directory" (path in that repository), "upstream_files_sha256"
({name: sha256}) and optionally "copy_directory" (the copies' directory,
relative to this repository's root; default: the manifest's directory).
Fails if a copy's hash differs from the manifest or the manifest differs
from the upstream files at "commit". With --against-main, warns when
upstream main has changed a file since.
"""
import argparse
import hashlib
import json
import pathlib
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]


def fetch(repo, ref, path):
    url = f'https://raw.githubusercontent.com/{repo}/{ref}/{path}'
    with urllib.request.urlopen(url, timeout=30) as r:
        return r.read()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('manifest', type=pathlib.Path)
    ap.add_argument('--against-main', action='store_true')
    args = ap.parse_args()
    m = json.loads(args.manifest.read_text())
    repo = m['repository'].removeprefix('https://github.com/').rstrip('/')
    copies = ROOT / m['copy_directory'] if 'copy_directory' in m else args.manifest.resolve().parent
    bad = 0
    for name, want in sorted(m['upstream_files_sha256'].items()):
        src = f"{m['source_directory']}/{name}"
        if sha((copies / name).read_bytes()) != want:
            print(f'::error::{copies.relative_to(ROOT)}/{name} is not the file {args.manifest.name} records. '
                  f'Change it in {repo} first, then copy it here and update the manifest.')
            bad += 1
        elif sha(fetch(repo, m['commit'], src)) != want:
            print(f"::error::{args.manifest.name}: {name} does not match {repo}@{m['commit'][:12]}:{src}.")
            bad += 1
        elif args.against_main and sha(fetch(repo, 'main', src)) != want:
            print(f'::warning::{repo} main has changed {src} since {m["commit"][:12]}; re-sync the copy.')
    n = len(m['upstream_files_sha256'])
    print(f"{n - bad}/{n} vendored files match {repo}@{m['commit'][:12]}")
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
