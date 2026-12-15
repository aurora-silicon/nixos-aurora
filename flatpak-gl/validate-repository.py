#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Validate complete committed GL extensions before packaging or installation.

Payload checks adapted from aurora-silicon/fedora-aurora at 71a189f2ea45.
"""
import argparse
import configparser
import json
from pathlib import Path
import re
import struct
import subprocess
import tempfile

ID = 'org.freedesktop.Platform.GL.aurora'
# Mesa renames its Vulkan driver; accept either build, preferring the new names.
AURORA_ICD = 'aurora_icd.aarch64.json'
LEGACY_ICD = 'asahi_icd.aarch64.json'
VULKAN_DRIVERS = (('libvulkan_aurora.so', AURORA_ICD),
                  ('libvulkan_asahi.so', LEGACY_ICD))
DRIRC_DEFAULTS = ('00-borealis-defaults.conf', '00-hk-defaults.conf')


def parse_json_dict(path):
    """Return a parsed JSON object from a regular file, or None."""
    path = Path(path)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def is_real_icd_manifest(path):
    """True when path is a Vulkan ICD manifest defining an ICD object."""
    data = parse_json_dict(path)
    return bool(data and isinstance(data.get('ICD'), dict))


def is_shadow_mask_manifest(path):
    """True when path masks GL.default's legacy ICD without defining an ICD."""
    data = parse_json_dict(path)
    return data is not None and 'ICD' not in data and 'file_format_version' not in data


def vulkan_driver(root):
    """Return the (library, ICD manifest) pair the payload's Mesa installed."""
    for library, manifest in VULKAN_DRIVERS:
        if (Path(root) / 'lib' / library).exists() or (Path(root) / 'lib' / library).is_symlink():
            return library, manifest
    raise FileNotFoundError(f'{root}: no Aurora Vulkan driver library')


def supported_branches(sdk_lock=None):
    lock = Path(sdk_lock) if sdk_lock is not None else Path(__file__).with_name('sdk-lock.json')
    branches = tuple(sorted(json.loads(lock.read_text())))
    if not branches:
        raise ValueError('the Flatpak SDK lock must name at least one runtime')
    return branches


def validate_payload(root, commit):
    root = Path(root).resolve()
    if (root / '.aurora-mesa-commit').read_text().strip() != commit:
        raise ValueError('GL payload has the wrong Mesa commit')
    vulkan_library, vulkan_manifest = vulkan_driver(root)
    for name in ('lib/' + vulkan_library, 'lib/libvulkan_lvp.so',
                 'lib/libEGL_mesa.so.0', 'lib/libGLX_mesa.so.0',
                 'lib/libLLVM.so.22.1', 'lib/dri/aurora_dri.so', 'lib/dri/asahi_dri.so',
                 'lib/dri/zink_dri.so', 'lib/dri/swrast_dri.so',
                 'lib/dri/v4l2_request_drv_video.so', 'lib/dri/aurora_drv_video.so',
                 'lib/dri/aurora-agx_drv_video.so', 'lib/dri/asahi_drv_video.so'):
        path = (root / name).resolve(strict=True)
        if not path.is_relative_to(root):
            raise ValueError(f'{name}: symlink escapes the payload')
        with path.open('rb') as stream:
            header = stream.read(20)
        if len(header) != 20 or header[:6] != b'\x7fELF\x02\x01' or struct.unpack('<H', header[18:20])[0] != 183:
            raise ValueError(f'{name}: not an AArch64 ELF library')
    # Only Mesa's own libraries may precede /app/lib. Check the aliases
    # after OSTree export too, so a stale prebuilt repo cannot pass.
    lib = root / 'lib'
    priority = lib / 'mesa'
    gallium = {p.name for p in lib.glob('libgallium*.so*')}
    expected = {'libEGL_mesa.so.0', 'libGLX_mesa.so.0', 'libgbm.so.1'} | gallium
    if not gallium or not priority.is_dir() or priority.is_symlink() or {
        p.name for p in priority.iterdir()
    } != expected:
        raise ValueError('missing or unexpected Mesa priority libraries')
    for name in expected:
        alias = priority / name
        if (not alias.is_symlink() or alias.readlink() != Path('..') / name
                or not alias.is_file() or not alias.resolve().is_relative_to(root)):
            raise ValueError(f'invalid Mesa priority link: {name}')
    for name, expected_library in (
            ('vulkan/icd.d/' + vulkan_manifest, vulkan_library),
            ('vulkan/icd.d/lvp_icd.aarch64.json', 'libvulkan_lvp.so'),
            ('glvnd/egl_vendor.d/50_mesa.json', 'libEGL_mesa.so.0')):
        data = json.loads((root / name).read_text())['ICD']
        library = data['library_path'].removeprefix('/usr/lib/aarch64-linux-gnu/GL/aurora/')
        # The loader can also use the basename with the extension's library path.
        path = root / (library if '/' in library else 'lib/' + library)
        if not path.is_file() or not path.resolve().is_relative_to(root):
            raise ValueError(f'{name}: library_path is absent from the payload')
        if path.resolve() != (root / 'lib' / expected_library).resolve(strict=True):
            raise ValueError(f'{name}: library_path selects the wrong driver')
    if vulkan_manifest == AURORA_ICD:
        mask = root / 'vulkan/icd.d' / LEGACY_ICD
        if mask.is_symlink() or not is_shadow_mask_manifest(mask):
            raise ValueError(f'vulkan/icd.d/{LEGACY_ICD}: must shadow GL.default without defining an ICD')
    drirc = next((root / 'share/drirc.d' / name for name in DRIRC_DEFAULTS
                  if (root / 'share/drirc.d' / name).is_file()), root / 'share/drirc.d' / DRIRC_DEFAULTS[-1])
    defaults = drirc.read_text()
    if 'hk_report_honeykrisp_driver_id' not in defaults:
        raise ValueError('GL payload lacks the DXVK/vkd3d driver-ID defaults')
    blob = (root / 'lib' / vulkan_library).read_bytes()
    expected = f'(git-{commit[:10]}), Borealis'.encode()
    if expected not in blob:
        raise ValueError('GL driverInfo lacks the pinned commit and Borealis name')
    return vulkan_manifest



def validate(repo, commit, checkout=None, *, branches=None):
    """Validate every branch; return the Vulkan ICD manifest name they share."""
    repo = Path(repo).resolve()
    if not re.fullmatch('[0-9a-f]{40}', commit):
        raise ValueError('expected a full Mesa commit')
    if checkout is None:
        def checkout(ref, tree):
            subprocess.run(['ostree', f'--repo={repo}', 'checkout', '--user-mode',
                            ref, str(tree)], check=True)
    manifests = set()
    for branch in supported_branches() if branches is None else branches:
        if (repo / f'aurora-mesa-commit.{branch}').read_text().strip() != commit:
            raise ValueError(f'{branch}: stale repository Mesa stamp')
        ref = f'runtime/{ID}/aarch64/{branch}'
        with tempfile.TemporaryDirectory(prefix='aurora-gl-check-') as tmp:
            tree = Path(tmp) / 'tree'
            checkout(ref, tree)
            metadata = configparser.ConfigParser(interpolation=None)
            metadata.read_string((tree / 'metadata').read_text())
            if (metadata.get('Runtime', 'name') != ID
                    or metadata.get('ExtensionOf', 'ref') != f'runtime/org.freedesktop.Platform/aarch64/{branch}'
                    or metadata.getint('ExtensionOf', 'priority') != 10):
                raise ValueError(f'{branch}: wrong GL extension identity or priority')
            manifests.add(validate_payload(tree / 'files', commit))
        print(f'{ref}: complete AArch64 GL payload, Mesa {commit}')
    # One global override selects the ICD, so every branch must agree on it.
    if len(manifests) != 1:
        raise ValueError(f'GL branches disagree on the Vulkan ICD name: {sorted(manifests)}')
    return manifests.pop()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--sdk-lock', type=Path, help='pinned runtime lock (default: beside this script)')
    args = parser.parse_args()
    validate(args.repo, args.commit, branches=supported_branches(args.sdk_lock))
