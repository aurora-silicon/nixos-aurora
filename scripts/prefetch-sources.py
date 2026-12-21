#!/usr/bin/env python3
"""Place pinned source archives in the Nix store before a build.

fetchurl's outputs are fixed-output paths: their store path depends only on
the name and the SHA-256, so an archive added with `nix-store --add-fixed`
under the same name is exactly the path the build would fetch. This lets CI
take archives from the verified source cache (or codeload, with backoff that
honours Retry-After) instead of fetchurl's three quick retries, which fail on
codeload rate limits. Every archive is checked against sources.json first.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / 'scripts'))
import updatelib as lib  # noqa: E402

MIRROR = 'https://github.com/aurora-silicon/nixos-aurora/releases/download/source-cache'
# Flake package -> sources it fetches with fetchurl.
NEEDS = {
    'sep': [],  # helpers vendored in this Git source
    'plymouth': [],  # nixpkgs release with local patches
    'plymouth-theme-aurora': [],  # theme and artwork are vendored in this Git source
    'logos': [],  # licensed artwork is vendored in this Git source
    'kernel': ['kernel-aurora', 'bindgen'],
    'kernel-edge': ['kernel-aurora-edge', 'bindgen'],
    'bindgen': ['bindgen'],
    'userpages': ['kernel-aurora'],
    'userpages-edge': ['kernel-aurora-edge'],
    'fex': ['fex-emu'],
    'steam': ['aurora-steam-native'],
    'proton': ['proton', 'fex-emu', 'aurora-steam-native'],
    'aura': ['aura'],
    'uboot': ['uboot-aurora'],
    'mesa': ['mesa-aurora'],
    'rusticl': ['mesa-aurora'],
    'lavapipe': ['mesa-aurora'],
    'graphics': ['mesa-aurora'],
    'fex-mesa': ['mesa-aurora'],
    'flatpak-gl': ['mesa-aurora'],
    'mesa-edge': ['mesa-aurora-edge'],
    'rusticl-edge': ['mesa-aurora-edge'],
    'lavapipe-edge': ['mesa-aurora-edge'],
    'fex-mesa-edge': ['mesa-aurora-edge'],
    'flatpak-gl-edge': ['mesa-aurora-edge'],
    'alsa-utils': ['alsa-utils'],
    'pipewire': [],  # nixpkgs' pinned release, with the local patches
    'firefox': [],  # nixpkgs' pinned release, with the RDD V4L2 Request patch
    'audio': ['aurora-audio'],
    'ucm': ['alsa-ucm-conf-aurora'],
    'firstboot': ['aurora-firstboot'],
    'power-budget': ['aurora-firstboot'],  # same aurora-platform archive
    'power-profiles-daemon': [],  # nixpkgs' pinned release with local patches
    'secboot': ['aurora-secboot'],
    'cec': ['aurora-cec'],
    'libinput': [],  # overlay.nix pins both the release and patch archive directly
    'libfprint': ['libfprint'],
    'fprintd': [],  # nixpkgs' pinned release, with the local companion patch
    'avd-fw': ['avd-fw'],
    'libva-v4l2-request-avd': ['libva-v4l2-request-avd'],
    'omarchy-ane-tools': ['omarchy-ane-tools'],
    'mil-hwx-compiler': ['mil-hwx-compiler'],
    'upower': ['upower-aurora'],
    'speakerguardd-v2': ['speakerguardd-v2'],
    'speaker-upgrade': ['aurora-speaker-upgrade', 'speakerguardd-v2'],
    'speaker-stack': [],  # vendored in this Git source
    'wifi-firmware': ['aurora-wifi-firmware'],
    'mutter': [],
    'iio-sensor-proxy': [],  # nixpkgs' pinned release, with the local patch
    'gnome-settings-daemon': [],  # nixpkgs' pinned release, with the local patch
    'gnome-control-center': [],  # nixpkgs' pinned release, with the local patch
    'gnome-shell': [],  # nixpkgs' pinned release, with the local patch
    'gnome-initial-setup': [],  # nixpkgs' pinned release, with Aurora vendor config
    'gnome-topbar': [],  # vendored in this Git source
    'fwupd': [],  # nixpkgs' pinned release, with the local patch
    'kwin': [],  # nixpkgs' pinned release, with the local patch
    'kinfocenter': [],  # nixpkgs' pinned release, with the local patch
    'ksystemstats': [],  # nixpkgs' pinned release, with the local patch
    'plasma-login-manager': [],  # nixpkgs' pinned release, with the local patch
    'plasma-setup': [],  # nixpkgs' pinned release, with the local patches
    'plasma-workspace': [],  # nixpkgs' pinned release, rebuilt against Aurora overlay deps
    'discover': [],  # nixpkgs' pinned release, rebuilt against Aurora fwupd
    'plasma-desktop': [],  # nixpkgs' pinned release, with the local patch
    'bluedevil': [],  # nixpkgs' pinned release, rebuilt against Aurora overlay deps
    'kdeplasma-addons': [],  # nixpkgs' pinned release, rebuilt against Aurora kwin
    'plasma-browser-integration': [],  # nixpkgs' pinned release, rebuilt against Aurora overlay deps
    'plasma-pa': [],  # nixpkgs' pinned release, rebuilt against Aurora overlay deps
    'powerdevil': [],  # nixpkgs' pinned release, rebuilt against Aurora overlay deps
    'print-manager': [],  # nixpkgs' pinned release, rebuilt against Aurora overlay deps
    'xdg-desktop-portal-kde': [],  # nixpkgs' pinned release, rebuilt against Aurora overlay deps
    'udisks': [],  # nixpkgs' pinned release, with the local patch
    'networkmanager': [],  # nixpkgs' pinned release, rebuilt against Aurora overlay deps
    'xdg-desktop-portal-gtk': [],  # nixpkgs' pinned release, rebuilt against Aurora overlay deps
    'lsp-plugins': [],  # nixpkgs' pinned release, with the local patch
    'nqptp': [],  # nixpkgs' pinned release, with the local patch
    'docker': [],  # nixpkgs' pinned release, with the local engine patch
    'bankstown': ['bankstown'],
    'neo-platform': ['aurora-neo-platform-config'],
    'aurora-bless': ['aurora-bless'],
    'aurora-stub-tools': ['aurora-stub-tools', 'aurora-stub-tools/aurora-installer'],
    'camera-denoise': ['camera-denoise'],
    'camera-denoise-framing': ['camera-denoise'],
    'kbd-light': ['kbd-light'],
    'panel-nits': ['aurora-bless'],
    'nvram': ['aurora-bless'],
    'btsync': ['aurora-bless'],
    'wifisync': ['aurora-bless'],
    'diag': ['aurora-diag'],
    'fido': ['aurora-fido'],
    'sep-sk': ['aurora-sep-sk'],
    'sep-luks': ['aurora-sep-luks'],
    'sep-host-state': ['aurora-sep-host-state'],
    'omdrop-awdl': ['omdrop-awdl', 'omdrop-awdl/omdrop-plugin'],
    'xart': ['aurora-xart'],
}


def archives():
    """{source key: (store name, urls, sha256)} as overlay.nix fetches them."""
    pins = json.loads((ROOT / 'sources.json').read_text())
    mirror = os.environ.get('AURORA_SOURCE_MIRROR', MIRROR).rstrip('/')
    result = {}
    for key, pin in pins.items():
        # FEX's recipe calls its main fetchurl archive fex, while the shared
        # mirror tracks the source key fex-emu. Both names must stay exact.
        prefix = "fex" if key == "fex-emu" else key.removesuffix('-edge')
        name = f'{prefix}-{pin["commit"]}.tar.gz'
        mirror_name = pin.get('archive_file', f'{key}-{pin["commit"]}.tar.gz')
        result[key] = (name, ([f'{mirror}/{mirror_name}'] if mirror and pin.get('redistribute_source', True) else []) + [pin['source_url']], pin['sha256'])
    for key, record in pins.items():
        for dependency, pin in record.get('extra_sources', {}).items():
            name = pin["archive_file"] if "archive_file" in pin else f'{dependency}-{pin["commit"]}.tar.gz'
            result[f'{key}/{dependency}'] = (name, [pin['source_url']], pin['sha256'])
    bindgen = json.loads((ROOT / 'bindgen/sources.json').read_text())
    name = f'rust-bindgen-{bindgen["version"]}.tar.gz'
    result['bindgen'] = (name, ([f'{mirror}/{name}'] if mirror else []) + [bindgen['source_url']],
                         bindgen['source_sha256'])
    proton = json.loads((ROOT / 'pkgs/proton/sources.json').read_text())
    for key, record in proton['archives'].items():
        result[f'proton/{key}'] = (record['name'], [record['url']], lib.hex_from_sri(record['hash']))
    return result


def select_sources(packages, known):
    if not packages:
        return sorted(known)
    unknown = set(packages) - NEEDS.keys()
    if unknown:
        raise ValueError('Unknown flake packages: ' + ', '.join(sorted(unknown)))
    selected = {key for package in packages for key in NEEDS[package]}
    # Submodules and companion archives are pinned under their parent source.
    selected.update(key for key in known if key.partition('/')[0] in selected)
    return sorted(key for key in selected if key in known)


def prefetch(key, archive, temporary, token):
    name, urls, digest = archive
    store = subprocess.check_output(
        ['nix-store', '--print-fixed-path', 'sha256', digest, name], text=True,
    ).strip()
    if subprocess.run(
        ['nix-store', '--check-validity', store],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ).returncode == 0:
        return f'{key}: {store} (already in the Nix store)'

    # Separate working directories preserve the archive basename even when two
    # pins use the same name. Only the verified file enters the store.
    with tempfile.TemporaryDirectory(dir=temporary) as directory:
        path = Path(directory) / name
        used = lib.download(urls, path, sha256=digest, token=token)
        imported = subprocess.check_output(
            ['nix-store', '--add-fixed', 'sha256', str(path)], text=True,
        ).strip()
    if imported != store:
        raise ValueError(f'{key}: expected {store}, imported {imported}')
    return f'{key}: {store} (from {used})'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('packages', nargs='*', help='flake packages about to be built (default: every source)')
    parser.add_argument('--jobs', type=int, choices=range(1, 9), default=1,
                        help='maximum concurrent archive imports (default: 1)')
    args = parser.parse_args()
    known = archives()
    try:
        wanted = select_sources(args.packages, known)
    except ValueError as error:
        parser.error(str(error))
    token = os.environ.get('GH_TOKEN')
    # Edge and Testing can share a fixed-output archive and fetch it once.
    archives_by_identity = {}
    for key in wanted:
        name, _, digest = known[key]
        archives_by_identity.setdefault((name, digest), key)
    with tempfile.TemporaryDirectory(prefix='aurora-prefetch-') as temporary, \
            ThreadPoolExecutor(max_workers=args.jobs) as workers:
        for result in workers.map(lambda key: prefetch(key, known[key], temporary, token),
                                  archives_by_identity.values()):
            print(result, flush=True)


if __name__ == '__main__':
    main()
