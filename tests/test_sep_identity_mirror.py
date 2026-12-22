#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline tests for aurora-sep-identity-mirror (no SEP, no ESP, no root)."""

import builtins
import contextlib
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import traceback
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = next(p for p in (ROOT / 'packages/aurora-sep/aurora-sep-identity-mirror',
                          ROOT / 'sep/aurora-sep-identity-mirror') if p.exists())
PARTUUID = '0b3a2c1d-0000-4000-8000-00000000e5b1'
HI = '0x0011223344556677'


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
        self.tran = 'nvme'
        self.mount = str(self.esp)
        self.m.subprocess = types.SimpleNamespace(run=self.fake_run)
        real_open = builtins.open
        def guarded_open(path, *a, **k):
            if str(path) == '/proc/cmdline':
                raise AssertionError('helper should read modprobe -c, not /proc/cmdline')
            return real_open(path, *a, **k)
        self.m.open = guarded_open
        self.file = self.esp / 'aurora/sep-os-identity'

    # subprocess.run stand-in for modprobe -c and lsblk
    def fake_run(self, argv, **kwargs):
        if argv[0] == 'modprobe':
            out = self.modprobe.encode() if isinstance(self.modprobe, str) else self.modprobe
            return subprocess.CompletedProcess(argv, 0, out, b'')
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
        # Equivalent to: quiet apple_sep.os_uuid_hi=1 apple-sep.os_uuid_lo=010
        self.modprobe = 'options apple_sep os_uuid_hi=1\noptions apple_sep os_uuid_lo=010\n'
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
        self.modprobe = 'options apple_sep os-uuid-hi=3\noptions apple_sep os-uuid_lo=4\n'
        self.assertEqual(self.m.main(), 0)
        self.assertEqual(self.file.read_bytes(), b'00000000-0000-0003-0000-000000000004\n')

    def test_conflicting_values_leave_file(self):
        self.diag('explicit')
        self.modprobe = 'options apple_sep os_uuid_hi=1\noptions apple_sep os_uuid_hi=2\n'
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

    def test_unrelated_options_with_quotes(self):
        # kmod passes an options line to the module as written: a lone
        # single quote in another module's options is not an error.
        self.diag('explicit')
        self.modprobe = "options foo label=it's\noptions apple_sep os_uuid_hi=5 # set by hand\n"
        self.assertEqual(self.m.main(), 0)
        self.assertEqual(self.file.read_bytes(), b'00000000-0000-0005-0000-000000000000\n')

    def test_vertical_tab_and_form_feed_stay_in_record(self):
        # modprobe -c preserves \v (0x0b) and \f (0x0c) inside an options line;
        # splitting records on LF keeps parameters after them intact.
        self.diag('explicit')
        for sep in ('\x0b', '\x0c'):
            with self.subTest(sep=repr(sep)):
                self.modprobe = f"options foo label=it's\noptions apple_sep os_uuid_hi=5{sep}os_uuid_lo=7\n"
                self.assertEqual(self.m.main(), 0)
                self.assertEqual(self.file.read_bytes(), b'00000000-0000-0005-0000-000000000007\n')

    def test_module_name_boundary(self):
        # show_config() separates the module and options with ASCII space.
        self.diag('explicit')
        for byte in (b'\v', b'\f', b'\r', b'\xa0', b'\xc2\xa0'):
            with self.subTest(byte=byte):
                self.modprobe = (b'options apple_sep' + byte + b'other os_uuid_hi=5\n'
                                 b'options apple-sep os_uuid_lo=7\n')
                self.assertEqual(self.m.main(), 0)
                self.assertEqual(self.file.read_bytes(), b'00000000-0000-0000-0000-000000000007\n')

    def test_raw_nbsp_in_options(self):
        self.diag('explicit')
        # The kernel scans bytes, so 0xa0 also terminates a different
        # option when the preceding byte forms a valid UTF-8 sequence.
        for separator in (b'\xa0', b' label=x\xc2\xa0', b' label=x\xe2\x80\xa0'):
            with self.subTest(separator=separator):
                self.modprobe = b'options apple_sep os_uuid_hi=5' + separator + b'os_uuid_lo=7\n'
                self.assertEqual(self.m.main(), 0)
                self.assertEqual(self.file.read_bytes(), b'00000000-0000-0005-0000-000000000007\n')

    def test_carriage_return_survives_subprocess(self):
        # A real child process catches universal newline conversion that
        # returning a canned CompletedProcess cannot exercise.
        self.diag('explicit')
        record = b'options apple_sep os_uuid_hi=5\ros_uuid_lo=7\n'

        def run(argv, **kwargs):
            if argv == ['modprobe', '-c']:
                emit = f'import sys; sys.stdout.buffer.write({record!r})'
                return subprocess.run([sys.executable, '-c', emit], **kwargs)
            return self.fake_run(argv, **kwargs)

        self.m.subprocess = types.SimpleNamespace(run=run)
        self.assertEqual(self.m.main(), 0)
        self.assertEqual(self.file.read_bytes(), b'00000000-0000-0005-0000-000000000007\n')

    def test_quoted_values_on_cmdline(self):
        # The kernel drops the double quotes around a value. modprobe -c
        # lists the command line's module options as kmod reads them, with
        # a whole quoted word quoted after the '='.
        self.diag('explicit')
        self.modprobe = ('options foo bar="x apple_sep.os_uuid_lo=9"\n'
                         f'options apple_sep os_uuid_hi="{HI}"\n'
                         'options apple_sep os_uuid_lo="0x8899aabbccddeeff"\n')
        self.assertEqual(self.m.main(), 0)
        self.assertEqual(self.file.read_bytes(), b'00112233-4455-6677-8899-aabbccddeeff\n')

    def test_double_dash(self):
        # The kernel ignores a module's parameters after a bare "--".
        self.diag('explicit')
        self.modprobe = 'options apple_sep os_uuid_hi=1 -- os_uuid_lo=2\n'
        self.assertEqual(self.m.main(), 0)
        self.assertEqual(self.file.read_bytes(), b'00000000-0000-0001-0000-000000000000\n')
        # kmod_module_get_options() joins all matching options lines with a
        # space, so a bare "--" on an earlier line also stops later lines.
        self.modprobe = 'options apple_sep os_uuid_hi=1 --\noptions apple_sep os_uuid_lo=2\n'
        self.assertEqual(self.m.main(), 0)
        self.assertEqual(self.file.read_bytes(), b'00000000-0000-0001-0000-000000000000\n')
        # On the command line "--" ends the kernel's own parameters, but kmod
        # still reads module options after it, so the driver gets them.
        self.modprobe = 'options apple_sep os_uuid_lo=2\n'
        self.assertEqual(self.m.main(), 0)
        self.assertEqual(self.file.read_bytes(), b'00000000-0000-0000-0000-000000000002\n')

    def test_kernel_args(self):
        self.assertEqual(self.m.kernel_args(' a=1  b="x y" "c=z" d -- e=2'),
                         [('a', '1'), ('b', 'x y'), ('c', 'z'), ('d', None)])
        self.assertEqual(self.m.kernel_args("a='1 b=it's c=\"\""),
                         [('a', "'1"), ('b', "it's"), ('c', '')])

    def test_bad_value_never_printed(self):
        self.diag('explicit')
        for value in ('0x1' + HI[2:], HI[:-1] + 'z', f'"{HI}"z'):
            with self.subTest(value=value):
                self.modprobe = f'options apple_sep os_uuid_hi={value}\n'
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    self.assertEqual(self.m.main(), 1)
                self.assertFalse(self.file.exists())
                self.assertNotIn(HI[2:-1], err.getvalue())
                with self.assertRaises(ValueError) as caught:
                    self.m.kernel_u64(value)
                self.assertNotIn(HI[2:-1], ''.join(traceback.format_exception(caught.exception)))

    def test_rust_module_literals(self):
        self.diag('explicit')
        self.modprobe = 'options apple-sep os-uuid_hi="0b101" os_uuid-lo=0O17\n'
        self.assertEqual(self.m.main(), 0)
        self.assertEqual(self.file.read_bytes(), b'00000000-0000-0005-0000-00000000000f\n')
        for text, n in (('0B11', 3), ('0o12', 10), ('+010', 10), ('0Xff', 255),
                        ('-0', 0), ('0b' + '1' * 64, 2**64 - 1)):
            self.assertEqual(self.m.kernel_u64(text), n)

    def test_invalid_literal_preserves_mirror(self):
        self.diag('explicit')
        self.file.parent.mkdir()
        self.file.write_bytes(b'unchanged')
        for text in ('0b111112', '0o888', '1_123', '-987', '08', '0b' + '1' * 65,
                     '++12', '١٢٣', '" 11"', '0x', '+0x13'):
            with self.subTest(text=text):
                self.modprobe = f'options apple_sep os_uuid_hi={text}\n'
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    self.assertEqual(self.m.main(), 1)
                self.assertEqual(self.file.read_bytes(), b'unchanged')
                self.assertNotIn(text, err.getvalue())

    def test_kernel_u64(self):
        self.assertEqual(self.m.kernel_u64('0x10'), 16)
        self.assertEqual(self.m.kernel_u64('010'), 8)
        self.assertEqual(self.m.kernel_u64('+7'), 7)
        self.assertEqual(self.m.kernel_u64('0'), 0)
        with self.assertRaises(ValueError):
            self.m.kernel_u64('0x1' + '0' * 16)


if __name__ == '__main__':
    unittest.main()
