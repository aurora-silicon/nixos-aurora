#!/usr/bin/env python3
"""Prepare signed Nix cache metadata and immutable release assets."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import tarfile
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cache_inputs import (TRANSPORT_FIELDS, cache_fields, expected_outputs, normalize_cache_info,
                          require_coverage, signed_identity, store_paths)

BASE = r'https://github\.com/aurora-silicon/nixos-aurora/releases/download/cache-[A-Za-z0-9._-]+'
# GitHub Releases caps assets at 1,000 per release and actions/attest-build-provenance
# caps statements at 1,024 subjects. Keep each release well below both limits.
MAX_ASSETS_PER_RELEASE = 900


def prepare(source, destination, asset_base, previous_metadata=None, *, commit=None, expected=None,
            max_assets_per_release=MAX_ASSETS_PER_RELEASE):
    if destination.exists():
        raise ValueError('output exists; use a new snapshot directory')
    if not re.fullmatch(BASE, asset_base):
        raise ValueError('expected an immutable Aurora NixOS release asset base')
    if max_assets_per_release < 1:
        raise ValueError('max_assets_per_release must be at least 1')
    if source is None and previous_metadata is None:
        raise ValueError('metadata reuse requires a previous cache snapshot')
    previous_entries = {}
    if previous_metadata is not None:
        for previous in sorted(previous_metadata.glob('*.narinfo')):
            if previous.is_symlink() or not re.fullmatch(r'[a-z0-9]{32}\.narinfo', previous.name):
                raise ValueError('unsafe previous cache metadata')
            previous_entries[previous.name] = (previous, cache_fields(previous.read_text()))
    site, assets = destination / 'site/cache', destination / 'assets'
    site.mkdir(parents=True)
    assets.mkdir()
    records = []
    placed_new = {}
    for info in sorted(source.glob('*.narinfo')) if source is not None else []:
        if info.is_symlink() or not re.fullmatch(r'[a-z0-9]{32}\.narinfo', info.name):
            raise ValueError('unsafe cache metadata path')
        text = info.read_text()
        values = cache_fields(text)
        nar = values['URL']
        if not re.fullmatch(r'nar/[a-z0-9]+\.nar\.(zst|xz)', nar):
            raise ValueError('unexpected local NAR path')
        path = source / nar
        if not path.is_file() or path.is_symlink():
            raise ValueError('missing NAR archive')
        transport = asset_base + '/' + path.name
        reused = None
        if info.name in previous_entries:
            previous = previous_entries[info.name][1]
            if signed_identity(previous) != signed_identity(values):
                raise ValueError('conflicting signed store identity: ' + info.name)
            # Reuse a byte-identical immutable transport, retaining the current
            # NAR signature. The deploy gate still verifies every HTTP NAR.
            if (re.fullmatch(BASE + '/' + re.escape(path.name), previous['URL'])
                    and all(previous[name] == values[name] for name in TRANSPORT_FIELDS)):
                reused = transport = previous['URL']
        if reused is None:
            if path.name in placed_new:
                target, transport = placed_new[path.name]
                if target.read_bytes() != path.read_bytes():
                    raise ValueError('conflicting NAR asset identity')
            else:
                shard_idx = len(placed_new) // max_assets_per_release
                if shard_idx == 0:
                    target = assets / path.name
                    transport = asset_base + '/' + path.name
                else:
                    shard_dir = destination / 'shards' / f'part{shard_idx}'
                    shard_dir.mkdir(parents=True, exist_ok=True)
                    target = shard_dir / path.name
                    transport = f'{asset_base}.part{shard_idx}/{path.name}'
                shutil.copyfile(path, target)
                placed_new[path.name] = (target, transport)
        # A Nix cache signature covers path, NAR digest/size and references.
        # Transport location is independent; clients verify the signed NAR.
        text = text.replace('URL: ' + nar + '\n', 'URL: ' + transport + '\n')
        (site / info.name).write_text(text)
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        record = {'store_path': values['StorePath'], 'asset': path.name,
                  'bytes': path.stat().st_size, 'sha256': digest}
        if reused is not None:
            record['reused_from'] = reused
        records.append(record)
    if not records and source is not None:
        raise ValueError('no signed cache entries')
    origin = source if source is not None else previous_metadata
    (site / 'nix-cache-info').write_text(normalize_cache_info((origin / 'nix-cache-info').read_text()))
    (destination / 'site/index.html').write_text('Aurora NixOS development binary cache\n')
    if previous_metadata is not None:
        for previous, previous_fields in previous_entries.values():
            target = site / previous.name
            if target.exists():
                if signed_identity(previous_fields) != signed_identity(cache_fields(target.read_text())):
                    raise ValueError('conflicting signed store identity: ' + previous.name)
            else:
                # Keep each older immutable transport URL. Deployment verifies
                # all signatures and NAR contents again before publishing.
                shutil.copyfile(previous, target)
                if source is None:
                    if not re.fullmatch(BASE + r'/[a-z0-9]+\.nar\.(zst|xz)', previous_fields['URL']):
                        raise ValueError('unexpected reused NAR transport')
                    records.append({'store_path': previous_fields['StorePath'],
                                    'asset': previous_fields['URL'].rsplit('/', 1)[-1],
                                    'bytes': int(previous_fields['FileSize']),
                                    'transport_hash': previous_fields['FileHash'],
                                    'reused_from': previous_fields['URL']})
    if not records:
        raise ValueError('no signed cache entries')
    if expected is not None:
        require_coverage(expected, store_paths(site))
    manifest = {'schema': 1, 'asset_base': asset_base, 'paths': records}
    if commit is not None:
        manifest['commit'] = commit
    (assets / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    with tarfile.open(assets / 'cache-metadata.tar.gz', 'w:gz') as archive:
        for path in sorted((destination / 'site').rglob('*')):
            if path.is_file():
                archive.add(path, arcname=str(path.relative_to(destination / 'site')), recursive=False)
    return records


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--cache', type=Path)
    inputs.add_argument('--reuse-metadata', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--asset-base', required=True)
    parser.add_argument('--previous-metadata', type=Path)
    parser.add_argument('--base-release')
    args = parser.parse_args()
    if args.reuse_metadata:
        if args.previous_metadata:
            parser.error('--reuse-metadata cannot be combined with --previous-metadata')
        if not args.base_release or not re.fullmatch(r'cache-[A-Za-z0-9._-]+', args.base_release):
            parser.error('--reuse-metadata requires --base-release naming a cache-* release')
    elif args.base_release:
        parser.error('--base-release is only used with --reuse-metadata')
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
    expected = expected_outputs(commit)
    previous = args.reuse_metadata or args.previous_metadata
    records = prepare(args.cache, args.output, args.asset_base, previous, commit=commit, expected=expected)
    if args.reuse_metadata:
        (args.output / 'assets/native-input-proof.json').write_text(json.dumps({
            'schema': 1, 'commit': commit, 'expected': expected, 'native_inputs': [],
            'reused_signed_metadata': True, 'base_release': args.base_release,
        }, indent=2) + '\n')
    print(f'Prepared {len(records)} Nix cache paths')
