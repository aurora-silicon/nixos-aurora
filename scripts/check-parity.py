#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check the finished installer root's Aurora payloads and early sequencer."""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import subprocess

spec = importlib.util.spec_from_file_location('basics', Path(__file__).with_name('check-basics.py'))
basics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(basics)

FLATPAK_BRANCHES = tuple(sorted(json.loads(
    (Path(__file__).resolve().parents[1] / 'flatpak-gl/sdk-lock.json').read_text())))
# Modules the image's actual initrd must carry: the sequencer, and the display
# chain with its PMP, display audio DMA controller (apple-admac) and every
# external display's Type-C and DP PHY. An external DCP whose PHY only reaches
# it from the root gives up at the deferred probe timeout and leaves its
# display off; an unbound display ADMAC holds T8152's isochronous DART active
# and fails dcp_iboot_wait_audio_dma_idle() with -EBUSY.
INITRD_MODULES = ('snd-seq', 'apple-admac', 'apple-pmp', 'appledrm', 'mux-apple-display-crossbar',
                  'i2c-pasemi-platform', 'tps6598x', 'phy-apple-atc', 'phy-ti-cd2e22', 'phy-apple-dptx',
                  'atc-t6050-dp', 'phy-apple-t6040-usb2')
# install_ids=1 promises these to the installer. Check the initrd on disk,
# including the shared adapter behind the NixOS entry point.
INSTALL_ID_TOOLS = ('aurora-initrd-root', 'aurora-initrd-root.sh', 'tune2fs', 'e2fsck', 'btrfstune', 'find', 'rm')
MODULE_FILE = re.compile(r'(?:^|/)([^/]+)\.ko(?:\.(?:xz|gz|zst))?$')


def cpio_names(stream):
    """Read newc archives without extracting or holding the initrd in memory."""
    def discard(size):
        while size:
            block = stream.read(min(size, 1024 * 1024))
            if not block:
                raise ValueError('truncated initrd')
            size -= len(block)
    while True:
        # Newc archives may have zero padding or another concatenated archive.
        first = stream.read(1)
        while first == b'\0':
            first = stream.read(1)
        if not first:
            return
        header = first + stream.read(109)
        if len(header) != 110 or header[:6] not in (b'070701', b'070702'):
            raise ValueError('invalid newc initrd header')
        fields = [int(header[start:start + 8], 16) for start in range(6, 110, 8)]
        size, namesize = fields[6], fields[11]
        if not 0 < namesize <= 4096:
            raise ValueError('invalid initrd filename length')
        name = stream.read(namesize)
        if len(name) != namesize or name[-1:] != b'\0':
            raise ValueError('truncated initrd filename')
        discard(-(110 + namesize) % 4)
        yield name[:-1].decode()
        discard(size)
        discard(-size % 4)


def check_initrd(path):
    with path.open('rb') as stream:
        magic = stream.read(6)
    tool = next((tool for prefix, tool in ((b'\x28\xb5\x2f\xfd', 'zstd'), (b'\x1f\x8b', 'gzip'),
                 (b'\xfd7zXZ\x00', 'xz'), (b'\x04\x22\x4d\x18', 'lz4')) if magic.startswith(prefix)), None)
    if tool:
        with subprocess.Popen([tool, '-dc', str(path)], stdout=subprocess.PIPE) as process:
            names = list(cpio_names(process.stdout))
            if process.wait() != 0:
                raise ValueError('initrd decompression failed')
    else:
        with path.open('rb') as stream:
            names = list(cpio_names(stream))
    # modprobe treats - and _ in module names alike.
    carried = {match.group(1).replace('_', '-') for match in map(MODULE_FILE.search, names) if match}
    missing = [module for module in INITRD_MODULES if module not in carried]
    files = {name.rsplit('/', 1)[-1] for name in names}
    missing.extend(tool for tool in INSTALL_ID_TOOLS if tool not in files)
    if missing:
        raise ValueError('the image initrd does not carry ' + ', '.join(missing))


def check(root):
    data = json.loads(root.text(f'{root.etc}/aurora/parity.json') or '{}')
    defaults = data.get('defaults', {})
    required = {'skipLockedControls', 'initrdSequencer', 'malcontentSignal', 'flatpakGL', 'fexMesa'}
    if data.get('schema') != 1 or set(defaults) != required or not all(value is True for value in defaults.values()):
        raise ValueError('the image does not enable every Aurora parity default')
    payloads = [
            ('kernel', 'aurora-source-commit', data['kernelCommit']),
            ('mesa', '.aurora-mesa-commit', data['mesaCommit']),
            ('audio', '.aurora-audio-commit', data['audioCommit']),
            ('ucm', '.aurora-ucm-commit', data['ucmCommit']),
            ('fexMesa', '.aurora-mesa-commit', data['mesaCommit'])]
    payloads.extend(('flatpakGL', f'aurora-mesa-commit.{branch}', data['mesaCommit'])
                    for branch in FLATPAK_BRANCHES)
    for key, file, commit in payloads:
        if (root.text(f'{data[key]}/{file}') or '').strip() != commit:
            raise ValueError(f'{key}/{file}: missing or stale image payload')
    for arch in ('lib64', 'lib'):
        # Either Mesa name: libvulkan_aurora.so, or libvulkan_asahi.so before the rename.
        if not any(root.path(f'{data["fexMesa"]}/usr/{arch}/libvulkan_{name}.so').is_file()
                   for name in ('aurora', 'asahi')):
            raise ValueError(f'FEX Mesa {arch} is missing')
    if not root.path(f'{data["alsaUtils"]}/bin/alsactl').is_file():
        raise ValueError('the patched ALSA utilities are missing')
    mic = root.text(f'{data["ucm"]}/share/alsa/ucm2/conf.d/aop_audio/3chan/HiFi.conf') or ''
    arraymic = root.text(f'{data["ucm"]}/share/alsa/ucm2/conf.d/aop_audio/ArrayMic.conf') or ''
    micjack = root.text(f'{data["ucm"]}/share/alsa/ucm2/conf.d/aop_audio/MicJack.conf') or ''
    if ('Include.arraymic.File "/conf.d/aop_audio/ArrayMic.conf"' not in mic
            or 'Include.micjack.File "/conf.d/aop_audio/MicJack.conf"' not in arraymic
            or 'JackControl "Internal Mic Jack"' not in micjack):
        raise ValueError('the installed UCM profiles do not carry the microphone lid jack')
    for branch in FLATPAK_BRANCHES:
        if not root.path(f'{data["flatpakGL"]}/refs/heads/runtime/org.freedesktop.Platform.GL.aurora/aarch64/{branch}').is_file():
            raise ValueError(f'Flatpak GL {branch} is missing')
    for variant in ('v2-t0', 'v3-t0', 'v3-t1', 'v3-t2', 'v4-t0', 'v5-t0', 'v5-t1', 'v5-t2'):
        if not root.path(f'{data["avdFirmware"]}/lib/firmware/apple/avd-fw-{variant}.bin').is_file():
            raise ValueError(f'AVD firmware {variant} is missing')
    check_initrd(root.path(f'{root.system}/initrd'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('--system', required=True)
    args = parser.parse_args()
    check(basics.Root(args.root, args.system))
    print('aurora parity: image payloads and initrd: ok')
