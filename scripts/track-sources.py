#!/usr/bin/env python3
"""Propose NixOS source-pin updates for tracked upstream branches.

`plan` is read-only with respect to GitHub: it writes a patch and a result
record under --output. `open-pr`, `merge` and `mirror` act on GitHub with the
workflow token. sources.json carries the fetchurl hash in SRI form
(`nix_hash`), computed from the same verified archive bytes as `sha256`.
See docs/updates.md.
"""
from pathlib import Path
import configparser
import hashlib
import os
import json
import re
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import trackerlib as tl  # noqa: E402
import updatelib as lib  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
NIX = True
# Source key -> the flake package the CI matrix builds.
RECIPES = {'kernel-aurora': 'kernel', 'aura': 'aura', 'mesa-aurora': 'mesa',
           'fex-emu': 'fex', 'aurora-steam-native': 'steam',
           'speakerguardd-v2': 'speakerguardd-v2',
           'aurora-speaker-upgrade': 'speaker-upgrade', 'camera-denoise': 'camera-denoise'}
KINDS = {'kernel-aurora': 'kernel', 'mesa-aurora': 'mesa'}
CI_WORKFLOWS = ['checks.yml']
PATCH_PATHS = [r'sources\.json', r'kernel/provenance\.json', r'kernel/config',
               r'locks/aura\.Cargo\.lock', r'locks/speakerguardd-v2\.Cargo\.lock']
# Files that record a source commit outside sources.json.
COMMIT_FILES = {'kernel-aurora': ['kernel/provenance.json'], 'aura': [], 'mesa-aurora': [],
                'fex-emu': [], 'aurora-steam-native': [],
                'speakerguardd-v2': [], 'aurora-speaker-upgrade': [], 'camera-denoise': []}
# Where each Rust source's lock comes from inside its archive.
CARGO_LOCKS = {
    'aura': ('rust/Cargo.lock', 'locks/aura.Cargo.lock'),
    'speakerguardd-v2': ('Cargo.lock', 'locks/speakerguardd-v2.Cargo.lock'),
}


def is_hex(value, digits):
    return isinstance(value, str) and re.fullmatch(f'[0-9a-f]{{{digits}}}', value) is not None


def fetch_source(item, source, sha256=None):
    """Download another source that moves with this item; one without a verified tree needs review."""
    if not is_hex(source['new'], 40):
        raise ValueError(f'{source["key"]}: expected a full commit SHA')
    info = tl.prepare_source(source, Path(item['archive_path']).parent,
                             os.environ.get('GITHUB_REPOSITORY', 'aurora-silicon/nixos-aurora'),
                             token=os.environ.get('GH_TOKEN'))
    if sha256 not in (None, info['sha256']):
        raise ValueError(f'{source["key"]}: the archive does not match its recorded checksum')
    if not info['tree_verified']:
        item.setdefault('needs_review', []).append(f'{source["key"]}: {info.get("tree_note", "archive tree mismatch")}')
    return info


def refresh_fex_submodules(root, item):
    """Resolve the selected gitlinks before admitting a new FEX parent pin."""
    path = root / 'sources.json'
    pins = json.loads(path.read_text())
    parent = pins['fex-emu']
    slug = lib.repository_slug(parent['repository'])
    tree = lib.gh_api(f'repos/{slug}/git/trees/{item["new"]}?recursive=1')
    if tree.get('truncated'):
        raise ValueError('FEX git tree response was truncated')
    gitlinks = {entry['path']: entry['sha'] for entry in tree['tree']
                if entry.get('mode') == '160000' and entry.get('type') == 'commit'}
    modules = configparser.ConfigParser(interpolation=None)
    modules.read_string(lib.read_members(item['archive_path'], ['.gitmodules'])['.gitmodules'].decode())
    repositories = {modules[section]['path']: modules[section]['url'] for section in modules.sections()}
    refreshed = {}
    notes = []
    for name, old in parent['extra_sources'].items():
        source_path = old['path']
        commit = gitlinks[source_path]
        repository = lib.repository_slug(repositories[source_path])
        if repository != lib.repository_slug(old['repository']):
            raise ValueError(f'{name}: submodule repository changed; review it explicitly')
        pin = dict(old)
        if commit != old['commit']:
            info = fetch_source(item, {'key': name, 'repository': repository, 'new': commit})
            pin.update(commit=commit, source_url=info['source_url'], archive_root=info['archive_root'],
                       sha256=info['sha256'], nix_hash=info['nix_hash'])
            notes.append(f'FEX {name}: {old["commit"][:12]} -> {commit[:12]}')
        refreshed[name] = pin
    parent.update(extra_sources=refreshed, submodules_commit=item['new'])
    path.write_text(json.dumps(pins, indent=2) + '\n')
    return notes


def refresh_kernel_config(root, item):
    """kernel/config is the configuration of the shared build; NixOS reads its options at evaluation."""
    payload = item['payload']
    path = Path(item['archive_path']).parent / f'kernel-dist-{payload["payload_release"]}.tar.xz'
    lib.download([payload['payload_url']], path, sha256=payload['payload_sha256'], token=os.environ.get('GH_TOKEN'))
    config = lib.read_members(path, ['config'])['config']
    (root / 'kernel/config').write_bytes(config)
    provenance = json.loads((root / 'kernel/provenance.json').read_text())
    provenance['config_upstream'].update(release=f'dist-{payload["payload_release"]}',
                                         config_sha256=hashlib.sha256(config).hexdigest())
    (root / 'kernel/provenance.json').write_text(json.dumps(provenance, indent=2) + '\n')


def updated_apfs(root, item):
    """Move apfs to the commit the shared kernel was built with; a source build links the same module."""
    record = '.github/kernel-dist/apfs.json'
    wanted = json.loads(lib.read_members(item['archive_path'], [record]).get(record, b'null'))
    if not (isinstance(wanted, dict) and is_hex(wanted.get('commit'), 40) and is_hex(wanted.get('sha256'), 64)):
        raise ValueError(f'apfs: the kernel has no full commit and checksum in {record}')
    pins = tl.load_pins(root)
    old = pins['apfs']
    if wanted['commit'] == old['commit']:
        if wanted['sha256'] != old['sha256']:
            raise ValueError('apfs: the kernel records another checksum for the same commit')
        return None, []
    source = {'key': 'apfs', 'repository': lib.repository_slug(old['repository']), 'new': wanted['commit']}
    info = fetch_source(item, source, wanted['sha256'])
    note = (f'apfs {old["commit"][:12]} -> {wanted["commit"][:12]}; '
            'refresh cargoHash in pkgs/apfs-engine.nix if its Cargo.lock changed')
    tl.update_pin(pins, 'apfs', source, info)
    return pins, [note]


def update_recipe(root, item, today):
    key = item['key']
    notes = []
    if key == 'kernel-aurora':
        # Everything that can fail comes before the first write.
        pins, notes = updated_apfs(root, item)
        refresh_kernel_config(root, item)
        if pins:
            tl.write_pins(root, pins)
    for name in COMMIT_FILES[key]:
        path = root / name
        path.write_text(tl.replace_commit(path.read_text(), item['old'], item['new']))
    if key in CARGO_LOCKS:
        inner, target = CARGO_LOCKS[key]
        found = lib.read_members(item['archive_path'], [inner])
        if inner not in found:
            item.setdefault('needs_review', []).append(f'the archive has no {inner}')
        else:
            new_lock = found[inner].decode()
            old_lock = (root / target).read_text()
            if new_lock != old_lock:
                (root / target).write_text(new_lock)
                notes.append(f'{target} updated from the archive')
                if tl.cargo_git_sources(new_lock) != tl.cargo_git_sources(old_lock):
                    item.setdefault('needs_review', []).append(
                        f'git dependencies changed; update importCargoLock outputHashes for {key}')
    if key == 'fex-emu':
        try:
            notes.extend(refresh_fex_submodules(root, item))
        except (OSError, ValueError, RuntimeError, KeyError, configparser.Error) as error:
            # The recipe refuses a parent whose gitlinks were not refreshed.
            item.setdefault('needs_review', []).append(f'FEX submodule refresh failed: {error}')
    if key == 'aura':
        # A release label belongs to the commit it was tagged on, not to the next one.
        path = root / 'sources.json'
        pins = json.loads(path.read_text())
        if pins['aura'].pop('release_tag', None) is not None:
            path.write_text(json.dumps(pins, indent=2) + '\n')
    if item.get('version_changed') and item.get('previous_version'):
        notes.append(f'version {item["previous_version"]} -> {item["version"]}')
    return notes


def extra_archives():
    """The bindgen archive is pinned in bindgen/sources.json; mirror it too."""
    import json
    manifest = json.loads((ROOT / 'bindgen/sources.json').read_text())
    return {f'rust-bindgen-{manifest["version"]}.tar.gz': (manifest['source_url'], manifest['source_sha256'])}


def run_checks(root):
    subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests'], cwd=root, check=True)


def ci_inputs(packages):
    packages = set(packages)
    if 'mesa' in packages:
        # All graphics outputs consume the same pin. A tracker change
        # must build the runtime payloads too, even with an explicit matrix.
        packages.update(('fex-mesa', 'flatpak-gl', 'rusticl', 'lavapipe', 'graphics'))
    return {'checks.yml': {'packages': ' '.join(sorted(packages))}}


if __name__ == '__main__':
    tl.main(sys.modules[__name__])
