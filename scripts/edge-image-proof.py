#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Record the boot kernel and native Mesa in a sealed NixOS Edge image."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import shlex

import edgelib
from cache_inputs import STORE_PATH, nar_hashes

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('basics', ROOT / 'scripts/check-basics.py')
basics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(basics)
PROFILES = ('nixos-kde', 'nixos-gnome', 'nixos-minimal')


def digest(path):
    if not path.is_file() or not path.stat().st_size:
        raise ValueError(f'missing installed image file: {path}')
    with path.open('rb') as stream:
        return 'sha256:' + hashlib.file_digest(stream, 'sha256').hexdigest()


def check_channel(image, snapshot):
    flake = image.text('/etc/nixos/flake.nix') or ''
    machine = image.text('/etc/nixos/machine.nix') or ''
    lock = json.loads(image.text('/etc/nixos/flake.lock') or '{}')
    node = lock['nodes'][lock['nodes'][lock['root']]['inputs']['aurora']]
    owner, repo = edgelib.REPOSITORY.split('/')
    github = {'owner': owner, 'repo': repo, 'type': 'github'}
    if (f'inputs.aurora.url = "{edgelib.FEED}";' not in flake
            or 'aurora.edge.enable = true;' not in machine
            or node['original'] != {**github, 'ref': 'channel-edge'}
            or not all(node['locked'].get(key) == value for key, value in {**github, 'rev': snapshot}.items())):
        raise ValueError('the installed configuration does not follow Edge with this snapshot locked')


def boot_kernel(image, package):
    kernel = image.path(f'{image.system}/kernel')
    package_root = image.root / package.lstrip('/')
    if not kernel.is_relative_to(package_root):
        raise ValueError('the NixOS generation kernel is not from the expected Edge package')
    # NixOS GRUB copies /nix/store/HASH-linux/Image as /kernels/HASH-linux-Image.
    store_name = kernel.relative_to(image.root / 'nix/store').as_posix()
    grub_path = '/kernels/' + store_name.replace('/', '-')
    init = 'init=/' + image.path(f'{image.system}/init').relative_to(image.root).as_posix()
    config = image.text('/boot/grub/grub.cfg') or ''
    # With a separate /boot, NixOS GRUB names the file on the drive its search
    # found: ($drive1)//kernels/HASH-linux-Image (check-basics resolves that search).
    # aurora-harden-grub replaces the search for /boot with set drive1="$aurora_boot".
    drives = set(re.findall(r'--set=(drive\d+)\b', config)
                 + re.findall(r'^\s*set (drive\d+)="\$aurora_boot"$', config, re.MULTILINE))

    def boot_file(word):
        match = re.fullmatch(r'\(\$(drive\d+)\)(/.*)', word)
        if match is None:
            return word
        return '/' + match[2].lstrip('/') if match[1] in drives else None

    entries = [line.split() for line in config.splitlines() if re.match(r'^\s*linux\s', line)]
    if not entries or any(boot_file(entry[1]) != grub_path or init not in entry[2:] for entry in entries):
        raise ValueError('GRUB does not boot the Edge generation and its packaged kernel')
    installed = digest(image.path('/boot' + grub_path))
    if installed != digest(kernel):
        raise ValueError('the kernel copied to /boot differs from the Edge kernel package')
    return installed


def mesa_dso(image, package, closure):
    # Use the generation's tmpfiles rule that creates /run/opengl-driver.
    # DRI and Vulkan consumers get their native drivers through this tree.
    rules = image.text(f'{image.etc}/tmpfiles.d/graphics-driver.conf') or ''
    entries = [row for line in rules.splitlines() if (row := shlex.split(line, comments=True))
               and row[:2] == ['L+', '/run/opengl-driver']]
    if len(entries) != 1 or len(entries[0]) != 7 or entries[0][-1] not in closure:
        raise ValueError('the NixOS generation has no graphics driver tree in its closure')
    driver_tree = entries[0][-1]
    # Mesa renames its Vulkan driver to aurora; prove whichever name the package ships.
    lib, icd = next(((f'lib/libvulkan_{name}.so', f'{name}_icd.aarch64.json') for name in ('aurora', 'asahi')
                     if image.path(f'{package}/lib/libvulkan_{name}.so').is_file()),
                    ('lib/libvulkan_asahi.so', 'asahi_icd.aarch64.json'))
    dso = image.path(f'{driver_tree}/{lib}')
    packaged = image.path(f'{package}/{lib}')
    if dso != packaged or not dso.is_relative_to(image.root / package.lstrip('/')):
        raise ValueError('the active graphics driver tree does not use the expected Edge Mesa')
    manifest = json.loads(image.text(f'{driver_tree}/share/vulkan/icd.d/{icd}') or '{}')
    if manifest.get('ICD', {}).get('library_path') != f'{package}/{lib}':
        raise ValueError('the Vulkan manifest does not load the packaged Edge Mesa driver')
    return digest(dso)


def proof(root, system, profile, snapshot, expected, closure, sources):
    if profile not in PROFILES or not edgelib.HEX40.fullmatch(snapshot):
        raise ValueError('expected a NixOS Edge profile and full Git commit')
    if (set(expected) != {'system', 'kernel', 'mesa'} or expected['system'] != system
            or not all(STORE_PATH.fullmatch(path) and path in closure for path in expected.values())):
        raise ValueError('the installed system closure does not match the evaluated Edge profile and packages')
    image = basics.Root(Path(root).resolve(strict=True), system)
    if image.path('/nix/var/nix/profiles/system') != image.root / system.lstrip('/'):
        raise ValueError('the image system profile does not select the Edge generation')
    check_channel(image, snapshot)
    pair = edgelib.packaged_sources(sources)
    packages = {name: expected[name] for name in ('kernel', 'mesa')}
    for package, name, marker in (
        ('kernel', 'linux', 'aurora-source-commit'),
        ('mesa', 'mesa', '.aurora-mesa-commit'),
    ):
        if (image.text(f'{packages[package]}/{marker}') or '').strip() != pair[name]['revision']:
            raise ValueError(f'the installed {package} does not carry the pinned Edge revision')
    return {'schema': 2, 'distribution': 'nixos', 'profile': profile, 'channel': 'edge',
            'snapshot': snapshot, 'feed': edgelib.FEED, 'packaged_sources': pair, 'packages': packages,
            'files': {'kernelImageSHA256': boot_kernel(image, packages['kernel']),
                      'mesaDsoSHA256': mesa_dso(image, packages['mesa'], closure)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--system', required=True)
    parser.add_argument('--profile', choices=PROFILES, required=True)
    parser.add_argument('--snapshot', required=True)
    parser.add_argument('--expected', required=True)
    parser.add_argument('--closure', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    record = proof(args.root, args.system, args.profile, args.snapshot, json.loads(args.expected),
                   nar_hashes(json.loads(args.closure.read_text())), json.loads((ROOT / 'sources.json').read_text()))
    args.output.write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')


if __name__ == '__main__':
    main()
