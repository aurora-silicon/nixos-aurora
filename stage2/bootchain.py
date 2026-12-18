#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Fail-closed Stage 2 updates. Only the shell entry point mounts the ESP.

Kernel packages declare the DT ABI generation their trees use and require.
An older retained generation cannot boot with a newer shared tree generation.

Stage 2 is written only to the file this boot shows Stage 1 loads, and never
with an aura older than the running Stage 2 (fedora-aurora#452).
"""
import argparse
import errno
import functools
import glob
import fnmatch
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import zlib
from datetime import datetime, timezone


class Refused(RuntimeError):
    pass


NETLINK_KOBJECT_UEVENT = 15
# How long the deferred-probe list must stay empty, with no uevent, before a
# device that left it unbound is taken to have finished probing.
PROBE_QUIET_SECONDS = 5


# aura's version tags (aura's version.sh): its VERSION, then -<count>-g<commit>
# or -g<commit> off a release tag and -dirty. A point release such as 1.0.0b13.1
# follows its beta.
AURA_TAG = re.compile(r'(?:aura[- v]?)?v?(\d+)\.(\d+)\.(\d+)(?:b(\d+))?(?:\.(\d+))?'
                      r'(?:-(?:([0-9]+)-)?(g[0-9a-f]+))?(?:-dirty)?')
TRIAL_STAGE1 = (1, 0, 0, 0, 4, 0, 0)       # aura-try
RECORDING_STAGE1 = (1, 0, 0, 0, 12, 0, 0)  # records the image it loads (aura secboot.c)


def _aura_parts(version, aura=False):
    match = AURA_TAG.fullmatch(version or '')
    if not match or (match[4] is None and not aura and
                     not version.startswith(('aura', '1.0.0', 'v1.0.0'))):
        return None
    major, minor, patch = map(int, match.group(1, 2, 3))
    beta = match[4]
    base = (major, minor, patch, 0 if beta is not None else 1,
            int(beta or 0), int(match[5] or 0))
    if match[6] is not None:
        return base, int(match[6]), False
    if match[7] is not None:
        return base, None, True
    return base, 0, False


def aura_release(version, aura=False):
    """An aura release as a tuple that sorts as releases do, or None.

    1.0.0b13 < 1.0.0b13-10-g... < 1.0.0b13-50-g... < 1.0.0b13.1 < 1.0.0 < 1.0.1b1.
    An uncounted build (-g<commit>, -dirty) has build count 0 in this tuple, so
    two uncounted builds of one release stay unordered while builds carrying
    the commit count since the release tag (-<N>-g<commit>) sort in commit
    order. Unless `aura` says the version is aura's, one without a beta number
    counts only when it starts with aura or 1.0.0: Asahi's m1n1 (1.4.x, 1.6.1)
    uses other numbers for other code.
    """
    parts = _aura_parts(version, aura=aura)
    if parts is None:
        return None
    base, count, _uncounted = parts
    return (*base, count or 0)


def aura_is_older(candidate, running, running_aura=False):
    """True when `candidate` is strictly older than `running`.

    Compares the base release first. Within one base release, commit counts
    (-<N>-g<commit>) order counted post-tag builds against each other and above
    the exact release tag, while an uncounted development build (-g<commit>,
    such as one built from an extracted source archive without git history) has
    unknown commit distance and is not treated as older than a counted build of
    the same base release.
    """
    old = _aura_parts(running, aura=running_aura)
    new = _aura_parts(candidate or '', aura=True)
    if old is None or new is None:
        return False
    old_base, old_count, old_uncounted = old
    new_base, new_count, new_uncounted = new
    if new_base != old_base:
        return new_base < old_base
    if old_uncounted or new_uncounted:
        return False
    return new_count < old_count


def aura_tag(image):
    """The version an aura image was built as: the text after its ##aura_ver## marker (aura's main.c)."""
    start = image.find(b'##aura_ver##')
    if start < 0:
        return None
    start += len(b'##aura_ver##')
    end = image.find(b'\0', start, start + 129)
    tag = image[start:end] if end >= 0 else b''
    return tag.decode('ascii') if re.fullmatch(rb'[A-Za-z0-9._+-]+', tag) else None


def loaded_digest(image):
    """SHA-256 of what a loading aura stage measures: the image before its aura_sig trailer, if any."""
    if len(image) >= 16 and image[-8:] == b'AURSIGT1':
        offset = int.from_bytes(image[-16:-8], 'little')
        if offset < len(image) - 16 and image[offset:offset + 8] == b'aura_sig':
            image = image[:offset]
    return hashlib.sha256(image).hexdigest()


class Tree(dict):
    def __init__(self):
        super().__init__()
        self.boards = {}

    def proof(self, board):
        if board is None:
            return dict(self)
        return {name: data for name, data in self.items() if board in self.boards[name]}


FDT_MAGIC = b'\xd0\x0d\xfe\xed'
# FDT structure block tokens
FDT_BEGIN_NODE, FDT_END_NODE, FDT_PROP, FDT_NOP, FDT_END = 1, 2, 3, 4, 9


def stage2_dtbs(image):
    """The device trees of a composed Stage 2: aura, the trees, then U-Boot's gzip stream.

    The aura in front of the trees can be an older build than the installed
    one, so its length is unknown. The trees start at the first FDT magic
    from which whole FDTs lead exactly to the gzip header.
    """
    start = image.find(FDT_MAGIC)
    while start >= 0:
        blobs, offset = [], start
        while image[offset:offset + 4] == FDT_MAGIC:
            size = int.from_bytes(image[offset + 4:offset + 8], 'big')
            if size < 40 or offset + size > len(image):
                break
            blobs.append(image[offset:offset + size])
            offset += size
        if blobs and image[offset:offset + 2] == b'\x1f\x8b':
            return blobs
        start = image.find(FDT_MAGIC, start + 1)
    return []


# U-Boot's version banner (include/version.h): U_BOOT_VERSION, then the build
# date and time from U_BOOT_DATE/U_BOOT_TIME/U_BOOT_TZ.
UBOOT_BANNER = re.compile(rb'U-Boot (\d{4}\.\d{2}[^\0()]*) \(([A-Z][a-z]{2} [ 0-9]\d \d{4} - \d{2}:\d{2}:\d{2}) ([+-]\d{4})\)')
# The source key Aurora's U-Boot packages put in that version (U-Boot's
# .scmversion): the source commit's UTC commit time, then the commit.
# Build times do not order sources: two distributions build one commit
# hours apart, and an old commit can be built after a new one.
UBOOT_SOURCE = re.compile(r'-aurora-src\.(\d{14})(?:-g([0-9a-f]{7,40}))?(?![0-9a-zA-Z])')


# Sources of the U-Boot images built before the key, whose banner is no
# source: aurora-silicon/u-boot commits that distributions or installers built
# (found by the -g<commit> in a git build's version) with their UTC commit times,
# and published images without a commit in the version, by sha256.
UNKEYED_UBOOT_COMMITS = {
    '0cb6fed6a10512d1013a4a80b6d83c3d56140f2f': '20261013022921',
    '5e7f18cdee5c4826e7b5404ff46d164e85d138ea': '20261013095150',
    '38b39feacc5e636766b2cc69963c0b4b9242ad19': '20261023093923',
    '7680260272f3612a13f0c9a6c7bfbc5e9ba7ce8c': '20261023095436',
    '2409ad5a25f88ec5ef42e1afdd6e29957a2fac96': '20261029121218',
    '01f255b636737bc783b581b04584d1224ab06cf4': '20261030140133',
    '7d97eb149b45ffc87cdab87fbaae4d312fda8589': '20261101032605',
    'd30213eadcaa886f4206d7661b61bc6cf7837828': '20261101072716',
    '279c4afa4bbaf600af1c2f493c75d8aadc206243': '20261104221302',
    'e1ef8b636fc915278490f556477cfbb021b23a11': '20261107085728',
    '48c6b2c5f24e9a245c82d402ad11767ece9e384b': '20261109135642',
    '6363e77fe6287b79219a4d06947b0076bdd765fb': '20261110041830',
    'ece5d4c2ad07936fb694ecd1dc18e1cbee1fa838': '20261110053220',
    '250385f8c8aaafd47a8f7990f6efe0443c28d0b5': '20261110064038',
    '5445237f1dcb0d30213741f85158816d04d65aa7': '20261121085548',
    '84382f65f6725263f1bdb3c9594607cef610e0a7': '20261126141628',
    '1ee10f7efb8b5b282f10a8c6322addfe2d606164': '20261201061503',
    '5c0d5fe1a222edac2ffad2face9c720a443b7c06': '20261201123639',
    '0eb95ea82e8abf98a58edfde0d1c6ca77e8e27da': '20261202183029',
    '89daa88a0401f02d3477b3da08ada9f0dd46a10b': '20261208163418',
    '44d2a3e6247283cefdc2c94c337f2f69f5f8ccc3': '20261212080355',
    'c34d0d8c0a92b6d34efcff11397aa2f75f1d5d1d': '20261213090125',
    '6b1f3670f2315b83ec9547ea1b55b2d5482a15dd': '20261213213319',
    '870bd78147ddbce0f8ef2e3aceb05f099df3835b': '20261214072907',
    '3d9a80e8968776b1c5367b500457399ac1389c03': '20261215124620',
    '1a09488a581da791e2acb853dc8934cf9394049d': '20261215133403',
}
UNKEYED_UBOOT_IMAGES = {
    # Fedora 44 and 45 uboot-aurora 2026.07-19 (89daa88a).
    '057d400387e4adf4c1fd90c5d31f5d795722e53c11407dc983c36c0a4d7dda3a': '89daa88a0401f02d3477b3da08ada9f0dd46a10b',
    'd3c5df701ca88dede4ef16626a1c1ba7de435443dd74a89974a84ac5d6c4c32c': '89daa88a0401f02d3477b3da08ada9f0dd46a10b',
    # Fedora 44 and 45 uboot-aurora 2026.07-22 (870bd781).
    '3c4786a6473c84706a5c7a62bbce62042187c99430efea883f409e549aa02f84': '870bd78147ddbce0f8ef2e3aceb05f099df3835b',
    'f367c4a2f91daedf93f9c885b90e35abbf42371528ac96ba1eb4d80641989327': '870bd78147ddbce0f8ef2e3aceb05f099df3835b',
    # Debian uboot-aurora 2026.07.aurora13-3 (44d2a3e6) and 2026.07.aurora14-2 (870bd781).
    'f1264405d5041f4493c2a81adac6cdab8986bba2101f312554a098253ddb8027': '44d2a3e6247283cefdc2c94c337f2f69f5f8ccc3',
    '61f3b7c7e5b7a2befaf995c410fbb4dd7abc2dadf90698037495acca9dd4b89a': '870bd78147ddbce0f8ef2e3aceb05f099df3835b',
    # NixOS Testing (84382f65) and its binary cache (1ee10f7e).
    '056316c0eb9ce672e5c1a588298c1418f9dfed0bef2cd9c189212b8f4a3ec2a1': '84382f65f6725263f1bdb3c9594607cef610e0a7',
    '1d16026c8e49cf4a98401ccdbfac6e845eadea65e75bca75e81c270ef7b2e694': '1ee10f7efb8b5b282f10a8c6322addfe2d606164',
    # NixOS main (870bd781).
    '4ab705a83a1b428a8eca9e5c57ca5de2db317254721dbb3abe8a501de9e792f8': '870bd78147ddbce0f8ef2e3aceb05f099df3835b',
    # Fedora 44 and 45 and NixOS builds of 1a09488a.
    '74b550691c853d65de8c4b3db31283f91d7d4e573de8a5223eb99bf0541a8404': '1a09488a581da791e2acb853dc8934cf9394049d',
    '0341219dfdaab536acf6095f5709086dc95e9a097c495d0d8d726ae9254747f9': '1a09488a581da791e2acb853dc8934cf9394049d',
    '8e37b36f9e7ed143d0b64de7615854f0a8dcd8213a72522a0a3cd5b8d90633bd': '1a09488a581da791e2acb853dc8934cf9394049d',
    # Published unkeyed images from the 2026-12-16 inventory of every public Fedora, Debian and
    # NixOS release (fedora-aurora releases, Debian testing/edge archives, NixOS binary-cache releases).
    # Fedora uboot-aurora 2026.07-1.fc44/2026.07-2.fc44 (0cb6fed6), testing-20261018.1..testing-20261018.3 (3 releases).
    'b20a37997e5039ab9a008c49a0e3e9d49c7b5da017cf646d69cca389d91e29f3': '0cb6fed6a10512d1013a4a80b6d83c3d56140f2f',
    # Fedora uboot-aurora 2026.07-10.fc44 (48c6b2c5), testing-20261109.2..testing-20261110.1 (2 releases).
    '9fab5dd21159552f6a13cf941c4f6ba56f43bf2a3f8c2822c619f00feac6bf77': '48c6b2c5f24e9a245c82d402ad11767ece9e384b',
    # Fedora uboot-aurora 2026.07-10.fc45 (48c6b2c5), testing-f45-20261109.3..testing-f45-20261110.1 (2 releases).
    '5a3cc1a1e3b6e1854f5e9ee86d7894d59d25ceafb03d2eeef2f5c0fa9d52302e': '48c6b2c5f24e9a245c82d402ad11767ece9e384b',
    # Fedora uboot-aurora 2026.07-13.fc44 (250385f8), testing-20261111.1..testing-20261127.1 (33 releases).
    '2d8c14f70daa5e1d217d1b1b27f5f8c41381d936c502706152b43bca942b4eee': '250385f8c8aaafd47a8f7990f6efe0443c28d0b5',
    # Fedora uboot-aurora 2026.07-13.fc45 (250385f8), testing-f45-20261110.2..testing-f45-20261126.1 (35 releases).
    '2e78fca911cf8b1bb48115946b161b5329d93854638e17e72111b2e86521aac3': '250385f8c8aaafd47a8f7990f6efe0443c28d0b5',
    # Fedora uboot-aurora 2026.07-14.fc44 (84382f65), testing-20261130.1..testing-20261130.3 (3 releases).
    '4bc83b24b374e4674a6c5f7256a702234702595b6d8993ce5075571706b8490d': '84382f65f6725263f1bdb3c9594607cef610e0a7',
    # Fedora uboot-aurora 2026.07-14.fc45 (84382f65), testing-f45-20261130.1..testing-f45-20261130.3 (3 releases).
    '5c75d629b48ef961e9ec147942a11dd83f99f52f4ea115a96eecf82297548bcd': '84382f65f6725263f1bdb3c9594607cef610e0a7',
    # Fedora uboot-aurora 2026.07-15.fc44 (1ee10f7e), edge-20261202.1..testing-20261202.1 (2 releases).
    '36e425b8dc653cdd32b2d9d289083501f471a17266bbcec2722ccc6a871b0a53': '1ee10f7efb8b5b282f10a8c6322addfe2d606164',
    # Fedora uboot-aurora 2026.07-16.fc44 (5c0d5fe1), testing-20261202.2..testing-20261208.1 (10 releases).
    '077e646720857006dc3e8491b9fdb03bdf1a5517cfcae01e2bc1d1dc2a078baa': '5c0d5fe1a222edac2ffad2face9c720a443b7c06',
    # Fedora uboot-aurora 2026.07-16.fc45 (5c0d5fe1), testing-f45-20261203.1..testing-f45-20261208.1 (10 releases).
    '97e8dd5bea334656ec0e90861093a3b2c1cb66caac0b6e3416d6b79516d6e7a6': '5c0d5fe1a222edac2ffad2face9c720a443b7c06',
    # Fedora uboot-aurora 2026.07-3.fc44 (76802602), testing-20261023.2..testing-20261030.4 (17 releases).
    '8b785248171b1cb54fe4458f0e54bc774d30039424d9f6a133c9a6383619c705': '7680260272f3612a13f0c9a6c7bfbc5e9ba7ce8c',
    # Fedora uboot-aurora 2026.07-4.fc44 (2409ad5a), testing-20261030.5..testing-20261101.3 (17 releases).
    '838ced3fdf8fcb05ed9d8c60801d7de1337aef02a3e9161d70f6663c03cb7d90': '2409ad5a25f88ec5ef42e1afdd6e29957a2fac96',
    # Fedora uboot-aurora 2026.07-5.fc44 (7d97eb14), testing-20261101.4.
    '3bcee3c8173b54a40bb27bf52f060686dd2edbf730bb69a3b048cc46675906b8': '7d97eb149b45ffc87cdab87fbaae4d312fda8589',
    # Fedora uboot-aurora 2026.07-6.fc44 (d30213ea), testing-20261101.5..testing-20261105.2 (25 releases).
    '094ef0fbcf25b7a14695eae07b4d7bce632b37affea4b87870c03c648ef09059': 'd30213eadcaa886f4206d7661b61bc6cf7837828',
    # Fedora uboot-aurora 2026.07-7.fc44 (279c4afa), testing-20261105.3..testing-20261107.5 (8 releases).
    'fd17da58c67ee635df6ebf98d3789877ff8423c4789af112e5f9c607b11280bb': '279c4afa4bbaf600af1c2f493c75d8aadc206243',
    # Fedora uboot-aurora 2026.07-7.fc45 (d30213ea), testing-f45-20261105.1.
    'a6aaaf4bfe8e01ca1ed3b30c10cdfdb79f2924c3a36bf0a9bfd93bd608fed1f7': 'd30213eadcaa886f4206d7661b61bc6cf7837828',
    # Fedora uboot-aurora 2026.07-8.fc45 (279c4afa), testing-f45-20261105.2..testing-f45-20261107.3 (7 releases).
    '316b5f4fbc22c498c38ca8d34cef04c8538725bc343b602142a2c2d32b80b41f': '279c4afa4bbaf600af1c2f493c75d8aadc206243',
    # Fedora uboot-aurora 2026.07-9.fc44 (e1ef8b63), testing-20261108.1..testing-20261109.1 (5 releases).
    '92c524d7c8408302be14c8c378ad904e7dfb7671ae7ddcc929ba9e7c1944205b': 'e1ef8b636fc915278490f556477cfbb021b23a11',
    # Fedora uboot-aurora 2026.07-9.fc45 (e1ef8b63), testing-f45-20261108.1..testing-f45-20261109.2 (5 releases).
    'fa86b08cdbc1924d1a2ff6b4c35cf90f8d44ade57bcab44b33ac12315f6a74c6': 'e1ef8b636fc915278490f556477cfbb021b23a11',
    # Debian uboot-aurora 2026.07.aurora11-1 (250385f8), testing-20261124.1..testing-20261124.2 (2 releases).
    '706bbd999dc49ea1e46bd2cde2549dbf2ad5c1eafa4f6b60dc998178c9a0806e': '250385f8c8aaafd47a8f7990f6efe0443c28d0b5',
    # Debian uboot-aurora 2026.07.aurora11-1 (250385f8), testing-20261125.10.
    'bc15aed4433b51a8dbc1fd7c6503c3761d375e41859c28db7978bb58f8050739': '250385f8c8aaafd47a8f7990f6efe0443c28d0b5',
    # Debian uboot-aurora 2026.07.aurora12-1 (84382f65), edge-20261202.35..testing-20261202.36 (4 releases).
    'eaf9beec112bf19ca4185cab0e541b2068fdd7dcf4dcc9b11c04c78255f99b65': '84382f65f6725263f1bdb3c9594607cef610e0a7',
    # Debian uboot-aurora 2026.07.aurora13-1 (5c0d5fe1), testing-20261202.37..testing-20261208.69 (14 releases).
    '727e8ff3475a6e56b50648881299b5748fec79a118b876df972b14a9c4aafb19': '5c0d5fe1a222edac2ffad2face9c720a443b7c06',
    # NixOS binary cache U-Boot 2026.07 (0cb6fed6), cache-testing-20261018.1..cache-testing-20261023.2 (5 releases).
    'e03228e7012c91d1ef8b910e0e5937f4729e697857fe115ffb912344191563c3': '0cb6fed6a10512d1013a4a80b6d83c3d56140f2f',
    # NixOS binary cache U-Boot 2026.07 (38b39fea), cache-testing-20261023.3.
    'ce107aafea00fd8cd59b8c69642541314252e2e83c73cd0f4bef598aa6052274': '38b39feacc5e636766b2cc69963c0b4b9242ad19',
    # NixOS binary cache U-Boot 2026.07 (76802602), cache-testing-20261023.6.
    'e398c3cc6063a1163f93172c3fdf8d21107738e865d961ddb65a33cf9c859d12': '7680260272f3612a13f0c9a6c7bfbc5e9ba7ce8c',
    # NixOS binary cache U-Boot 2026.07 (2409ad5a), cache-testing-20261030.1.
    '529c2b1ea6b66d23a0745e1fc057b3e9ab7e88279dcd8ef60952758805973b28': '2409ad5a25f88ec5ef42e1afdd6e29957a2fac96',
    # NixOS binary cache U-Boot 2026.07 (7d97eb14), cache-testing-20261101.2.
    '2919967d316676f63b5d5a0aa53c6f9beee27e64214724bfa9c8871a78ee9be0': '7d97eb149b45ffc87cdab87fbaae4d312fda8589',
    # NixOS binary cache U-Boot 2026.07 (d30213ea), cache-testing-20261101.7..cache-testing-20261105.1 (6 releases).
    '2e62cbaa8c8e53c59d6a85197661e1e3189a6f55e804a769339522eb93e5334c': 'd30213eadcaa886f4206d7661b61bc6cf7837828',
    # NixOS binary cache U-Boot 2026.07 (279c4afa), cache-testing-20261105.3..cache-testing-20261107.1 (2 releases).
    '81c06286aeb0ceeb4202d8359f87e783468866773d9167439d4d00c0105abd73': '279c4afa4bbaf600af1c2f493c75d8aadc206243',
    # NixOS binary cache U-Boot 2026.07 (e1ef8b63), cache-testing-20261107.8..cache-testing-20261109.8 (2 releases).
    'ee384fcc1489343a0d4fbe6cc68feee7b1d913dd6c713997d3325e5fc7bb775f': 'e1ef8b636fc915278490f556477cfbb021b23a11',
    # NixOS binary cache U-Boot 2026.07 (48c6b2c5), cache-testing-20261109.10.
    '81169321894cc03dd4100786db9519271e5018018481ee31695a438836c570a2': '48c6b2c5f24e9a245c82d402ad11767ece9e384b',
    # NixOS binary cache U-Boot 2026.07 (250385f8), cache-testing-20261110.4..cache-testing-20261122.3 (12 releases).
    'e8fa7ea9d6eb00b4be21e735608a52f9499c98825c3f447e43d364323efcb45a': '250385f8c8aaafd47a8f7990f6efe0443c28d0b5',
    # NixOS binary cache U-Boot 2026.07 (5c0d5fe1), cache-testing-20261202.2.
    'f52b42aee87f369d85e6ffe1ada4a6f61388e6fa5271cfa90fa510b9f78437d2': '5c0d5fe1a222edac2ffad2face9c720a443b7c06',
}


def uboot_version(uboot):
    """The version in a U-Boot image's banner, such as '2026.07-aurora-src.20261215133403-g1a09488a581d', or None."""
    match = UBOOT_BANNER.search(uboot or b'')
    return match[1].decode('ascii', 'replace') if match else None


def uboot_source(uboot):
    """(commit time, commit prefix or None) of a U-Boot image's source, or None if unknown.

    From the source key in its version, or, for an image built before the
    key, from UNKEYED_UBOOT_IMAGES or the -g<commit> in its version.
    """
    version = uboot_version(uboot)
    match = UBOOT_SOURCE.search(version or '')
    if match:
        stamp, commit = match[1], match[2]
    else:
        commit = UNKEYED_UBOOT_IMAGES.get(hashlib.sha256(uboot or b'').hexdigest())
        if commit is None:
            git = re.search(r'-g([0-9a-f]{12,40})(?![0-9a-zA-Z])', version or '')
            known = [full for full in UNKEYED_UBOOT_COMMITS if git and full.startswith(git[1])]
            if len(known) != 1:
                return None
            commit, = known
        stamp = UNKEYED_UBOOT_COMMITS[commit]
        commit = commit[:12]
    try:
        return datetime.strptime(stamp, '%Y%m%d%H%M%S'), commit
    except ValueError:
        return None


def uboot_matches(uboot, compatible):
    """True if a U-Boot image carries `compatible` as a whole string (a driver's of_match entry)."""
    needle = compatible.encode('ascii') + b'\0'
    start = (uboot or b'').find(needle)
    while start >= 0:
        if start == 0 or uboot[start - 1] == 0:
            return True
        start = uboot.find(needle, start + 1)
    return False


def stage2_uboot(image):
    """The U-Boot image inside a composed Stage 2 (the gzip stream after its trees), or None."""
    blobs = stage2_dtbs(image)
    if not blobs:
        return None
    trees = b''.join(blobs)
    offset = image.find(trees)
    if offset < 0:
        return None
    try:
        return zlib.decompressobj(wbits=31).decompress(image[offset + len(trees):])
    except zlib.error:
        return None


def dtb_nodes(blob):
    """Every node path in a validated FDT, spelled exactly.

    fdtget resolves a component without a unit address, such as /soc, to the
    first soc@... sibling. T6050 trees have soc@200000000, soc@2308000000 and
    soc, so a node under the plain soc looked missing.
    """
    offset = int.from_bytes(blob[8:12], 'big')
    nodes, stack = set(), []
    while True:
        token = int.from_bytes(blob[offset:offset + 4], 'big')
        offset += 4
        if token == FDT_BEGIN_NODE:
            end = blob.index(b'\0', offset)
            stack.append(blob[offset:end].decode())
            nodes.add('/' + '/'.join(stack[1:]))
            offset = (end + 4) & ~3
        elif token == FDT_END_NODE:
            stack.pop()
        elif token == FDT_PROP:
            offset = (offset + 8 + int.from_bytes(blob[offset:offset + 4], 'big') + 3) & ~3
        elif token == FDT_END:
            return nodes
        elif token != FDT_NOP:
            raise Refused('invalid Stage 2 DTB structure')


def _nonempty_file(path):
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replace_file(path, data):
    """Same-directory staging; exceptions never expose a partially written file."""
    fd, name = tempfile.mkstemp(prefix=f'.{path.name}.', dir=path.parent)
    staged = Path(name)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), 0o644)
            os.fsync(stream.fileno())
        if hashlib.sha256(staged.read_bytes()).digest() != hashlib.sha256(data).digest():
            raise Refused(f'failed read-back of {staged}')
        os.replace(staged, path)
        sync_dir(path.parent)
    finally:
        staged.unlink(missing_ok=True)


def grub_vercmp(a, b):
    """GRUB blscfg's copy of rpm's version comparison: 1 when a is newer, -1 when b is."""
    def kind(c, test):
        return c.isascii() and test(c)
    if a == b:
        return 0
    i = j = 0
    while i < len(a) or j < len(b):
        while i < len(a) and not kind(a[i], str.isalnum) and a[i] not in '~+':
            i += 1
        while j < len(b) and not kind(b[j], str.isalnum) and b[j] not in '~+':
            j += 1
        one, two = a[i:i + 1], b[j:j + 1]
        if '~' in (one, two):
            if one != '~':
                return 1
            if two != '~':
                return -1
            i, j = i + 1, j + 1
            continue
        if '+' in (one, two):
            if not one:
                return -1
            if not two:
                return 1
            if one != '+':
                return 1
            if two != '+':
                return -1
            i, j = i + 1, j + 1
            continue
        if not (one and two):
            break
        numeric = kind(one, str.isdigit)
        test = str.isdigit if numeric else str.isalpha
        end1, end2 = i, j
        while end1 < len(a) and kind(a[end1], test):
            end1 += 1
        while end2 < len(b) and kind(b[end2], test):
            end2 += 1
        first, second = a[i:end1], b[j:end2]
        if not second:
            # Numeric segments are newer than alphabetic ones.
            return 1 if numeric else -1
        if numeric:
            first, second = first.lstrip('0'), second.lstrip('0')
            if len(first) != len(second):
                return 1 if len(first) > len(second) else -1
        if first != second:
            return 1 if first > second else -1
        i, j = end1, end2
    if i >= len(a) and j >= len(b):
        return 0
    return -1 if i >= len(a) else 1


def grub_entry_cmp(a, b):
    """GRUB's order of two BLS entry ids: name, version and release, split at the last two dashes."""
    def split(value):
        rest, dash, release = value.rpartition('-')
        if not dash:
            rest, release = value, None
        name, dash, version = rest.rpartition('-')
        if not dash:
            name, version = rest, None
        if version is None:
            version, release = release, None
        return name, version or '', release or ''
    for first, second in zip(split(a), split(b)):
        result = grub_vercmp(first, second)
        if result:
            return result
    return 0


class Update:
    retry_command = 'sudo update-aura --retry'

    def __init__(self, root=Path('/'), env=None, allow_downgrade=False):
        self.root = Path(root)
        self.env = os.environ if env is None else env
        self.allow_downgrade = bool(allow_downgrade)
        self.action = self.env.get('AURORA_KERNEL_ACTION', 'refresh')
        self.version = self.env.get('AURORA_KERNEL_VERSION', '')
        self.held = None  # Why this run left Stage 2 as it is, once it has.
        if self.action not in ('refresh', 'add', 'remove'):
            raise Refused('unknown kernel action')
        if self.action != 'refresh':
            self.validate_version(self.version)

    @staticmethod
    def validate_version(version):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+~-]*', version):
            raise Refused(f'invalid kernel version: {version!r}')

    def path(self, path):
        return self.root / str(path).lstrip('/')

    def compatibles(self):
        path = self.path(self.env.get('AURORA_DEVICE_TREE_COMPATIBLE', '/proc/device-tree/compatible'))
        return [value.decode('ascii') for value in path.read_bytes().split(b'\0') if value] if path.exists() else []

    def board(self):
        values = self.compatibles()
        boards = [value for value in values if re.fullmatch(r'apple,[jk][a-z0-9]+', value)]
        if boards:
            return boards[0]
        if any(value.startswith('apple,') for value in values):
            raise Refused('cannot identify the Apple board')
        return None  # Image builds validate the entire selected set.

    def ctxr_board(self):
        marker = self.path(self.env.get('AURORA_MONITOR_FREE_MARKER', '/usr/share/aura/monitor-free'))
        patterns = ('apple,t81[3-9a-f]?', 'apple,t8[2-9a-f]??',
                    'apple,t60[4-9a-f]?', 'apple,t6[1-9a-f]??')
        if marker.exists() and any(fnmatch.fnmatchcase(value, pattern)
                                   for value in self.compatibles() for pattern in patterns):
            return self.board()
        return None

    def target(self):
        name = self.env.get('TARGET')
        if not name:
            raise Refused('the entry point has not mounted a target ESP')
        target = self.path(name)
        if self.ctxr_board() and target.name == 'boot.bin':
            target = target.with_name('boot-ctxr.bin')
        return target

    def kernel_images(self):
        images = {p.parent.name: p for p in self.path('/usr/lib/modules').glob('*/vmlinuz')}
        for p in self.path('/boot').glob('vmlinuz-*'):
            images.setdefault(p.name.removeprefix('vmlinuz-'), p)
        # BLS entries can retain kernels which no longer have modules. Those
        # must not silently disappear from the compatibility check.
        for p in self.path('/boot/loader/entries').glob('*.conf'):
            fields = self.bls_fields(p)
            version = fields.get('version')
            if version:
                self.validate_version(version)
                if version not in images and self.entry_image_gone(fields):
                    # GRUB cannot load this entry's kernel, so no tree has to
                    # suit it. Such entries outlive a kernel removed without
                    # kernel-install, as Asahi kernels were on migration.
                    print(f'update-aura: ignoring boot entry {p.name}: its kernel '
                          f'{fields["linux"].strip()} does not exist', file=sys.stderr)
                    continue
                images.setdefault(version, self.path('/boot/vmlinuz-' + version))
        if self.action == 'add':
            images.setdefault(self.version, self.path(f'/usr/lib/modules/{self.version}/vmlinuz'))
        if self.action == 'remove':
            images.pop(self.version, None)
        return images

    @staticmethod
    def bls_fields(path):
        return dict(line.split(None, 1) for line in path.read_text().splitlines()
                    if len(line.split(None, 1)) == 2 and not line.startswith('#'))

    def machine_id(self):
        machine = self.env.get('KERNEL_INSTALL_MACHINE_ID', '')
        path = self.path('/etc/machine-id')
        if not machine and path.is_file():
            machine = path.read_text().strip()
        return machine

    def boot_menu(self, images):
        """GRUB's BLS menu as (id, version, title), in the order GRUB lists it.

        blscfg sorts entries by id, newest first, comparing as rpm does.
        kernel-install writes an added kernel's entry after this hook. With
        no entries at all, every kernel counts as one.
        """
        menu = {}
        for p in self.path('/boot/loader/entries').glob('*.conf'):
            fields = self.bls_fields(p)
            version = fields.get('version', '').strip()
            if version in images and fields.get('linux', '').strip():
                menu[p.name.removesuffix('.conf')] = (version, fields.get('title', '').strip())
        machine = self.machine_id()
        def entry(version):
            return f'{machine}-{version}' if machine else version
        if not menu:
            menu = {entry(version): (version, '') for version in images}
        elif self.action == 'add' and self.version not in (v for v, _ in menu.values()):
            menu[entry(self.version)] = (self.version, '')
        order = sorted(menu, key=functools.cmp_to_key(grub_entry_cmp), reverse=True)
        return [(name, *menu[name]) for name in order]

    def entry_image_gone(self, fields):
        """True when a BLS entry names a kernel that exists nowhere GRUB looks.

        Its `linux` path is relative to the file system holding the entries:
        a separate /boot, or the root with /boot in the path.
        """
        image = fields.get('linux', '').strip()
        if not image:
            return False
        relative = image.lstrip('/')
        return not any(self.path(base + relative).exists() for base in ('/boot/', '/'))

    def dtb_dir(self, version):
        self.validate_version(version)
        for path in (f'/usr/lib/modules/{version}/dtb', f'/boot/dtb-{version}'):
            if self.path(path).is_dir():
                return self.path(path)
        raise Refused(f'kernel {version} has no DTB directory')

    def generation(self, version):
        self.validate_version(version)
        marker = self.path(f'/usr/lib/modules/{version}/dtb-abi')
        try:
            value = marker.read_text(encoding='ascii')
        except FileNotFoundError:
            # Kernels from before the marker share generation 1: declaring it
            # changed no device tree, and they booted the trees that followed.
            return 1
        if not re.fullmatch(r'(0|[1-9][0-9]*)\n?', value):
            raise Refused(f'invalid DT ABI generation for kernel {version} in {marker}')
        return int(value)

    def tree(self, expression):
        directory = Path(expression)
        if directory.is_dir():
            directory = directory / 'apple' if (directory / 'apple').is_dir() else directory
            paths = sorted(set(directory.glob('t6*.dtb')) | set(directory.glob('t81*.dtb')))
        else:
            # Keep the historical whitespace-separated glob configuration.
            paths = []
            for pattern in str(expression).split():
                matched = sorted(map(Path, glob.glob(pattern)))
                if not matched:
                    raise Refused(f'DTB pattern has no matches: {pattern}')
                paths.extend(matched)
        if not paths:
            raise Refused(f'no Apple DTBs in {expression}')
        result = Tree()
        for path in paths:
            data = path.read_bytes()
            validation = subprocess.run(['dtc', '-I', 'dtb', '-O', 'dtb', '-o', os.devnull],
                                        input=data, capture_output=True)
            if validation.returncode or not data:
                raise Refused(f'invalid DTB: {path}')
            compatible = subprocess.check_output(['fdtget', '-t', 's', str(path), '/', 'compatible'],
                                                 stderr=subprocess.DEVNULL, text=True).split()
            boards = [v for v in compatible if re.fullmatch(r'apple,[jk][a-z0-9]+', v)]
            if not boards:
                raise Refused(f'DTB has no Apple board compatible: {path}')
            if path.name in result:
                raise Refused(f'duplicate DTB filename {path.name} in {expression}')
            # A set may contain multiple variants of the same board. Keep
            # every variant and its original filename order, as the vendor
            # updater does, rather than silently selecting a different one.
            result[path.name] = data
            result.boards[path.name] = boards
        return result

    @staticmethod
    def shell_assignments(path):
        values = {}
        if path.is_file():
            for line in path.read_text(errors='replace').splitlines():
                match = re.fullmatch(r'\s*([A-Za-z_][A-Za-z0-9_]*)=(["\']?)(.*?)\2\s*', line)
                if match:
                    values[match[1]] = match[3]
        return values

    def grub_default(self):
        """Return the GRUB default entry id and where it came from, or None.

        custom.cfg is sourced last by grub.cfg, so its `set default=` wins over
        /etc/default/grub and the saved_entry in grubenv.
        """
        for directory in ('/boot/grub2', '/boot/grub'):
            custom = self.path(directory + '/custom.cfg')
            if custom.is_file():
                found = re.findall(r'^\s*set\s+default=(["\']?)([^"\'\s]+)\1\s*$',
                                   custom.read_text(errors='replace'), re.M)
                found = [value for _, value in found if '$' not in value]
                if found:
                    return found[-1], str(custom.relative_to(self.root))
        configured = self.shell_assignments(self.path('/etc/default/grub')).get('GRUB_DEFAULT', 'saved')
        if configured != 'saved':
            return (configured, 'GRUB_DEFAULT') if configured else None
        for name in ('/boot/grub2/grubenv', '/boot/grub/grubenv', '/boot/efi/EFI/fedora/grubenv'):
            entry = self.shell_assignments(self.path(name)).get('saved_entry')
            if entry:
                return entry, 'saved_entry'
        return None

    def default_kernel(self, images, menu):
        """The installed kernel GRUB boots by default, or None if it boots its first entry."""
        default = self.grub_default()
        if not default:
            return None
        entry, origin = default
        if re.fullmatch(r'\d+', entry):
            index = int(entry)
            return menu[index][1] if index < len(menu) else None
        for name, version, title in menu:
            if entry == name or (title and entry == title):
                return version
        # BLS ids are <machine-id>-<version>; hand-written menu entries in
        # custom.cfg commonly end in the version too.
        matches = [v for v in images if entry == v or entry.endswith('-' + v)]
        if matches:
            return max(matches, key=len)
        print(f'update-aura: GRUB default {entry!r} ({origin}) is not an installed kernel; '
              f'GRUB boots its first entry, kernel {menu[0][1]}', file=sys.stderr)
        return None

    def select_kernel(self, images, menu):
        newest = menu[0][1]
        default = self.default_kernel(images, menu)
        if self.action == 'add':
            pinned = self.grub_default()
            kernel = self.shell_assignments(self.path('/etc/sysconfig/kernel'))
            # Fedora's kernel-install makes a new kernel the saved default
            # unless UPDATEDEFAULT says otherwise; a custom.cfg default stays.
            becomes_default = (kernel.get('UPDATEDEFAULT', 'yes') == 'yes'
                               and not (pinned and pinned[1].endswith('custom.cfg')))
            if becomes_default or default is None:
                return self.version
            selected = default
        else:
            selected = default or newest
        if selected != newest:
            print(f'update-aura: composing Stage 2 from the default kernel {selected}, '
                  f'not the newer non-default {newest}', file=sys.stderr)
        return selected

    def plan(self):
        images = self.kernel_images()
        if not images:
            raise Refused('no remaining installed kernels; preserving Stage 2 and /boot/dtb')
        selected = self.select_kernel(images, self.boot_menu(images))
        source = self.dtb_dir(selected)
        configured = self.env.get('DTBS', '/boot/dtb')
        if not configured.strip():
            raise Refused('DTBS config unset or empty')
        expression = source if configured == '/boot/dtb' else ' '.join(
            str(self.path(pattern)) for pattern in configured.split())
        candidate = self.tree(expression)
        board = self.board()
        proof = candidate.proof(board)
        if not proof:
            raise Refused(f'selected DTBs have no {board}')
        trees = {}
        generations = {version: self.generation(version) for version in images}
        for version, image in images.items():
            if not image.is_file():
                raise Refused(f'kernel image missing for BLS entry {version}')
            try:
                own = self.tree(self.dtb_dir(version))
            except Refused:
                # Fedora's rescue image is a copy of an installed kernel. Use
                # its original tree only when the complete images match.
                if not version.startswith('0-rescue-'):
                    raise
                matches = [v for v, p in images.items() if not v.startswith('0-rescue-')
                           and p.is_file() and p.read_bytes() == image.read_bytes()]
                if not matches:
                    raise Refused(f'rescue kernel {version} has no provable DTB source')
                own = self.tree(self.dtb_dir(matches[0]))
            trees[version] = own
        generation = generations[selected]
        if configured != '/boot/dtb':
            # Custom trees must have a known declaration too. Match the board
            # set to installed trees, rather than guessing an ABI from a path
            # or trusting arbitrary DTBS bytes as the selected kernel's ABI.
            matches = [generations[v] for v, tree in trees.items() if tree.proof(board) == proof]
            if not matches:
                raise Refused('custom DTBS have no installed DT ABI source')
            generation = max(matches)
        self.selected_generation = generation
        older = sorted(v for v in images if generations[v] < generation)
        if older:
            kernels = ', '.join(f'{v} (generation {generations[v]})' for v in older)
            command = 'sudo dnf remove ' + ' '.join(f"'/{images[v].relative_to(self.root)}'" for v in older)
            raise Refused(f'selected DTBs use DT ABI generation {generation}, but retained kernels '
                          f'{kernels} require an older generation. Stage 2 and /boot/dtb are kept. '
                          f'After verifying a working compatible fallback, remove the listed kernels '
                          f'with `{command}` and run `sudo update-aura` again. '
                          'No fallback kernel is removed automatically.')
        # An administrator-owned real /boot/dtb must never be replaced.
        link = self.path('/boot/dtb')
        if link.exists() and not link.is_symlink():
            raise Refused('/boot/dtb is not a symlink')
        m1n1 = self.aura_path().read_bytes()
        uboot = self.uboot_path().read_bytes()
        if not m1n1 or not uboot:
            raise Refused('empty aura or U-Boot input')
        options = []
        config = self.config_path()
        if config.exists():
            for line in config.read_bytes().splitlines():
                if re.match(rb'^(chosen\.[^=]+|display|mitigations)=', line):
                    options.append(line + b'\n')
        # Deduplicate multi-compatible trees and keep deterministic ordering.
        ctxr = self.ctxr_board()
        blobs = list(dict.fromkeys(candidate[key] for key in sorted(candidate)
                                   if not ctxr or ctxr in candidate.boards[key]))
        payload = m1n1 + b''.join(blobs) + gzip.compress(uboot, mtime=0) + b''.join(options)
        if ctxr and len(payload) > 16 * 1024 * 1024:
            raise Refused('CTXR Stage 2 exceeds the 16 MiB slot; keeping the working images')
        return selected, source, trees[selected], payload

    def aura_path(self):
        if self.env.get('AURA'):
            return self.path(self.env['AURA'])
        if 'M1N1' in self.env:
            return self.path(self.env['M1N1'])
        preferred = self.path('/usr/lib/aurora-boot/aura.bin')
        if _nonempty_file(preferred):
            return preferred
        # LEGACY-ASAHI(2027-02-28): aura packages before /usr/lib/aurora-boot install here.
        return self.path('/usr/lib64/m1n1/m1n1.bin')

    def uboot_path(self):
        if 'U_BOOT' in self.env:
            return self.path(self.env['U_BOOT'])
        preferred = self.path('/usr/lib/aurora-boot/u-boot-nodtb.bin')
        if _nonempty_file(preferred):
            return preferred
        # LEGACY-ASAHI(2027-02-28): uboot-aurora before /usr/lib/aurora-boot installs here.
        return self.path('/usr/share/uboot/apple_m1/u-boot-nodtb.bin')

    def config_path(self):
        if self.env.get('CONFIG'):
            return self.path(self.env['CONFIG'])
        preferred = self.path('/etc/aura.conf')
        if preferred.is_file():
            return preferred
        # LEGACY-ASAHI(2027-02-28): owner Stage 2 config before /etc/aura.conf.
        return self.path('/etc/m1n1.conf')

    def chosen(self, name):
        """A /chosen string property up to its first NUL, stripped; '' when absent or unreadable."""
        path = self.path('/proc/device-tree/chosen') / name
        try:
            return path.read_bytes().split(b'\0')[0].decode('ascii').strip()
        except (OSError, UnicodeDecodeError):
            return ''

    def stage1_version(self):
        """This boot's Stage 1 version, and whether the property names aura's.

        aura,stage1-version is authoritative when present. aurora,aura-stage1-version
        is aura#313's name for asahi,m1n1-stage1-version and carries the same value,
        which can be stock m1n1's (1.6.1), so both get the legacy qualification; the
        first that parses wins, so a blank or malformed new name falls back to
        the old one (LEGACY-ASAHI(2027-02-28)).
        """
        version = self.chosen('aura,stage1-version')
        if version:
            return version, True
        legacy = [self.chosen(name) for name in ('aurora,aura-stage1-version', 'asahi,m1n1-stage1-version')]
        # The first that parses wins, stock m1n1 (1.6.1) included; aura_release
        # then qualifies it, so a stock value is never passed over for the other name.
        for version in legacy:
            if AURA_TAG.fullmatch(version):
                return version, False
        return next((version for version in legacy if version), ''), False

    def stage2_version(self):
        """The running Stage 2's version (its ##aura_ver## tag), and whether the property names aura's."""
        if self.chosen('aurora,aura-stage2-version'):
            return self.chosen('aurora,aura-stage2-version'), True
        return self.chosen('asahi,m1n1-stage2-version'), False

    def supports_trial(self):
        # A stock m1n1 version (such as 1.6.1) does not imply aura-try support.
        if self.board() is None:
            return False
        release = aura_release(*self.stage1_version())
        return release is not None and release >= TRIAL_STAGE1

    def stage1_loaded(self):
        """The SHA-256 digests this boot's Stage 1 recorded for the image it loaded.

        A Stage 1 from aura 1.0.0b12 on measures its next stage and passes the
        entry on as chosen.aurora,measure-N. A 1.0.0b12 or later Stage 2 moves
        it into /chosen/aurora,boot-security; an older one leaves the line as a
        property (aura's secboot.c). An entry without a usable digest is ''.
        """
        chosen = self.path('/proc/device-tree/chosen')
        digests = set()
        for entry in sorted((chosen / 'aurora,boot-security').glob('measurement@*')):
            fields = {name: (entry / name).read_bytes().rstrip(b'\0') if (entry / name).is_file() else b''
                      for name in ('stage', 'component')}
            if fields == {'stage': b'stage1', 'component': b'next-stage'}:
                digest = (entry / 'sha256').read_bytes() if (entry / 'sha256').is_file() else b''
                digests.add(digest.hex() if len(digest) == 32 and any(digest) else '')
        for line in sorted(chosen.glob('aurora,measure-*')):
            fields = line.read_bytes().rstrip(b'\0').split(b';')
            if len(fields) == 7 and fields[0] == b'stage1' and fields[2] == b'next-stage':
                digest = fields[6]
                digests.add(digest.decode() if re.fullmatch(rb'[0-9a-f]{64}', digest) and digest.strip(b'0')
                            else '')
        return digests

    def esp_relative(self, path):
        esp = self.env.get('ESP_ROOT')
        if esp and path.is_relative_to(self.path(esp)):
            return path.relative_to(self.path(esp)).as_posix()
        return str(path)

    def esp_images(self, digest):
        """The ESP files a loading stage measures as `digest`: what Stage 1 loads instead."""
        esp = self.env.get('ESP_ROOT')
        if not esp:
            return []
        root, found = self.path(esp), []
        for directory, names, files in os.walk(root):  # Symlinked directories are not followed.
            names.sort()
            for name in sorted(files):
                path = Path(directory) / name
                try:
                    if (not path.is_symlink() and path.is_file() and path.stat().st_size <= 256 << 20
                            and loaded_digest(path.read_bytes()) == digest):
                        found.append(path.relative_to(root).as_posix())
                except OSError:
                    continue
        return found

    def stage1_hold(self, target):
        """Why this boot does not show that Stage 1 loads `target`, or None.

        Stage 1 loads the one ESP path in its own config, which Linux cannot
        read. A Stage 1 from aura 1.0.0b12 on records what it loaded, so the
        target must be those bytes. An older one that trials (1.0.0b4 on)
        leaves the version of the Stage 2 it started, which the target must be
        built as. Older Stage 1s, and versions nothing can read, keep the path
        aura's installer enrols: m1n1/boot.bin, or m1n1/boot-ctxr.bin from a
        padded Mach-O Stage 1.
        """
        relative = self.esp_relative(target)
        present = target.is_file() and not target.is_symlink()
        version, aura = self.stage1_version()
        release = aura_release(version, aura)
        digests = self.stage1_loaded()
        if not digests:
            if release is not None and release >= RECORDING_STAGE1:
                return (f'Stage 1 {version} records the Stage 2 it loads, but this boot has no such record, '
                        f'so it cannot be shown to load {relative}')
            if release is None or release < TRIAL_STAGE1:
                return None
            if not present:
                return f'{relative} does not exist, so Stage 1 {version} loads another file'
            running, built = self.stage2_version()[0], aura_tag(target.read_bytes())
            if running and built and running != built:
                return (f'Stage 2 {running} booted, but {relative} holds aura {built}, '
                        f'so Stage 1 {version} loads another file')
            return None
        if len(digests) != 1 or '' in digests:
            return (f"this boot's record of the Stage 2 that Stage 1 loaded is unreadable or ambiguous, "
                    f'so it cannot be shown to load {relative}')
        digest, = digests
        if present and loaded_digest(target.read_bytes()) == digest:
            return None
        trial = self.chosen('aurora,trial')
        if trial:
            return f'this boot is an aura-try trial of {trial}, so it cannot show that Stage 1 otherwise loads {relative}'
        found = self.esp_images(digest)
        where = (' or '.join(found) if found
                 else f'an image (sha256 {digest[:16]}...) that matches no file on this ESP')
        return f'Stage 1 loads {where}, not {relative}'

    def downgrade_hold(self, payload, target=None):
        """Why `payload` would take the running Stage 2 back to an older aura or U-Boot, or None."""
        if self.allow_downgrade:
            return None
        running, aura = self.stage2_version()
        built = aura_tag(payload)
        if aura_is_older(built, running, running_aura=aura):
            return (f"the candidate's aura {built} is older than the running Stage 2 {running} "
                    "(run 'sudo update-aura --allow-downgrade' once to allow it)")
        return self.uboot_downgrade_hold(payload, target)

    def boot_storage_nodes(self):
        """This Mac's internal storage controller and the mailbox and SART it uses, from the live
        device tree: [(node path, [compatible, ...])]. U-Boot needs a driver for each to boot."""
        tree = self.path('/proc/device-tree')
        if not tree.is_dir():
            return []
        phandles, storage = {}, []
        for compatible in sorted(tree.rglob('compatible')):
            node = compatible.parent
            ancestors = [node] + list(node.parents)[:len(node.relative_to(tree).parts) - 1]
            if any((p / 'status').exists() and (p / 'status').read_bytes().rstrip(b'\0')
                   not in (b'ok', b'okay') for p in ancestors):
                continue
            values = [v.decode('ascii', 'replace') for v in compatible.read_bytes().split(b'\0') if v]
            handle = node / 'phandle'
            if handle.is_file() and len(handle.read_bytes()) == 4:
                phandles[int.from_bytes(handle.read_bytes(), 'big')] = (node, values)
            if any(re.fullmatch(r'apple,(?:[a-z0-9]+-)?nvme-ans\d*', v) for v in values):
                storage.append((node, values))
        nodes = []
        for node, values in storage:
            nodes.append((node, values))
            for prop in ('mboxes', 'apple,sart'):
                data = (node / prop).read_bytes() if (node / prop).is_file() else b''
                if len(data) >= 4 and int.from_bytes(data[:4], 'big') in phandles:
                    nodes.append(phandles[int.from_bytes(data[:4], 'big')])
        return [('/' + str(node.relative_to(tree)), values) for node, values in nodes]

    def uboot_driver_hold(self, payload):
        """Why `payload`'s U-Boot lacks a driver this Mac needs to boot from internal storage, or None.

        A U-Boot built without a board's storage, mailbox or SART driver
        cannot load the next stage, whatever its source. The nodes come from
        the running device tree (boot_storage_nodes); the candidate needs one
        of each node's compatibles in its image.
        """
        candidate = stage2_uboot(payload)
        if candidate is None:
            return None
        missing = [f"{path} ({', '.join(values)})" for path, values in self.boot_storage_nodes()
                   if not any(uboot_matches(candidate, value) for value in values)]
        if not missing:
            return None
        return (f"the candidate's U-Boot ({uboot_version(candidate) or 'no version banner'}) has no driver for "
                f"this Mac's {'; '.join(missing)}, so it could not boot from internal storage "
                "(run 'sudo update-aura --allow-downgrade' once to allow it)")

    def uboot_downgrade_hold(self, payload, target):
        """Why `payload` would replace the U-Boot in `target` with an older source, or None.

        A U-Boot built from a source before a board's support was added does
        not boot that board, so an older packaged U-Boot must not replace a
        newer one installed some other way (an installer image, a hand-built
        Stage 2). Sources are ordered by the source key in the version banner
        (uboot_source), never by build time. The same image, or the same
        source, is no change. Hold a change if either source is unknown.
        """
        if target is None or not target.is_file() or target.is_symlink():
            return self.uboot_driver_hold(payload)
        current = stage2_uboot(target.read_bytes())
        candidate = stage2_uboot(payload)
        if candidate is None or candidate == current:
            return None
        if driver := self.uboot_driver_hold(payload):
            return driver
        if current is None:
            return None
        where = self.esp_relative(target)
        allow = "(run 'sudo update-aura --allow-downgrade' once to allow it)"
        new = uboot_source(candidate)
        if new is None:
            return (f"the candidate's U-Boot ({uboot_version(candidate) or 'no version banner'}) is of unknown source "
                    f'(no source key; not a known build), so it cannot be shown to be no older than the U-Boot in {where} '
                    f"({uboot_version(current) or 'no version banner'}) {allow}")
        old = uboot_source(current)
        if old is None:
            # SOURCE_DATE_EPOCH can predate the source by years.
            return (f"the U-Boot in {where} ({uboot_version(current) or 'no version banner'}) is of unknown source "
                    f"and the candidate cannot be shown to be no older {allow}")
        (new_time, new_commit), (old_time, old_commit) = new, old
        if new_commit and old_commit and (new_commit.startswith(old_commit) or old_commit.startswith(new_commit)):
            return None
        if new_time > old_time or (new_time == old_time and not (new_commit and old_commit)):
            return None
        older = 'is older than' if new_time < old_time else 'has the same source time as, but another commit than,'
        return (f"the candidate's U-Boot (source {new_time:%Y-%m-%d %H:%M:%S} UTC{f' {new_commit}' if new_commit else ''}) "
                f'{older} the U-Boot in {where} '
                f"(source {old_time:%Y-%m-%d %H:%M:%S} UTC{f' {old_commit}' if old_commit else ''}) {allow}")

    def stage2_hold(self, target, payload):
        """Why `payload` must not be written for `target` on this boot, or None."""
        return self.stage1_hold(target) or self.downgrade_hold(payload, target)

    def live_attempt(self, target):
        """The recorded attempt for the live Stage 2 image, if known."""
        if self.stage1_hold(target) is None:
            if target.is_file() and not target.is_symlink():
                _, recorded = self.attempt(hashlib.sha256(target.read_bytes()).hexdigest())
                return recorded
            return None
        digests = self.stage1_loaded()
        esp = self.env.get('ESP_ROOT')
        if len(digests) == 1 and '' not in digests and esp:
            digest, = digests
            root = self.path(esp)
            for rel in self.esp_images(digest):
                path = root / rel
                if path.is_file() and not path.is_symlink():
                    _, recorded = self.attempt(hashlib.sha256(path.read_bytes()).hexdigest())
                    if recorded is not None:
                        return recorded
        return None

    def keep(self, selected, target, reason):
        recorded = self.live_attempt(target)
        has_gen = recorded is not None and isinstance(recorded.get('generation'), int)
        if has_gen:
            live_gen = recorded['generation']
            if self.selected_generation > live_gen:
                raise Refused(
                    f'{reason}, and kernel {selected} requires DT ABI generation '
                    f'{self.selected_generation} while the live Stage 2 carries '
                    f'generation {live_gen}')
        self.held = reason
        note = ('' if has_gen
                else "; the new kernel will boot with the held image's trees")
        print(f'update-aura: {reason}: not touching the boot chain; the live Stage 2 is kept{note}',
              file=sys.stderr)

    def check_esp(self):
        device = self.env.get('ESP_DEVICE', '')
        if (self.env.get('ESP_FSTYPE') != 'vfat' or not device or
                not stat.S_ISBLK(os.stat(device).st_mode)):
            raise Refused('aura-try requires a mounted block-device FAT ESP')

    def trial_paths(self):
        self.check_esp()
        target = self.target()
        esp = self.path(self.env['ESP_ROOT'])
        # Resolve parent components too, so a configured symlink cannot escape
        # the mounted ESP. Never follow a final candidate/marker symlink.
        if target.is_symlink() or target.parent.resolve() != target.parent:
            raise Refused('Stage 2 target must not contain symlinks')
        relative = target.relative_to(esp).as_posix() + '.next'
        if not re.fullmatch(r'[A-Za-z0-9_./-]+', relative) or any(
                part in ('', '.', '..') for part in relative.split('/')) or len(relative) >= 128:
            raise Refused('invalid ESP-relative trial path')
        candidate = target.with_name(target.name + '.next')
        receipt = target.with_name(target.name + '.next.json')
        marker = esp / 'aura-try'
        for path in (candidate, receipt, marker):
            if path.is_symlink():
                raise Refused(f'trial file is a symlink: {path}')
        return target, candidate, receipt, marker, relative

    def flush_esp(self):
        os.sync()
        subprocess.run(['blockdev', '--flushbufs', self.env['ESP_DEVICE']], check=True)

    def marker(self, path):
        if not path.exists():
            return None
        fields = path.read_bytes().split(b'\n')
        if len(fields) != 3 or fields[0] not in (b'armed', b'spent') or fields[2]:
            raise Refused('unrecognized aura-try marker; preserving it')
        return fields[0].decode(), fields[1].decode('ascii')

    def attempts(self):
        return self.path('/var/lib/aurora-stage2/attempts')

    def attempt(self, digest):
        """Return the path and record of this candidate's automatic attempt.

        Attempts are keyed by the candidate's SHA-256, so an aura, U-Boot,
        m1n1.conf or DTB change gets its own trial even for the same kernel.
        Records from 20261107-1 are named after the kernel version; they still
        count for the candidate whose hash they contain.
        """
        if not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise Refused('invalid Stage 2 candidate sha256')
        path = self.attempts() / digest
        if path.exists():
            return path, json.loads(path.read_text())
        if self.attempts().is_dir():
            for legacy in sorted(self.attempts().iterdir()):
                if legacy.name.startswith('.') or re.fullmatch(r'[0-9a-f]{64}', legacy.name):
                    continue
                details = json.loads(legacy.read_text())
                if not isinstance(details, dict):
                    raise Refused(f'unrecognized Stage 2 attempt record {legacy}')
                if details.get('sha256') == digest:
                    return legacy, details
        return path, None

    def trial_running(self, current):
        """True while this boot is a trial that can still commit.

        The aurora,trial property lasts for the whole boot, but only the spent
        marker lets commit() publish the booted candidate, and commit removes
        it. Without a spent marker a trial boot stages like an ordinary boot.
        An armed marker was written after this boot's commit; the ownership,
        attempt and armed checks apply to it.
        """
        return bool(self.chosen('aurora,trial')) and current is not None and current[0] == 'spent'

    def verify_stage2(self, payload, offset):
        """Traverse the composed FDT records, including the ESP read-back."""
        board = self.board()
        if board is None:
            raise Refused('trial staging requires this Mac\'s live compatible')
        live = self.path('/proc/device-tree/aliases')
        required = [name for name in ('dcp', 'disp0') if (live / name).exists()]
        matched = False
        count = 0
        while payload[offset:offset + 4] == b'\xd0\x0d\xfe\xed':
            header = payload[offset:offset + 40]
            if len(header) != 40:
                raise Refused('truncated Stage 2 DTB header')
            size = int.from_bytes(header[4:8], 'big')
            if size < 40 or offset + size > len(payload):
                raise Refused('invalid Stage 2 DTB size')
            blob = payload[offset:offset + size]
            check = subprocess.run(['dtc', '-I', 'dtb', '-O', 'dtb', '-o', os.devnull],
                                   input=blob, capture_output=True)
            if check.returncode:
                raise Refused('invalid Stage 2 DTB structure')
            with tempfile.NamedTemporaryFile(suffix='.dtb') as stream:
                stream.write(blob)
                stream.flush()
                compatible = subprocess.check_output(
                    ['fdtget', '-t', 's', stream.name, '/', 'compatible'], text=True).split()
                if board in compatible:
                    nodes = dtb_nodes(blob)
                    for alias in required:
                        found = subprocess.run(['fdtget', '-t', 's', stream.name, '/aliases', alias],
                                               capture_output=True, text=True)
                        node = found.stdout.strip()
                        if found.returncode or not node.startswith('/'):
                            raise Refused(f'{board} DTB lacks display alias {alias}')
                        if node not in nodes:
                            raise Refused(f'{board} DTB display alias {alias} has no node')
                    matched = True
            offset += size
            count += 1
        if not matched or not count or payload[offset:offset + 2] != b'\x1f\x8b':
            raise Refused(f'Stage 2 lacks complete DTBs for {board} or compressed U-Boot')

    def armed_trial(self, candidate, receipt, relative):
        """The receipt of an armed trial when this updater armed it, else None."""
        try:
            details = json.loads(receipt.read_text())
            digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
        except (OSError, ValueError):
            return None
        if (not isinstance(details, dict) or details.get('path') != relative
                or details.get('sha256') != digest):
            return None
        _, recorded = self.attempt(digest)
        return details if recorded == details else None

    def withdraw_trial(self, paths, details, reason):
        """Disarm a trial that was never booted. Its candidate may be armed again."""
        _, candidate, receipt, marker, _ = paths
        # Removing the marker disarms it; an interruption after that only
        # leaves an attempt record, which keeps the candidate from rearming.
        marker.unlink()
        sync_dir(marker.parent)
        self.flush_esp()
        attempt, recorded = self.attempt(details['sha256'])
        if recorded == details:
            attempt.unlink()
            sync_dir(attempt.parent)
        receipt.unlink(missing_ok=True)
        candidate.unlink(missing_ok=True)
        sync_dir(candidate.parent)
        self.flush_esp()
        print(f'Stage 2 trial for kernel {details.get("kernel")} withdrawn before it was booted: '
              f'{reason}; live image kept')

    def withdraw_stale_trial(self, selected, reason=None):
        """Disarm an armed trial when `target` already holds `payload`."""
        esp = self.env.get('ESP_ROOT')
        if not esp or not (self.path(esp) / 'aura-try').exists():
            return
        try:
            paths = self.trial_paths()
            _, candidate, receipt, marker, relative = paths
            current = self.marker(marker)
        except Refused as error:
            print(f'update-aura: not checking the armed trial: {error}', file=sys.stderr)
            return
        if current != ('armed', relative):
            return
        armed = self.armed_trial(candidate, receipt, relative)
        if armed is None:
            print(f'update-aura: leaving the armed trial at {relative}: this updater did not arm it',
                  file=sys.stderr)
            return
        self.withdraw_trial(paths, armed, reason or f'the Stage 2 for kernel {selected} is already live')

    def stage_trial(self, selected, payload):
        paths = self.trial_paths()
        target, candidate, receipt, marker, relative = paths
        current = self.marker(marker)
        if self.trial_running(current):
            raise Refused('a trial is running; preserve its candidate until the next boot')
        if current and current[1] != relative:
            raise Refused('another aura-try owns the ESP marker')
        digest = hashlib.sha256(payload).hexdigest()
        # A trial at a file Stage 1 does not load boots once and commits where nothing reads it.
        unloaded = self.stage1_hold(target)
        hold = unloaded or self.downgrade_hold(payload, target)
        if current and current[0] == 'armed':
            armed = self.armed_trial(candidate, receipt, relative)
            stale = None
            if armed and armed.get('kernel') != selected:
                # It pairs another kernel's trees with the kernel GRUB boots.
                stale = f'GRUB boots kernel {selected}'
            elif armed:
                # Armed before these checks, or before a newer Stage 2 ran: it never booted.
                stale = unloaded or self.downgrade_hold(candidate.read_bytes(), target)
            if stale:
                self.withdraw_trial(paths, armed, stale)
                current = None
            elif armed and armed['sha256'] == digest:
                print(f'Stage 2 trial for kernel {selected} already armed at {relative}, sha256 {digest}')
                return
        if hold:
            self.keep(selected, target, hold)
            return
        attempt, recorded = self.attempt(digest)
        # Only a committed candidate may be tried again, e.g. after a package
        # revert. One that fell back or was interrupted is never rearmed.
        if recorded is not None and recorded.get('result') != 'committed':
            note = (f'; if that trial stopped before unlocking the disk, run '
                    f'{self.retry_command!r} to try it once more'
                    if current == ('spent', relative) else '')
            print(f'Stage 2 trial already attempted for candidate {digest} '
                  f'(kernel {recorded.get("kernel")}); not rearming{note}')
            return
        attempt = self.attempts() / digest
        if current and current[0] == 'armed':
            raise Refused('a Stage 2 trial is already armed')
        offset = len(self.aura_path().read_bytes())
        self.verify_stage2(payload, offset)
        if candidate.exists():
            # Keep the previous trial evidence when a newer kernel is staged.
            suffix = hashlib.sha256(candidate.read_bytes()).hexdigest()
            replace_file(target.with_name(target.name + '.failed-' + suffix), candidate.read_bytes())
            if receipt.exists():
                replace_file(target.with_name(target.name + '.failed-' + suffix + '.json'), receipt.read_bytes())
        replace_file(candidate, payload)
        self.verify_stage2(candidate.read_bytes(), offset)
        details = {'kernel': selected, 'path': relative, 'sha256': hashlib.sha256(payload).hexdigest(),
                   'dtb_offset': offset, 'generation': self.selected_generation}
        replace_file(receipt, (json.dumps(details, sort_keys=True) + '\n').encode())
        # Persist before arming. An interrupted update must never automatically
        # grant this kernel another attempt. Marker is always the last write.
        attempt.parent.mkdir(parents=True, exist_ok=True)
        sync_dir(attempt.parent.parent)
        replace_file(attempt, (json.dumps(details, sort_keys=True) + '\n').encode())
        self.flush_esp()
        temporary = marker.with_name(marker.name + '.tmp')
        if temporary.is_symlink():
            raise Refused('aura-try.tmp is a symlink')
        replace_file(temporary, f'armed\n{relative}\n'.encode())
        os.replace(temporary, marker)
        sync_dir(marker.parent)
        self.flush_esp()
        print(f'Stage 2 trial armed for kernel {selected} at {relative}, sha256 {digest}; '
              f'live image kept; the next boot tries it once (unlock the disk in that boot '
              f'so it can commit)')

    def retry_trial(self):
        """Explicitly rearm a spent Stage 2 trial that fell back for one more boot."""
        if not self.supports_trial():
            raise Refused('Stage 1 does not support aura-try')
        target, candidate, receipt, marker, relative = self.trial_paths()
        current = self.marker(marker)
        if self.trial_running(current) or self.chosen('aurora,trial'):
            raise Refused('a trial is running; preserve its candidate until the next boot')
        if not current:
            raise Refused('no spent Stage 2 trial to retry')
        if current[1] != relative:
            raise Refused('another aura-try owns the ESP marker')
        if current[0] == 'armed':
            raise Refused('a Stage 2 trial is already armed')
        if current != ('spent', relative):
            raise Refused('no spent Stage 2 trial to retry')
        if not candidate.exists() or not receipt.exists():
            raise Refused(f'trial {relative} is missing its candidate or receipt')
        details = json.loads(receipt.read_text())
        if (not isinstance(details, dict) or details.get('path') != relative
                or not isinstance(details.get('kernel'), str)
                or not isinstance(details.get('sha256'), str)
                or not isinstance(details.get('dtb_offset'), int)
                or isinstance(details.get('dtb_offset'), bool)
                or not isinstance(details.get('generation'), int)
                or isinstance(details.get('generation'), bool)):
            raise Refused('trial receipt does not match this updater')
        self.validate_version(details['kernel'])
        payload = candidate.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        if digest != details['sha256']:
            raise Refused('trial candidate changed since it was armed')
        _, recorded = self.attempt(digest)
        if recorded != details or recorded.get('result') is not None:
            raise Refused('trial receipt does not match an uncommitted attempt')
        selected, _, _, _ = self.plan()
        if details['kernel'] != selected:
            raise Refused(f'spent trial is for kernel {details["kernel"]}, not {selected}')
        hold = self.stage1_hold(target) or self.downgrade_hold(payload, target)
        if hold:
            raise Refused(hold)
        self.verify_stage2(payload, details['dtb_offset'])
        older = [version for version in self.kernel_images()
                 if self.generation(version) < details['generation']]
        if older:
            raise Refused('retained kernels now require an older DT ABI generation: '
                          + ', '.join(sorted(older)))
        temporary = marker.with_name(marker.name + '.tmp')
        if temporary.is_symlink():
            raise Refused('aura-try.tmp is a symlink')
        replace_file(temporary, f'armed\n{relative}\n'.encode())
        os.replace(temporary, marker)
        sync_dir(marker.parent)
        self.flush_esp()
        print(f'Stage 2 trial rearmed for kernel {selected} at {relative}, sha256 {digest}; '
              f'live image kept; the next boot tries it once (unlock the disk in that boot '
              f'so it can commit)')

    def deferred_dt_devices(self):
        """DT-described devices on the kernel's deferred-probe pending list, with their reasons."""
        deferred = self.path('/sys/kernel/debug/devices_deferred')
        pending = {}
        # Absence of debugfs cannot prove that DT-described devices probed.
        for line in deferred.read_text().splitlines():
            if not line.strip():
                continue
            name = line.split()[0]
            if '/' in name or name in ('.', '..'):
                raise Refused('unrecognized deferred device name')
            if any(self.path('/sys/bus').glob(f'*/devices/{name}/of_node')):
                pending[name] = line.partition('\t')[2].strip()
        return pending

    def uevents(self):
        """Yield None once subscribed to kernel uevents, then (action, device name) per uevent,
        ('overflow', None) when the kernel dropped some, or ('quiet', None) after
        PROBE_QUIET_SECONDS without one."""
        with socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM, NETLINK_KOBJECT_UEVENT) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
            sock.bind((0, 1))
            sock.settimeout(PROBE_QUIET_SECONDS)
            yield None
            while True:
                try:
                    data = sock.recv(1 << 16)
                except TimeoutError:
                    yield 'quiet', None
                    continue
                except OSError as error:
                    if error.errno != errno.ENOBUFS:
                        raise
                    yield 'overflow', None
                    continue
                action, _, devpath = data.split(b'\0', 1)[0].decode('ascii', 'replace').partition('@')
                yield action, devpath.rpartition('/')[2]

    def probe_settled(self, name):
        """Whether a device has a bound driver or is gone."""
        devices = list(self.path('/sys/bus').glob(f'*/devices/{name}'))
        return not devices or any((device / 'driver').exists() for device in devices)

    def wait_probe(self):
        """On a trial boot, return once no DT-described device is in deferred probe.

        A deferred device can be waiting on something that settles after
        multi-user.target: apple-mcc waits for the DCP to retire the boot
        framebuffer, a hot-enumerated PCIe function for its supplier. It leaves
        the pending list only by binding or by going away, so wait for those
        uevents rather than judge one sample. Each bind also moves every pending
        device off the list while the kernel probes it again, and one that defers
        again goes back on it without a uevent; the kernel shows no sign of a
        retry still running, so a quiet list proves nothing. A device seen
        pending is therefore waited for until it binds or goes away, looking again
        after PROBE_QUIET_SECONDS without a uevent. A device that never binds (one
        whose probe ended in an error, too) keeps this waiting, and
        aurora-stage2-guard.timer returns the trial as for any boot that does not
        commit. Run outside the updater's lock, so the guard can take it.
        """
        if not self.chosen('aurora,trial'):
            return
        events = self.uevents()
        try:
            next(events)  # Subscribed before the first look: no bind is missed.
            seen = {}
            shown = None
            while True:
                pending = self.deferred_dt_devices()
                seen.update(pending)
                waiting = {name: reason for name, reason in seen.items()
                           if name in pending or not self.probe_settled(name)}
                if not waiting:
                    return
                if waiting != shown:
                    print('aurora-stage2-commit: waiting for deferred DT devices to bind: '
                          + '; '.join(f'{name} ({reason or "no reason given"})'
                                      for name, reason in sorted(waiting.items())), flush=True)
                    shown = waiting
                for action, name in events:
                    if action in ('quiet', 'overflow') or (action in ('bind', 'remove') and name in waiting):
                        break
        finally:
            events.close()

    def sanity(self):
        source = subprocess.check_output(['findmnt', '-nro', 'SOURCE', '--target', '/'], text=True).strip()
        devices = subprocess.check_output(['lsblk', '-snro', 'KNAME', source.split('[')[0]], text=True).split()
        if not any(re.fullmatch(r'nvme\d+n\d+(?:p\d+)?', name) for name in devices):
            raise Refused('root is not mounted on NVMe')
        if pending := self.deferred_dt_devices():
            raise Refused(f'DT device still deferred: {min(pending)}')
        tree = self.path('/proc/device-tree')
        devices = list(self.path('/sys/bus/platform/devices').glob('*/of_node'))
        for compatible in tree.rglob('compatible'):
            values = compatible.read_bytes().split(b'\0')
            if not any(re.fullmatch(rb'apple,(?:[a-z0-9]+-)?dcp(?:ext)?', value) for value in values):
                continue
            node = compatible.parent
            ancestors = [node] + list(node.parents)[:len(node.relative_to(tree).parts) - 1]
            if any((p / 'status').exists() and (p / 'status').read_bytes().rstrip(b'\0')
                   not in (b'ok', b'okay') for p in ancestors):
                continue
            bound = [p for p in devices if p.resolve() == node.resolve()]
            if not bound or not all((p.parent / 'driver').is_dir() for p in bound):
                raise Refused(f'DCP is not bound: {node.relative_to(tree)}')

    def has_pending_attempt(self, candidate, relative):
        """True if candidate matches a pending updater-recorded Stage 2 trial attempt."""
        if candidate.is_symlink() or not candidate.is_file():
            return False
        digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
        _, recorded = self.attempt(digest)
        return (isinstance(recorded, dict)
                and recorded.get('path') == relative
                and recorded.get('sha256') == digest
                and recorded.get('result') is None)

    def guard(self):
        # Keep the one-shot fallback even if Linux feeds the hardware watchdog
        # but never reaches the commit service or fails its DT checks.
        _, candidate, receipt, marker, relative = self.trial_paths()
        try:
            current = self.marker(marker)
        except Refused:
            return
        if self.chosen('aurora,trial') != relative or current != ('spent', relative):
            return
        if not receipt.exists() and not self.has_pending_attempt(candidate, relative):
            return
        print(f'aurora-stage2-guard: trial {relative} was not committed; rebooting to the configured Stage 2', flush=True)
        subprocess.run(['systemctl', '--no-block', 'reboot'], check=True)

    def commit(self):
        target, candidate, receipt, marker, relative = self.trial_paths()
        try:
            current = self.marker(marker)
        except Refused:
            # Stage 1 accepts markers with trailing lines or comments that this
            # updater never writes. Leave a hand-written or foreign marker alone
            # instead of failing aurora-stage2-commit on every boot.
            print('aurora-stage2-commit: unrecognized aura-try marker; '
                  'that trial is not managed here, leaving it untouched')
            return
        trial = self.chosen('aurora,trial')
        if not current:
            return
        if current[1] != relative:
            # A trial armed by hand with aura-try (or by another tool) is not
            # this updater's to commit: leave its marker and image alone.
            print(f'aurora-stage2-commit: the aura-try marker names {current[1]}, not {relative}; '
                  'that trial is not managed here, nothing to commit')
            return
        if current[0] == 'spent' and not trial:
            print(f'aurora-stage2-commit: trial {relative} fell back; live Stage 2 kept, '
                  f'candidate left for inspection (if the trial stopped before unlocking '
                  f'the disk, run {self.retry_command!r} to try it once more)')
            return
        if current != ('spent', relative) or trial != relative:
            return
        if not receipt.exists():
            if self.has_pending_attempt(candidate, relative):
                raise Refused(f'trial {relative} is missing its updater receipt')
            # A trial armed by hand naming the updater's own .next path has no
            # updater receipt or pending attempt and cannot be committed here.
            print(f'aurora-stage2-commit: trial {relative} has no updater receipt; '
                  'that trial is not managed here, leaving it untouched')
            return
        details = json.loads(receipt.read_text())
        self.validate_version(details['kernel'])
        attempt, recorded = self.attempt(details['sha256'])
        if recorded != details or details['path'] != relative:
            raise Refused('trial receipt does not match its recorded attempt')
        payload = candidate.read_bytes()
        if hashlib.sha256(payload).hexdigest() != details['sha256']:
            raise Refused('trial candidate changed since it was armed')
        self.verify_stage2(payload, details['dtb_offset'])
        older = [version for version in self.kernel_images()
                 if self.generation(version) < details['generation']]
        if older:
            raise Refused('retained kernels now require an older DT ABI generation: ' + ', '.join(sorted(older)))
        self.sanity()
        previous = target.read_bytes()
        replace_file(target.with_name(target.name + '.prev'), previous)
        self.flush_esp()
        try:
            # Same-directory rename publishes exactly the verified trial file.
            os.replace(candidate, target)
            sync_dir(target.parent)
            self.flush_esp()
            if hashlib.sha256(target.read_bytes()).hexdigest() != details['sha256']:
                raise Refused('committed Stage 2 read-back sha256 mismatch')
        except (OSError, Refused, subprocess.SubprocessError):
            if not candidate.exists():
                replace_file(candidate, payload)
            replace_file(target, previous)
            self.flush_esp()
            raise
        marker.unlink()
        sync_dir(marker.parent)
        self.flush_esp()
        print(f'aurora-stage2-commit: committed {relative}, sha256 {details["sha256"]}; backup {target.name}.prev')
        # The marker removal above is the commit. Recording the result lets a
        # later update try this exact candidate again; failing to record it
        # only keeps that candidate from another automatic trial.
        try:
            committed = self.attempts() / details['sha256']
            replace_file(committed, (json.dumps(dict(details, result='committed'), sort_keys=True) + '\n').encode())
            if attempt != committed:
                attempt.unlink()
                sync_dir(attempt.parent)
        except OSError as error:
            print(f'aurora-stage2-commit: could not record the committed attempt: {error}')

    def sign(self, payload):
        """Hand the composed Stage 2 to aurora-secboot ("stage2 hook"), which signs it with the
        owner's Stage 2 key when Stage 2 signing is on and returns it unchanged otherwise. A Stage 1
        that enforces signatures refuses an unsigned Stage 2, so a failure keeps the last one."""
        signer = self.path(self.env.get('AURORA_STAGE2_SIGNER', '/usr/bin/aurora-secboot'))
        if not signer.is_file():
            return payload
        with tempfile.TemporaryDirectory(prefix='aurora-stage2-sign.') as work:
            source, signed = Path(work) / 'stage2', Path(work) / 'stage2.signed'
            source.write_bytes(payload)
            result = subprocess.run([str(signer), 'stage2', 'hook', str(source), str(signed)],
                                    capture_output=True, text=True)
            if result.returncode:
                detail = (result.stderr or result.stdout).strip().splitlines()
                raise Refused('Stage 2 signing failed: ' + (detail[-1] if detail else f'exit {result.returncode}'))
            output = signed.read_bytes()
        # Signing only appends a trailer; the composed image itself stays as built.
        if output[:len(payload)] != payload:
            raise Refused('the Stage 2 signer changed the composed image')
        if self.ctxr_board() and len(output) > 16 * 1024 * 1024:
            raise Refused('signed CTXR Stage 2 exceeds the 16 MiB slot; keeping the working images')
        for line in result.stdout.splitlines():
            print(line)
        return output

    def apply(self):
        selected, source, own, payload = self.plan()
        payload = self.sign(payload)
        target = self.target()
        if target.is_symlink():
            raise Refused('Stage 2 target is a symlink')
        # Make the versioned boot DTB directory complete before exposing it.
        destination = self.path(f'/boot/dtb-{selected}')
        if destination.exists():
            if self.tree(destination) != own:
                raise Refused(f'{destination} differs from the installed kernel DTBs')
        else:
            staged = Path(tempfile.mkdtemp(prefix='.dtb-', dir=self.path('/boot')))
            try:
                for p in source.iterdir():
                    if p.is_dir():
                        shutil.copytree(p, staged / p.name)
                    else:
                        shutil.copy2(p, staged / p.name)
                for p in staged.rglob('*'):
                    if p.is_file():
                        with p.open('rb') as stream:
                            os.fsync(stream.fileno())
                for p in sorted((p for p in staged.rglob('*') if p.is_dir()), reverse=True):
                    sync_dir(p)
                sync_dir(staged)
                os.rename(staged, destination)
                sync_dir(destination.parent)
            finally:
                if staged.exists():
                    shutil.rmtree(staged)
        previous = target.read_bytes() if target.exists() else None
        if previous is not None and self.supports_trial():
            if previous != payload:
                self.stage_trial(selected, payload)
            else:
                unloaded = self.stage1_hold(target)
                self.withdraw_stale_trial(selected, reason=unloaded)
                if unloaded:
                    self.keep(selected, target, unloaded)
        elif previous != payload and (hold := self.stage2_hold(target, payload)):
            self.keep(selected, target, hold)
        elif previous != payload:
            # Finish and sync the candidate before changing even the backup.
            fd, name = tempfile.mkstemp(prefix='.boot.bin.', dir=target.parent)
            staged = Path(name)
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(payload)
                    stream.flush()
                    os.fchmod(stream.fileno(), 0o644)
                    os.fsync(stream.fileno())
                if staged.read_bytes() != payload:
                    raise Refused('Stage 2 read-back failed')
                if previous is not None:
                    replace_file(target.with_name(target.name + '.old'), previous)
                os.replace(staged, target)
                sync_dir(target.parent)
            finally:
                staged.unlink(missing_ok=True)
        elif (unloaded := self.stage1_hold(target)):
            self.keep(selected, target, unloaded)
        link = self.path('/boot/dtb')
        if self.env.get('AURORA_FIRMWARE_DT') == 'True':
            # Preserve grubby's firmware-DT policy, but defer link removal
            # until the complete Stage 2 has been durably staged.
            if link.is_symlink():
                link.unlink()
                sync_dir(link.parent)
            print(f'Stage 2 {"left unchanged" if self.held else "verified"} at {target}; firmware DT policy retained')
            return
        if not link.is_symlink() or os.readlink(link) != destination.name:
            fd, name = tempfile.mkstemp(prefix='.dtb-link-', dir=link.parent)
            os.close(fd)
            temporary = Path(name)
            temporary.unlink()
            try:
                temporary.symlink_to(destination.name)
                os.replace(temporary, link)
                sync_dir(link.parent)
            finally:
                temporary.unlink(missing_ok=True)
        print(f'Stage 2 {"left unchanged" if self.held else "verified"} at {target}; /boot/dtb -> {destination.name}')

    def next_boot_images(self):
        """The Stage 2 images the next boot can start.

        Stage 1 starts the target, or an armed trial. A running trial can
        still commit its candidate over the target during this boot.
        """
        images = [self.target()]
        esp = self.env.get('ESP_ROOT')
        current = self.marker(self.path(esp) / 'aura-try') if esp else None
        if current:
            state, relative = current
            if not re.fullmatch(r'[A-Za-z0-9_./-]+', relative) or any(
                    part in ('', '.', '..') for part in relative.split('/')):
                raise Refused(f'invalid aura-try path {relative!r}')
            trial = self.path(esp) / relative
            if (state == 'armed' or self.chosen('aurora,trial') == relative) and (
                    trial.exists() or trial.is_symlink()):
                images.append(trial)
        return images

    def board_dtbs(self, image, board):
        """Every distinct device tree for this board in a Stage 2, in image order.

        aura may carry several trees for one board and picks among them by the
        firmware's payload profile, so any of them can be the one Linux gets.
        """
        found = []
        for blob in stage2_dtbs(image):
            with tempfile.NamedTemporaryFile(suffix='.dtb') as stream:
                stream.write(blob)
                stream.flush()
                compatible = subprocess.run(['fdtget', '-t', 's', stream.name, '/', 'compatible'],
                                            capture_output=True, text=True)
            if not compatible.returncode and board in compatible.stdout.split() and blob not in found:
                found.append(blob)
        return found

    def finish_add(self):
        """Whether kernel-install may finish adding a kernel whose Stage 2 update was refused.

        kernel-install stops at the first plugin that fails, before the
        kernel's initramfs and boot entry, and leaves the package installed
        without them. Stage 2 is kept either way. The added kernel boots it
        when every image the next boot can start hands this Mac a device tree
        that an installed kernel of the same DT ABI generation ships: within a
        generation, device trees change only compatibly.
        """
        if self.action != 'add':
            raise Refused('finishing requires an add action')
        try:
            board = self.board()
            if board is None:
                raise Refused("this Mac's board is unknown")
            generation = self.generation(self.version)
            shipped = {}
            for version in self.kernel_images():
                try:
                    if self.generation(version) != generation:
                        continue
                    for blob in self.tree(self.dtb_dir(version)).proof(board).values():
                        shipped.setdefault(blob, version)
                except (Refused, OSError, subprocess.SubprocessError):
                    continue  # A kernel without provable trees proves nothing.
            sources = []
            for image in self.next_boot_images():
                name = self.esp_relative(image)
                if image.is_symlink() or not image.is_file():
                    raise Refused(f'{name} is not a regular file')
                trees = self.board_dtbs(image.read_bytes(), board)
                if not trees:
                    raise Refused(f'{name} has no {board} device tree')
                # Which tree aura hands Linux depends on the firmware's payload
                # profile: every one of them must be shipped, or none is proven.
                if any(tree not in shipped for tree in trees):
                    some = 'every' if len(trees) > 1 else 'the'
                    raise Refused(f'no installed kernel of DT ABI generation {generation} '
                                  f'ships {some} {board} device tree in {name}')
                kernels = sorted({shipped[tree] for tree in trees})
                sources.append(f'{name} carries the {board} device tree'
                               f'{"s" if len(trees) > 1 else ""} of kernel {", ".join(kernels)}')
        except (Refused, OSError, ValueError, subprocess.SubprocessError) as error:
            print(f'update-aura: kernel-install stops before kernel {self.version} gets an initramfs '
                  f'and a boot entry: it cannot be shown to boot the kept Stage 2 ({error}). '
                  f'Fix the problem above, then finish with '
                  f'`sudo kernel-install add {self.version} /usr/lib/modules/{self.version}/vmlinuz`',
                  file=sys.stderr)
            return False
        print(f'update-aura: WARNING: Stage 2 was not updated for kernel {self.version}. It is installed '
              f'anyway, since it boots the kept Stage 2 with DT ABI generation {generation} device trees: '
              f'{"; ".join(sources)}. Fix the problem above, then run `sudo update-aura` to compose '
              f'Stage 2 from kernel {self.version}', file=sys.stderr)
        return True

    def drop_removed_link(self):
        link = self.path('/boot/dtb')
        if link.is_symlink() and os.readlink(link) in (
                f'dtb-{self.version}', f'/boot/dtb-{self.version}'):
            link.unlink()
            sync_dir(link.parent)

    def cleanup_remove(self):
        if self.action != 'remove':
            raise Refused('erase cleanup requires a remove action')
        self.drop_removed_link()
        print('Stage 2 refresh deferred; continuing removal of the erased kernel boot files')

    # A removal inside a package transaction cannot tell what GRUB boots next:
    # the transaction may add kernels after it, the removed one too when it is
    # reinstalled. It leaves Stage 2 to their add phases and to a refresh once
    # the transaction ends, both run from RPM file triggers.

    def transaction_record(self):
        return self.path('/run/update-aura/transaction')

    def legacy_transaction_record(self):
        # LEGACY-ASAHI(2027-02-28): an in-flight upgrade from update-aura < 20261124-10
        # wrote its --transaction-begin record here before this package unpacked.
        return self.path('/run/update-m1n1/transaction')

    def process_stat(self, pid):
        """The fields of /proc/<pid>/stat after the command name, or None."""
        try:
            return self.path(f'/proc/{int(pid)}/stat').read_text().rpartition(')')[2].split()
        except (OSError, ValueError):
            return None

    def process_start(self, pid):
        """A running process's start time, which tells it from a later one with its pid."""
        fields = self.process_stat(pid)
        return fields[19] if fields and len(fields) > 19 else None

    def runs_under(self, ancestor):
        """True when this process descends from the process with pid ancestor."""
        pid, seen = os.getpid(), set()
        while pid > 1 and pid not in seen:
            if pid == ancestor:
                return True
            seen.add(pid)
            fields = self.process_stat(pid)
            try:
                pid = int(fields[1])
            except (TypeError, IndexError, ValueError):
                return False
        return False

    def begin_transaction(self):
        """Record the package transaction that is about to remove kernels."""
        pid = self.env.get('AURORA_RPM_TRANSACTION_PID', '')
        start = self.process_start(pid) if re.fullmatch(r'[1-9][0-9]*', pid) and pid != '1' else None
        if start is None:
            print('update-aura: no package transaction process; kernel removals update Stage 2 at once',
                  file=sys.stderr)
            return
        record = self.transaction_record()
        record.parent.mkdir(parents=True, exist_ok=True)
        replace_file(record, (json.dumps({'pid': int(pid), 'start': start, 'deferred': []}) + '\n').encode())
        self.legacy_transaction_record().unlink(missing_ok=True)

    def transaction(self):
        """The running package transaction's record, or None. A stale one is dropped."""
        for path in (self.transaction_record(), self.legacy_transaction_record()):
            try:
                record = json.loads(path.read_text())
                live = (isinstance(record, dict) and isinstance(record.get('deferred'), list)
                        and record.get('start') is not None
                        and self.process_start(record.get('pid')) == record['start'])
            except FileNotFoundError:
                continue
            except (OSError, ValueError, TypeError):
                live = False
            if not live:
                path.unlink(missing_ok=True)
                continue
            return record
        return None

    def defer_remove(self):
        """Inside a package transaction, leave this removal's Stage 2 to the transaction."""
        if self.action != 'remove':
            raise Refused('deferring requires a remove action')
        record = self.transaction()
        if record is None:
            return False
        # Only the transaction's own remove phases (rpm, its scriptlet,
        # kernel-install, this hook) leave Stage 2 to it. A record whose process
        # outlived the transaction without its closing triggers, as in a daemon
        # such as packagekitd, must not defer a removal run from elsewhere: no
        # refresh would follow it. The record stays for its own transaction.
        if not self.runs_under(int(record['pid'])):
            return False
        # kernel-install removes /boot/dtb-<version> next.
        self.drop_removed_link()
        if self.version not in record['deferred']:
            record['deferred'].append(self.version)
        dest = self.transaction_record()
        dest.parent.mkdir(parents=True, exist_ok=True)
        replace_file(dest, (json.dumps(record) + '\n').encode())
        self.legacy_transaction_record().unlink(missing_ok=True)
        print(f'update-aura: kernel {self.version} removed inside a package transaction; '
              'Stage 2 follows the kernels it adds and what GRUB boots after it')
        return True

    def end_transaction(self):
        """Drop the transaction record. True when its removals left Stage 2 to now."""
        due = False
        for path in (self.transaction_record(), self.legacy_transaction_record()):
            try:
                record = json.loads(path.read_text())
                if record['deferred']:
                    due = True
            except FileNotFoundError:
                continue
            except (OSError, ValueError, TypeError, KeyError):
                due = True  # Unreadable: a refresh is always safe.
            path.unlink(missing_ok=True)
        return due


REFUSALS = (Refused, OSError, ValueError, subprocess.SubprocessError)


def refuse(error):
    print(f'update-aura: {error}; keeping the last complete Stage 2 and trial evidence', file=sys.stderr)


def main(argv=None, root=Path('/'), env=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    # After a refused --check for an added kernel: exit 0 when kernel-install may finish adding it.
    parser.add_argument('--finish-add', action='store_true')
    parser.add_argument('--commit', action='store_true')
    parser.add_argument('--guard', action='store_true')
    parser.add_argument('--retry', action='store_true')
    parser.add_argument('--wait-probe', action='store_true')
    parser.add_argument('--cleanup-remove', action='store_true')
    # Exit 0 when the removal was left to the running package transaction.
    parser.add_argument('--defer-remove', action='store_true')
    parser.add_argument('--transaction-begin', action='store_true')
    # Exit 0 when removals in the finished transaction left Stage 2 to a refresh.
    parser.add_argument('--transaction-end', action='store_true')
    parser.add_argument('--allow-downgrade', action='store_true')
    args = parser.parse_args(argv)
    try:
        update = Update(root, env, allow_downgrade=args.allow_downgrade)
        if args.guard:
            update.guard()
        elif args.wait_probe:
            update.wait_probe()
        elif args.commit:
            update.commit()
        elif args.retry:
            update.retry_trial()
        elif args.cleanup_remove:
            update.cleanup_remove()
        elif args.defer_remove:
            return 0 if update.defer_remove() else 1
        elif args.transaction_begin:
            update.begin_transaction()
        elif args.transaction_end:
            return 0 if update.end_transaction() else 1
        elif args.check:
            update.plan()
        elif args.finish_add:
            return 0 if update.finish_add() else 1
        elif update.action == 'add':
            try:
                update.apply()
            except REFUSALS as error:
                refuse(error)
                return 0 if update.finish_add() else 1
        else:
            update.apply()
    except REFUSALS as error:
        refuse(error)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
