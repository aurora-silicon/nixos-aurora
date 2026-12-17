#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline tests for aurora-sep-identity-mirror (no SEP, no ESP, no root)."""

import builtins
import io
import json
import os
import pathlib
import subprocess
import tempfile
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = next(p for p in (ROOT / 'packages/aurora-sep/aurora-sep-identity-mirror',
                          ROOT / 'sep/aurora-sep-identity-mirror') if p.exists())
PARTUUID = '0b3a2c1d-0000-4000-8000-00000000e5b1'


def load():
    # Compiled here, so no bytecode cache is written next to the packaged file.
    module = types.ModuleType('aurora_sep_identity_mirror')
    module.__file__ = str(SCRIPT)
    exec(compile(SCRIPT.read_text(), str(SCRIPT), 'exec'), module.__dict__)
    return module


class Mirror(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = pathlib.Path(self.tmp.name)
        self.sys = base / 'sys'
        self.dt = base / 'dt'
        self.esp = base / 'esp'
        self.esp.mkdir()
        (self.dt / 'chosen').mkdir(parents=True)
        (self.dt / 'chosen/aurora,efi-system-partition').write_bytes(PARTUUID.upper().encode() + b'\0')
        self.m = load()
        self.m.WAIT = 0
        self.m.DIAG = str(self.sys / '*.sep/diag/os_identity')
        self.m.DT = str(self.dt) + '/'
        self.m.ESP_MOUNTS = (str(self.esp), '/boot')
        self.modprobe = ''
        self.cmdline = 'root=UUID=x quiet\n'
        self.tran = 'nvme'
        self.mount = str(self.esp)
        self.m.subprocess = types.SimpleNamespace(run=self.fake_run)
        real_open = builtins.open
        self.m.open = lambda path, *a, **k: (io.StringIO(self.cmdline) if path == '/proc/cmdline'
                                             else real_open(path, *a, **k))
        self.file = self.esp / 'aurora/sep-os-identity'

    # subprocess.run stand-in for modprobe -c and lsblk
    def fake_run(self, argv, **kwargs):
        if argv[0] == 'modprobe':
            return subprocess.CompletedProcess(argv, 0, self.modprobe, '')
        if argv[0] == 'lsblk':
            disk = {'path': '/dev/nvme0n1', 'pkname': None, 'partuuid': None, 'rm': False,
                    'hotplug': False, 'tran': self.tran, 'mountpoints': [None],
                    'children': [{'path': '/dev/nvme0n1p4', 'pkname': '/dev/nvme0n1',
                                  'partuuid': PARTUUID, 'rm': False, 'hotplug': False,
                                  'tran': None, 'mountpoints': [self.mount]}]}
            return subprocess.CompletedProcess(argv, 0, json.dumps({'blockdevices': [disk]}), '')
        raise AssertionError(argv)

    def diag(self, value):
        d = self.sys / 'soc.sep/diag'
        d.mkdir(parents=True, exist_ok=True)
        (d / 'os_identity').write_text(value + '\n')

    def test_explicit_writes_identity(self):
        self.diag('explicit')
        self.modprobe = 'options apple-sep os_uuid_hi=0x0011223344556677 os_uuid_lo=0x8899aabbccddeeff\n'
        self.assertEqual(self.m.main(), 0)
        self.assertEqual(self.file.read_bytes(), b'00112233-4455-6677-8899-aabbccddeeff\n')
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.file.with_name('sep-os-identity.tmp').exists())

    def test_explicit_from_cmdline_and_unchanged_file_kept(self):
        self.diag('explicit')
        self.cmdline = 'quiet apple_sep.os_uuid_hi=1 apple-sep.os_uuid_lo=010\n'
        self.assertEqual(self.m.main(), 0)
        self.assertEqual(self.file.read_bytes(), b'00000000-0000-0001-0000-000000000008\n')
        os.utime(self.file, (1, 1))
        self.assertEqual(self.m.main(), 0)
        self.assertEqual(self.file.stat().st_mtime, 1)

    def test_explicit_replaces_stale_identity(self):
        self.diag('explicit')
        self.file.parent.mkdir()
        self.file.write_bytes(b'stale\n')
        self.modprobe = 'options apple_sep os_uuid_lo=2\n'
        self.assertEqual(self.m.main(), 0)
        self.assertEqual(self.file.read_bytes(), b'00000000-0000-0000-0000-000000000002\n')

    def test_dashed_parameter_names(self):
        self.diag('explicit')
        self.modprobe = 'options apple_sep os-uuid-hi=3\n'
        self.cmdline = 'apple-sep.os-uuid_lo=4\n'
        self.assertEqual(self.m.main(), 0)
        self.assertEqual(self.file.read_bytes(), b'00000000-0000-0003-0000-000000000004\n')

    def test_conflicting_values_leave_file(self):
        self.diag('explicit')
        self.modprobe = 'options apple_sep os_uuid_hi=1\n'
        self.cmdline = 'apple_sep.os_uuid_hi=2\n'
        self.assertEqual(self.m.main(), 0)
        self.assertFalse(self.file.exists())

    def test_explicit_without_parameters_leaves_file(self):
        self.diag('explicit')
        self.assertEqual(self.m.main(), 0)
        self.assertFalse(self.file.exists())

    def test_chosen_and_unavailable_remove_file(self):
        for value in ('chosen', 'unavailable'):
            with self.subTest(value=value):
                self.diag(value)
                self.file.parent.mkdir(exist_ok=True)
                self.file.write_bytes(b'x\n')
                self.assertEqual(self.m.main(), 0)
                self.assertFalse(self.file.exists())
                self.assertEqual(self.m.main(), 0)

    def test_undecided_or_no_sep_does_nothing(self):
        self.file.parent.mkdir()
        self.file.write_bytes(b'x\n')
        self.assertEqual(self.m.main(), 0)
        self.diag('unknown')
        self.assertEqual(self.m.main(), 0)
        self.assertTrue(self.file.exists())

    def test_external_or_unmounted_esp_untouched(self):
        self.diag('chosen')
        self.file.parent.mkdir()
        self.file.write_bytes(b'x\n')
        self.tran = 'usb'
        self.assertEqual(self.m.main(), 0)
        self.assertTrue(self.file.exists())
        self.tran = 'nvme'
        self.mount = '/mnt/elsewhere'
        self.assertEqual(self.m.main(), 0)
        self.assertTrue(self.file.exists())

    def test_legacy_asahi_property(self):
        (self.dt / 'chosen/aurora,efi-system-partition').rename(self.dt / 'chosen/asahi,efi-system-partition')
        self.diag('explicit')
        self.modprobe = 'options apple_sep os_uuid_hi=5\n'
        self.assertEqual(self.m.main(), 0)
        self.assertTrue(self.file.exists())

    def test_kernel_u64(self):
        self.assertEqual(self.m.kernel_u64('0x10'), 16)
        self.assertEqual(self.m.kernel_u64('010'), 8)
        self.assertEqual(self.m.kernel_u64('+7'), 7)
        self.assertEqual(self.m.kernel_u64('0'), 0)
        with self.assertRaises(ValueError):
            self.m.kernel_u64('0x1' + '0' * 16)


if __name__ == '__main__':
    unittest.main()
