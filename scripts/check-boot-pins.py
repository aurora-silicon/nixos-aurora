#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Refuse an image whose boot chain is not the one this checkout pins.

  check-boot-pins.py --system /nix/store/...-nixos-system-... [--edge]
  check-boot-pins.py --boot-bin ESP/m1n1/boot.bin [--boot-bin ...]

The system closure is built from this checkout: U-Boot and the kernel are
compiled from the sources.json archives (overlay.nix, pkgs/kernel.nix), so a
repository serving an older package cannot slip in as it can for an RPM or
deb image. What can still differ is the closure handed to scripts/build-image
(a system built from another checkout, or an older result link) and the
Stage 2 written to the ESP.

--system requires the system's kernel modules to be the pinned kernel's:
modDirVersion is <version>-<commit[:12]> of kernel-aurora (kernel-aurora-edge
with --edge, the kernel an Edge system builds).

--boot-bin reads the U-Boot banner from a composed Stage 2 (the gzip members
after aura and the device trees) and requires its -g<commit> (the source key
overlay.nix puts in U-Boot's .scmversion) to be the uboot-aurora commit in
sources.json.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import sys
import zlib

ROOT = Path(__file__).resolve().parents[1]
UBOOT_COMMIT = re.compile(r'-g([0-9a-f]{7,40})(?![0-9a-zA-Z])')
# U-Boot's version banner (include/version.h), as fedora-aurora's bootchain.py
# reads it: U_BOOT_VERSION, then the build date, time and zone.
UBOOT_BANNER = re.compile(rb'U-Boot (\d{4}\.\d{2}[^\0()]*) \(([A-Z][a-z]{2} [ 0-9]\d \d{4} - \d{2}:\d{2}:\d{2}) ([+-]\d{4})\)')


class Mismatch(Exception):
    pass


def bootchain(repo=ROOT):
    spec = importlib.util.spec_from_file_location('bootchain', repo / 'stage2/bootchain.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pins(repo=ROOT):
    return json.loads((repo / 'sources.json').read_text())


def pinned_uboot_commit(repo=ROOT):
    return pins(repo)['uboot-aurora']['commit']


def pinned_kernel_release(edge=False, repo=ROOT):
    """modDirVersion pkgs/kernel.nix gives the pinned kernel."""
    pin = pins(repo)['kernel-aurora-edge' if edge else 'kernel-aurora']
    return f"{pin['version']}-{pin['commit'][:12]}"


def check_system(system, edge=False, repo=ROOT):
    want = pinned_kernel_release(edge, repo)
    modules = Path(system) / 'kernel-modules/lib/modules'
    if not modules.is_dir():
        raise Mismatch(f'{system} has no kernel modules')
    have = sorted(path.name for path in modules.iterdir())
    if have != [want]:
        name = 'kernel-aurora-edge' if edge else 'kernel-aurora'
        raise Mismatch(f"{system} carries kernel {', '.join(have) or 'none'}, "
                       f'but sources.json pins {name} {want}')
    return want


def uboot_version(uboot):
    match = UBOOT_BANNER.search(uboot or b'')
    return match[1].decode('ascii', 'replace') if match else None


def gzip_members(data, start):
    """Every gzip member from `start` on, decompressed, until the data ends."""
    out = []
    while data[start:start + 2] == b'\x1f\x8b':
        stream = zlib.decompressobj(wbits=31)
        try:
            out.append(stream.decompress(data[start:]))
        except zlib.error:
            break
        if not stream.eof:
            break
        start = len(data) - len(stream.unused_data)
    return out


def stage2_uboot_version(image, chain=None):
    """The U-Boot banner version in a composed Stage 2, or None."""
    chain = chain or bootchain()
    trees = chain.stage2_dtbs(image)
    if not trees:
        return None
    blob = b''.join(trees)
    offset = image.find(blob)
    if offset < 0:
        return None
    for member in gzip_members(image, offset + len(blob)):
        version = uboot_version(member)
        if version:
            return version
    return None


def check_boot_bin(path, repo=ROOT, chain=None):
    pinned = pinned_uboot_commit(repo)
    version = stage2_uboot_version(Path(path).read_bytes(), chain)
    if version is None:
        raise Mismatch(f'{path} carries no U-Boot banner after its device trees')
    match = UBOOT_COMMIT.search(version)
    if not match:
        raise Mismatch(f'{path}: U-Boot {version} names no source commit')
    if not pinned.startswith(match[1]):
        raise Mismatch(f'{path}: U-Boot {version} was built from {match[1]}, '
                       f'but sources.json pins uboot-aurora {pinned[:12]}')
    return version


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--system', help='the NixOS system closure the image installs')
    parser.add_argument('--edge', action='store_true', help='Edge system: its kernel is kernel-aurora-edge')
    parser.add_argument('--boot-bin', action='append', default=[], help="a Stage 2 on the image's ESP")
    args = parser.parse_args(argv)
    if not args.system and not args.boot_bin:
        parser.error('--system or --boot-bin required')
    try:
        if args.system:
            print(f'boot pins: {args.system} carries kernel {check_system(args.system, args.edge)}')
        for path in args.boot_bin:
            print(f'boot pins: {path} carries U-Boot {check_boot_bin(path)}')
    except (Mismatch, OSError, KeyError, ValueError) as error:
        print(f'boot pins: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
