"""Host tests for the installed-system Stage 2 refresh and the channel flake.

install-stage2.sh runs for real against a temporary directory standing in for
the ESP; only the mount and partition queries are replaced by stubs, so every
file operation (staging, verification, backup, rename) is the production
code path, including the aurora-stage2 helper it hands the write to
(stage2/nixos_stage2.py; its trial transactions are tested in
stage2/test_nixos_stage2.py).
"""
import datetime
import gzip
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / 'scripts/install-stage2.sh'
HELPER = ROOT / 'stage2/nixos_stage2.py'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage2_parser = load('stage2', ROOT / 'scripts/stage2.py')
check_stage2 = load('check_stage2', ROOT / 'scripts/check-stage2.py')
prepare_stage2 = load('prepare_stage2', ROOT / 'scripts/prepare-stage2.py')
prepare_ctxr = load('prepare_ctxr_stage2', ROOT / 'scripts/prepare-ctxr-stage2.py')
follow_channel = load('follow_channel', ROOT / 'scripts/follow-channel.py')


def device_tree(compatible):
    """A minimal valid flattened device tree whose root has `compatible`."""
    strings = b'compatible\0'
    value = compatible.encode() + b'\0'
    padded = value + b'\0' * (-len(value) % 4)
    body = (struct.pack('>I', 1) + b'\0\0\0\0'
            + struct.pack('>III', 3, len(value), 0) + padded
            + struct.pack('>I', 2) + struct.pack('>I', 9))
    header_size = 40
    struct_offset = header_size
    strings_offset = struct_offset + len(body)
    total = strings_offset + len(strings)
    header = struct.pack('>10I', 0xD00DFEED, total, struct_offset, strings_offset, header_size,
                         17, 16, 0, len(strings), len(body))
    return header + body + strings


def stage2(boards=('j274', 'j700'), options=b'', aura=b'AURA-STAGE2-BINARY'):
    return aura + b''.join(device_tree(f'apple,{board}') for board in boards) + gzip.compress(b'u-boot', mtime=0) + options


# Every chip AuraStage1Format.usesMachO admits or names, and every one below it.
MACHO_CHIPS = ('t8132', 't6040', 't6041', 't8140', 't8142', 't8152', 't6050', 't6051', 't6052', 't8130', 't8fff', 't6fff')
EARLIER_CHIPS = ('t8103', 't8112', 't8122', 't6000', 't6001', 't6002', 't6020', 't6021', 't6022', 't6030', 't6031', 't6034', 't8015')


def compatible_file(board, chip):
    return f'apple,{board}\0apple,{chip}\0apple,arm-platform\0'.encode()


def full_device_tree(board, chip, padding=0):
    """A device tree whose root names its board, then its chip."""
    strings = b'compatible\0'
    value = f'apple,{board}\0apple,{chip}\0apple,arm-platform\0'.encode()
    padded = value + b'\0' * (-len(value) % 4)
    body = (struct.pack('>I', 1) + b'\0\0\0\0'
            + struct.pack('>III', 3, len(value), 0) + padded
            + struct.pack('>I', 2) + struct.pack('>I', 9))
    # An empty memory reservation block comes first, or fdtput and dtc refuse the tree.
    strings_offset = 56 + len(body)
    total = strings_offset + len(strings) + padding
    header = struct.pack('>10I', 0xD00DFEED, total, 56, strings_offset, 40, 17, 16, 0, len(strings), len(body))
    return header + b'\0' * 16 + body + strings + b'\0' * padding


class CheckStage2Tests(unittest.TestCase):
    def test_combined_layout_is_accepted_and_described(self):
        manifest = check_stage2.check(stage2(options=b'chosen.bootargs=quiet\n'), b'AURA-STAGE2-BINARY', ['j700'])
        self.assertEqual(manifest['boards'], ['apple,j274', 'apple,j700'])
        self.assertEqual(manifest['options'], ['chosen.bootargs=quiet'])

    def test_deviations_are_refused(self):
        aura = b'AURA-STAGE2-BINARY'
        bad = {
            'other aura': (stage2(aura=b'OTHER-AURA-BINARY!'), ['j700']),
            'no device trees': (aura + gzip.compress(b'u-boot', mtime=0), []),
            'no MacBook Neo': (stage2(boards=('j274',)), ['j700']),
            'U-Boot not gzip': (aura + device_tree('apple,j700') + b'raw u-boot', []),
            'trailing garbage': (stage2(options=b'\x00\x01binary'), []),
        }
        for name, (image, required) in bad.items():
            with self.subTest(name), self.assertRaises(ValueError):
                check_stage2.check(image, aura, required)


class PrepareStage2Tests(unittest.TestCase):
    def prepare(self, image):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        combined, aura, output = root / 'combined', root / 'aura', root / 'boards'
        combined.write_bytes(image)
        aura.write_bytes(b'AURA-STAGE2-BINARY')
        manifest = prepare_stage2.prepare(combined, aura, output)
        return manifest, output

    def test_board_manifest_accepts_k_boards_and_skips_other_prefixes(self):
        manifest, output = self.prepare(stage2(boards=('j700', 'k114c', 'x114c')))
        self.assertEqual(set(manifest['boards']), {'j700ap', 'k114cap'})
        payload = (output / 'boot-k114c.bin').read_bytes()
        self.assertEqual(check_stage2.check(payload, b'AURA-STAGE2-BINARY')['boards'], ['apple,k114c'])
        self.assertFalse((output / 'boot-x114c.bin').exists())

    def test_board_payloads_preserve_options_and_pass_the_same_validator(self):
        options = b'chosen.bootargs=quiet\ndisplay=auto\nmitigations=off\n'
        image = stage2(options=options)
        manifest, output = self.prepare(image)
        self.assertEqual(set(manifest['boards']), {'j274ap', 'j700ap'})
        self.assertEqual(manifest['deviceTreeCount'], 2)
        for board in ('j274', 'j700'):
            payload = (output / f'boot-{board}.bin').read_bytes()
            checked = check_stage2.check(payload, b'AURA-STAGE2-BINARY', [board])
            self.assertEqual(checked['boards'], [f'apple,{board}'])
            self.assertEqual(checked['options'], options.decode().splitlines())
            self.assertTrue(payload.endswith(options))

    def test_checker_and_preparer_refuse_malformed_inputs(self):
        aura = b'AURA-STAGE2-BINARY'
        broken_tree = bytearray(device_tree('apple,j700'))
        # Property name outside the strings block.
        struct.pack_into('>I', broken_tree, 56, 0xffffffff)
        images = [
            stage2(options=b'\0binary'),
            stage2() + gzip.compress(b'second member'),
            stage2()[:-4],
            aura + bytes(broken_tree) + gzip.compress(b'u-boot'),
            aura + b'\xd0\x0d\xfe\xed',
        ]
        for image in images:
            with self.subTest(image=image[-24:]):
                with self.assertRaises(ValueError):
                    check_stage2.check(image, aura)
                with self.assertRaises(ValueError):
                    self.prepare(image)

    def test_checker_and_preparer_bound_uncompressed_next_stage(self):
        aura = b'AURA-STAGE2-BINARY'
        def image(size):
            return aura + device_tree('apple,j700') + gzip.compress(b'x' * size)
        # A small budget keeps the compressed input below the limit while
        # exercising both the exact decompressed boundary and an overrun.
        with patch('stage2.MAX_BYTES', 512):
            self.assertEqual(check_stage2.check(image(512), aura)['ubootBytes'], 512)
            self.prepare(image(512))
            for operation in (lambda: check_stage2.check(image(513), aura),
                              lambda: self.prepare(image(513))):
                with self.assertRaisesRegex(ValueError, 'Uncompressed U-Boot size'):
                    operation()


@unittest.skipUnless(shutil.which('bash') and shutil.which('sha256sum'), 'bash and coreutils are required')
class InstallStage2Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.esp = root / 'esp'
        (self.esp / 'm1n1').mkdir(parents=True)
        (self.esp / 'aurora').mkdir()
        # Both Stage 1 forms belong to the installer.
        self.stage1 = {self.esp / 'aurora' / name: b'stage 1 must never change: ' + name.encode()
                       for name in ('stage1.bin', 'stage1.macho')}
        for path, data in self.stage1.items():
            path.write_bytes(data)
        self.target = self.esp / 'm1n1/boot.bin'
        self.target.write_bytes(b'installed stage 2')
        os.utime(self.target, (1000000, 1000000))
        self.source = root / 'stage2'
        self.source.mkdir()
        self.write_source(stage2())
        self.stubs = root / 'bin'
        self.stubs.mkdir()
        self.state = {'mounted': '1', 'fstype': 'vfat', 'partuuid': 'abcd-1234'}
        self.device_tree = root / 'chosen-esp'
        self.device_tree.write_bytes(b'ABCD-1234\0')
        self.compatible = root / 'compatible'
        self.compatible.write_bytes(compatible_file('j274', 't8103'))
        self.ctxr = self.esp / 'm1n1/boot-ctxr.bin'
        (self.source / 'aura.bin').write_bytes(b'AURA-STAGE2-BINARY')
        (self.source / 'dtb-abi').write_text('1\n')
        self.profiles = root / 'profiles'
        self.profiles.mkdir()
        self.lock = root / 'lock'
        # The shell needs real paths, but the Python helper resolves paths
        # beneath its root, including /proc/device-tree. Strip the fixture
        # prefix at this boundary so it is applied exactly once.
        self.stub('aurora-stage2', f"""
export AURORA_STAGE2_ROOT={shlex.quote(str(root))}
for key in AURORA_STAGE2_DIR AURORA_STAGE2_SOURCE AURORA_TOPLEVEL AURORA_SYSTEM_PROFILES \\
           AURORA_DEVICE_TREE_COMPATIBLE TARGET ESP_ROOT; do
    export "$key=${{!key#"$AURORA_STAGE2_ROOT"}}"
done
exec {shlex.quote(sys.executable)} -I {shlex.quote(str(HELPER))} "$@"
""")

    def write_source(self, data):
        (self.source / 'boot.bin').write_bytes(data)
        (self.source / 'boot.bin.sha256').write_text(hashlib.sha256(data).hexdigest() + '\n')

    def generation(self, number, kernel, abi):
        toplevel = self.profiles / f'toplevel-{number}'
        toplevel.mkdir()
        (toplevel / 'nixos-version').write_text('26.05\n')
        (toplevel / 'kernel').symlink_to(self.profiles / kernel)
        if abi is not None:
            (toplevel / 'aurora-dtb-abi').write_text(f'{abi}\n')
        (self.profiles / f'system-{number}-link').symlink_to(toplevel)

    def stub(self, name, script):
        path = self.stubs / name
        path.write_text('#!/usr/bin/env bash\n' + script)
        path.chmod(0o755)

    def run_install(self, *extra, device_tree=None, compatible=None, options=()):
        state = self.state
        self.stub('mountpoint', f'exit {0 if state["mounted"] == "1" else 1}\n')
        self.stub('findmnt', 'case " $* " in *FSTYPE*) echo ' + state['fstype'] + ';; *SOURCE*) echo /dev/fake1;; esac\n')
        self.stub('lsblk', f'echo {state["partuuid"]}\n')
        env = dict(os.environ, PATH=f'{self.stubs}:{os.environ["PATH"]}',
                   AURORA_STAGE2_HELPER=str(self.stubs / 'aurora-stage2'),
                   AURORA_DEVICE_TREE_ESP=str(device_tree or self.device_tree),
                   AURORA_DEVICE_TREE_COMPATIBLE=str(compatible or self.compatible),
                   AURORA_SYSTEM_PROFILES=str(self.profiles), AURORA_STAGE2_LOCK=str(self.lock))
        return subprocess.run(['bash', str(INSTALL), *options, str(self.source), str(self.esp), *extra], env=env,
                              capture_output=True, text=True)

    def assert_untouched(self, result):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('left unchanged', result.stderr)
        self.assertEqual(self.target.read_bytes(), b'installed stage 2')
        self.assertFalse((self.esp / 'm1n1/boot.bin.old').exists())
        self.assertFalse((self.esp / 'm1n1/boot.bin.new').exists())

    def write_ctxr_source(self, board, data):
        (self.source / 'monitor-free').touch()
        directory = self.source / 'ctxr'
        directory.mkdir(exist_ok=True)
        (directory / f'boot-ctxr-{board}.bin').write_bytes(data)
        (directory / f'boot-ctxr-{board}.bin.sha256').write_text(hashlib.sha256(data).hexdigest() + '\n')

    def assert_frozen(self):
        self.assertEqual(self.target.read_bytes(), b'installed stage 2')
        self.assertEqual(self.target.stat().st_mtime, 1000000)
        self.assertFalse((self.esp / 'm1n1/boot.bin.old').exists())
        self.assertFalse((self.esp / 'm1n1/boot.bin.new').exists())

    def tearDown(self):
        for path, data in self.stage1.items():
            self.assertEqual(path.read_bytes(), data)

    def test_changed_stage2_is_installed_and_the_previous_one_kept(self):
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.target.read_bytes(), stage2())
        self.assertEqual((self.esp / 'm1n1/boot.bin.old').read_bytes(), b'installed stage 2')

    def test_chosen_aurora_esp_preferred_and_degenerate_falls_back_to_asahi(self):
        uuid_str = '5a1e0001-0000-4000-8000-00000000e5b0'
        good = uuid_str.upper().encode() + b'\0'
        for case, aurora_val, asahi_val in (
            ('aurora only', good, None),
            ('asahi only', None, good),
            ('empty aurora', b'', good),
            ('nul aurora', b'\0', good),
            ('leading nul aurora', b'\0' + good, good),
            ('whitespace aurora', b' \n\0', good),
            ('malformed aurora', b'not-a-uuid\0', good),
        ):
            with self.subTest(case):
                self.target.write_bytes(b'installed stage 2')
                old = self.esp / 'm1n1/boot.bin.old'
                if old.exists():
                    old.unlink()
                chosen = Path(self.temp.name) / f'chosen-{case.replace(" ", "_")}'
                chosen.mkdir(exist_ok=True)
                if aurora_val is not None:
                    (chosen / 'aurora,efi-system-partition').write_bytes(aurora_val)
                if asahi_val is not None:
                    (chosen / 'asahi,efi-system-partition').write_bytes(asahi_val)
                self.stub('mountpoint', 'exit 0\n')
                self.stub('findmnt', 'case " $* " in *FSTYPE*) echo vfat;; *SOURCE*) echo /dev/fake1;; esac\n')
                self.stub('lsblk', f'echo {uuid_str}\n')
                env = dict(os.environ, PATH=f'{self.stubs}:{os.environ["PATH"]}',
                           AURORA_STAGE2_HELPER=str(self.stubs / 'aurora-stage2'),
                           AURORA_DEVICE_TREE_CHOSEN=str(chosen),
                           AURORA_DEVICE_TREE_COMPATIBLE=str(self.compatible),
                           AURORA_SYSTEM_PROFILES=str(self.profiles), AURORA_STAGE2_LOCK=str(self.lock))
                env.pop('AURORA_DEVICE_TREE_ESP', None)
                result = subprocess.run(['bash', str(INSTALL), str(self.source), str(self.esp)],
                                        env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.target.read_bytes(), stage2())
        self.assertFalse((self.esp / 'm1n1/boot.bin.new').exists())

    def test_unchanged_stage2_writes_nothing(self):
        self.target.write_bytes(stage2())
        old = self.esp / 'm1n1/boot.bin.old'
        old.write_bytes(b'older generation')
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assertEqual(old.read_bytes(), b'older generation')

    def test_first_install_without_a_previous_file(self):
        self.target.unlink()
        self.assertEqual(self.run_install().returncode, 0)
        self.assertEqual(self.target.read_bytes(), stage2())
        self.assertFalse((self.esp / 'm1n1/boot.bin.old').exists())

    def test_image_assembly_checks_the_image_partition_not_the_build_hosts_esp(self):
        self.device_tree.write_bytes(b'ffff-0000\0')
        self.assert_untouched(self.run_install())
        image_record = self.source / 'image-esp-partuuid'
        image_record.write_text(self.state['partuuid'] + '\n')
        result = self.run_install(device_tree=image_record)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.target.read_bytes(), stage2())

    def test_missing_or_mismatched_inputs_are_refused(self):
        (self.source / 'boot.bin.sha256').write_text('0' * 64 + '\n')
        self.assert_untouched(self.run_install())
        (self.source / 'boot.bin').unlink()
        self.assert_untouched(self.run_install())

    def test_wrong_or_unmounted_esp_is_refused(self):
        for key, value in [('mounted', '0'), ('fstype', 'ext4'), ('partuuid', 'ffff-0000')]:
            with self.subTest(key):
                saved = dict(self.state)
                self.state[key] = value
                self.assert_untouched(self.run_install())
                self.state = saved

    def test_esp_without_m1n1_directory_is_refused(self):
        self.target.unlink()
        (self.esp / 'm1n1').rmdir()
        result = self.run_install()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.esp / 'm1n1').exists())

    def test_the_write_goes_to_the_helper_with_the_checked_esp_and_input(self):
        record = self.stubs / 'record'
        self.stub('aurora-stage2', f'env > {record}\necho "$@" >> {record}\n')
        result = self.run_install('/nix/store/example-toplevel')
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = record.read_text().splitlines()
        expected = {
            'TARGET': str(self.target), 'ESP_ROOT': str(self.esp), 'ESP_DEVICE': '/dev/fake1',
            'ESP_FSTYPE': 'vfat', 'AURORA_STAGE2_DIR': str(self.source),
            'AURORA_STAGE2_SOURCE': str(self.source / 'boot.bin'),
            'AURORA_STAGE2_SHA256': hashlib.sha256(stage2()).hexdigest(),
            'AURORA_TOPLEVEL': '/nix/store/example-toplevel',
            'AURORA_DEVICE_TREE_COMPATIBLE': str(self.compatible),
        }
        for key, value in expected.items():
            self.assertIn(f'{key}={value}', lines)
        self.assertEqual(lines[-1], 'install')
        self.assert_frozen()

    def test_a_listed_generation_with_an_older_dt_abi_is_refused(self):
        self.generation(1, 'kernel-7.1', abi=0)
        self.generation(2, 'kernel-7.3', abi=1)
        result = self.run_install()
        self.assert_untouched(result)
        self.assertIn('system-1 (generation 0)', result.stderr)
        self.assertIn(f'sudo nix-env --profile {self.profiles}/system --delete-generations 1', result.stderr)

    def test_listed_generations_of_the_same_dt_abi_allow_the_update(self):
        self.generation(1, 'kernel-7.1', abi=1)
        self.generation(2, 'kernel-7.3', abi=None)
        self.generation(3, 'kernel-7.3', abi=1)
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.target.read_bytes(), stage2())

    def test_an_unchanged_stage2_is_not_held_back_by_older_generations(self):
        self.target.write_bytes(stage2())
        self.generation(1, 'kernel-7.1', abi=0)
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '')

    def test_without_the_device_tree_record_the_mounted_esp_is_used(self):
        self.device_tree.unlink()
        self.assertEqual(self.run_install().returncode, 0)

    def test_macho_without_the_marker_keeps_updating_boot_bin(self):
        for chip in MACHO_CHIPS:
            with self.subTest(chip):
                self.target.write_bytes(b'installed stage 2')
                (self.esp / 'm1n1/boot.bin.old').unlink(missing_ok=True)
                self.compatible.write_bytes(compatible_file('j700', chip))
                result = self.run_install()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.target.read_bytes(), stage2())
                self.assertEqual((self.esp / 'm1n1/boot.bin.old').read_bytes(), b'installed stage 2')
                self.assertFalse(self.ctxr.exists())
                self.assertEqual(result.stderr, '')

    def test_macho_with_the_marker_leaves_boot_bin_byte_identical(self):
        self.write_ctxr_source('j700', stage2(boards=('j700',)))
        for chip in MACHO_CHIPS:
            with self.subTest(chip):
                self.compatible.write_bytes(compatible_file('j700', chip))
                self.ctxr.unlink(missing_ok=True)
                result = self.run_install()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assert_frozen()
                self.assertEqual(self.ctxr.read_bytes(), stage2(boards=('j700',)))

    # --boot-file (aurora.stage2.bootFile, nixos-aurora#282).

    def test_explicit_boot_bin_goes_to_the_helper_as_an_argument(self):
        self.compatible.write_bytes(compatible_file('j614s', 't6040'))
        payload = stage2(boards=('j614s',))
        self.write_ctxr_source('j614s', payload)
        record = self.stubs / 'record'
        self.stub('aurora-stage2', f'env > {record}\necho "$@" >> {record}\n')
        self.device_tree.write_bytes(b'ffff-0000\0')
        wrong_esp = self.run_install(options=('--boot-file', 'boot.bin'))
        self.assert_untouched(wrong_esp)
        self.assertIn('is not the ESP this Mac booted from', wrong_esp.stderr)
        self.assertFalse(record.exists())

        self.device_tree.write_bytes(self.state['partuuid'].encode() + b'\0')
        result = self.run_install(options=('--boot-file', 'boot.bin'))
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = record.read_text().splitlines()
        # The board's own image, written where the enrolled Stage 1 loads it.
        self.assertIn(f'TARGET={self.target}', lines)
        self.assertIn(f'AURORA_STAGE2_SOURCE={self.source}/ctxr/boot-ctxr-j614s.bin', lines)
        self.assertEqual(lines[-1], '--boot-file boot.bin install')
        self.assert_frozen()

    def test_explicit_boot_bin_needs_a_stage1_that_trials(self):
        # No aura Stage 1 version in the fixture: a direct replacement would drop
        # the previous image before any boot proved the new one.
        self.compatible.write_bytes(compatible_file('j614s', 't6040'))
        self.write_ctxr_source('j614s', stage2(boards=('j614s',)))
        self.ctxr.write_bytes(b'not the configured boot file')
        result = self.run_install(options=('--boot-file', 'boot.bin'))
        self.assert_untouched(result)
        self.assertIn('needs aura Stage 1 1.0.0b4 or later', result.stderr)
        self.assertEqual(self.ctxr.read_bytes(), b'not the configured boot file')

        chosen = Path(self.temp.name) / 'proc/device-tree/chosen'
        chosen.mkdir(parents=True)
        (chosen / 'aura,stage1-version').write_bytes(b'1.0.0b3\0')
        result = self.run_install(options=('--boot-file', 'boot.bin'))
        self.assert_untouched(result)
        self.assertIn('Stage 1 1.0.0b3 would have', result.stderr)

    def test_explicit_boot_ctxr_without_a_ctxr_selection_is_refused(self):
        self.compatible.write_bytes(compatible_file('j614s', 't6040'))
        for marker in (False, True):
            with self.subTest(marker=marker):
                # Without the marker, or on a chip that boots no Mach-O Stage 1.
                if marker:
                    self.write_ctxr_source('j274', stage2(boards=('j274',)))
                    self.compatible.write_bytes(compatible_file('j274', 't8103'))
                result = self.run_install(options=('--boot-file', 'boot-ctxr.bin'))
                self.assert_untouched(result)
                self.assertIn('needs a CTXR selection', result.stderr)
                self.assertFalse(self.ctxr.exists())

    def test_invalid_explicit_boot_file_changes_nothing(self):
        record = self.stubs / 'record'
        self.stub('aurora-stage2', f'echo "$@" >> {record}\n')
        refusals = {('--boot-file', '../elsewhere'): "invalid Stage 2 boot filename: '../elsewhere'",
                    ('--boot-file', ''): "invalid Stage 2 boot filename: ''",
                    # It takes the next word, here STAGE2_DIR.
                    ('--boot-file',): "invalid Stage 2 boot filename: '",
                    ('--other',): 'unknown option --other'}
        for options, message in refusals.items():
            with self.subTest(options=options):
                result = self.run_install(options=options)
                self.assert_untouched(result)
                # Refused while parsing, before the ESP checks or the helper.
                self.assertTrue(result.stderr.startswith(f'aurora-install-stage2: {message}'), result.stderr)
                self.assertEqual(result.stderr.count('\n'), 1, result.stderr)
        self.assertFalse(record.exists())

    def test_an_inherited_boot_file_variable_is_ignored(self):
        with patch.dict(os.environ, {'AURORA_STAGE2_BOOT_FILE': 'boot-ctxr.bin'}):
            result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.target.read_bytes(), stage2())
        self.assertFalse(self.ctxr.exists())

    def test_macho_with_the_marker_says_where_the_update_went_and_warns_nothing(self):
        self.compatible.write_bytes(compatible_file('j700', 't8140'))
        self.write_ctxr_source('j700', stage2(boards=('j700',)))
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assertIn('m1n1/boot-ctxr.bin', result.stdout)
        self.assert_frozen()

    def test_macho_update_keeps_the_previous_ctxr_stage2(self):
        self.compatible.write_bytes(compatible_file('j700', 't8140'))
        self.write_ctxr_source('j700', stage2(boards=('j700',)))
        self.assertEqual(self.run_install().returncode, 0)
        self.assertFalse((self.esp / 'm1n1/boot-ctxr.bin.old').exists())
        self.write_ctxr_source('j700', stage2(boards=('j700',), options=b'chosen.bootargs=quiet\n'))
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.esp / 'm1n1/boot-ctxr.bin.old').read_bytes(), stage2(boards=('j700',)))
        self.assertFalse((self.esp / 'm1n1/boot-ctxr.bin.new').exists())
        self.assertIn('m1n1/boot-ctxr.bin.old', result.stdout)
        self.assert_frozen()

    def test_macho_unchanged_stage2_writes_nothing(self):
        self.compatible.write_bytes(compatible_file('j700', 't8140'))
        self.write_ctxr_source('j700', stage2(boards=('j700',)))
        self.ctxr.write_bytes(stage2(boards=('j700',)))
        old = self.esp / 'm1n1/boot-ctxr.bin.old'
        old.write_bytes(b'older generation')
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '')
        self.assertEqual(result.stderr, '')
        self.assertEqual(old.read_bytes(), b'older generation')
        self.assert_frozen()

    def test_macho_board_the_build_does_not_carry_warns_and_keeps_the_rebuild_going(self):
        self.compatible.write_bytes(compatible_file('j873g', 't8152'))
        self.write_ctxr_source('j700', stage2(boards=('j700',)))
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('no Stage 2 for j873g', result.stderr)
        self.assert_frozen()
        self.assertFalse(self.ctxr.exists())

    def test_macho_board_file_without_a_digest_warns_and_keeps_the_rebuild_going(self):
        self.compatible.write_bytes(compatible_file('j700', 't8140'))
        self.write_ctxr_source('j700', stage2(boards=('j700',)))
        (self.source / 'ctxr/boot-ctxr-j700.bin.sha256').unlink()
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('no Stage 2 for j700', result.stderr)
        self.assert_frozen()
        self.assertFalse(self.ctxr.exists())

    def test_macho_mismatched_digest_is_refused(self):
        self.compatible.write_bytes(compatible_file('j700', 't8140'))
        self.write_ctxr_source('j700', stage2(boards=('j700',)))
        (self.source / 'ctxr/boot-ctxr-j700.bin.sha256').write_text('0' * 64 + '\n')
        self.assertNotEqual(self.run_install().returncode, 0)
        self.assert_frozen()
        self.assertFalse(self.ctxr.exists())

    def test_earlier_chips_are_the_same_with_and_without_the_marker(self):
        for marked in (False, True):
            if marked:
                self.write_ctxr_source('j274', b'must not be installed')
            for chip in EARLIER_CHIPS:
                with self.subTest(chip=chip, marked=marked):
                    self.target.write_bytes(b'installed stage 2')
                    (self.esp / 'm1n1/boot.bin.old').unlink(missing_ok=True)
                    self.compatible.write_bytes(compatible_file('j274', chip))
                    result = self.run_install()
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(self.target.read_bytes(), stage2())
                    self.assertEqual((self.esp / 'm1n1/boot.bin.old').read_bytes(), b'installed stage 2')
                    self.assertFalse(self.ctxr.exists())
                    self.assertEqual(result.stderr, '')

    def test_without_a_compatible_it_installs_boot_bin(self):
        (self.source / 'monitor-free').touch()
        self.compatible.unlink()
        self.assertEqual(self.run_install().returncode, 0)
        self.assertEqual(self.target.read_bytes(), stage2())
        self.assertFalse(self.ctxr.exists())

    def test_universal_image_install_ignores_the_macho_builder_board(self):
        self.compatible.write_bytes(compatible_file('j700', 't8140'))
        self.write_ctxr_source('j700', stage2(boards=('j700',)))
        result = self.run_install(compatible=Path('/dev/null'))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.target.read_bytes(), stage2())
        self.assertFalse(self.ctxr.exists())
        image_builder = (ROOT / 'scripts/build-image').read_text()
        self.assertIn('AURORA_DEVICE_TREE_COMPATIBLE=/dev/null \\\n', image_builder)

    def test_another_machine_installs_boot_bin(self):
        (self.source / 'monitor-free').touch()
        self.compatible.write_bytes(b'linux,dummy-virt\0')
        self.assertEqual(self.run_install().returncode, 0)
        self.assertEqual(self.target.read_bytes(), stage2())
        self.assertFalse(self.ctxr.exists())


class PrepareCtxrStage2Tests(unittest.TestCase):
    AURA = b'AURA-STAGE2-BINARY'
    BOARDS = {'j274': 't8103', 'j700': 't8140', 'j616s': 't6040', 'j614s': 't6040', 'j616c': 't6041',
              'j614c': 't6041', 'j713': 't8132', 'j873g': 't8152'}

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        trailer = gzip.compress(b'u-boot', mtime=0)
        # The layout the installed system's build reads: every tree of the kernel.
        self.combined = self.root / 'boot.bin'
        self.combined.write_bytes(self.AURA + b''.join(full_device_tree(board, chip) for board, chip in self.BOARDS.items()) + trailer)
        self.aura = self.root / 'aura.bin'
        self.aura.write_bytes(self.AURA)

    def split(self, output):
        output.mkdir(parents=True, exist_ok=True)
        return prepare_stage2.prepare(self.combined, self.aura, output)

    def test_installed_system_build_keeps_only_macho_boards_each_with_its_own_tree(self):
        boards = self.root / 'boards'
        self.split(boards)
        ctxr = self.root / 'ctxr'
        written = prepare_ctxr.prepare(boards, ctxr)
        self.assertEqual(sorted(written), ['boot-ctxr-j614c.bin', 'boot-ctxr-j614s.bin', 'boot-ctxr-j616c.bin',
                                           'boot-ctxr-j616s.bin', 'boot-ctxr-j700.bin', 'boot-ctxr-j713.bin',
                                           'boot-ctxr-j873g.bin'])
        image = (ctxr / 'boot-ctxr-j700.bin').read_bytes()
        manifest = check_stage2.check(image, self.AURA, ['j700'])
        self.assertEqual(manifest['boards'], ['apple,j700'])
        self.assertEqual(manifest['deviceTrees'], 1)

    def test_image_esp_carries_both_files_and_each_macho_boards_own(self):
        esp = self.root / 'esp/m1n1'
        self.split(esp)
        (esp / 'boot.bin').write_bytes(self.combined.read_bytes())
        written = prepare_ctxr.prepare(esp, esp)
        self.assertIn('boot-ctxr.bin', written)
        self.assertEqual((esp / 'boot-ctxr.bin').read_bytes(), (esp / 'boot.bin').read_bytes())
        self.assertEqual((esp / 'boot-ctxr-j700.bin').read_bytes(), (esp / 'boot-j700.bin').read_bytes())
        self.assertFalse((esp / 'boot-ctxr-j274.bin').exists())

    def test_prepare_stage2_output_must_precede_the_ctxr_files(self):
        esp = self.root / 'esp/m1n1'
        self.split(esp)
        (esp / 'boot.bin').write_bytes(self.combined.read_bytes())
        prepare_ctxr.prepare(esp, esp)
        with self.assertRaises(ValueError):
            self.split(esp)

    def test_a_second_run_replaces_what_the_first_wrote(self):
        esp = self.root / 'esp/m1n1'
        self.split(esp)
        (esp / 'boot.bin').write_bytes(self.combined.read_bytes())
        prepare_ctxr.prepare(esp, esp)
        (esp / 'boot.bin').write_bytes(b'rebuilt combined')
        prepare_ctxr.prepare(esp, esp)
        self.assertEqual((esp / 'boot-ctxr.bin').read_bytes(), b'rebuilt combined')

    def test_an_oversized_shared_file_is_refused(self):
        esp = self.root / 'esp/m1n1'
        self.split(esp)
        (esp / 'boot.bin').write_bytes(b'\0' * (prepare_ctxr.MAX_STAGE2_BYTES + 1))
        with self.assertRaises(ValueError):
            prepare_ctxr.prepare(esp, esp)

    def test_required_board_missing_is_refused(self):
        for board in ('j616s', 'j614c'):
            with self.subTest(board=board):
                boards = self.root / ('boards-' + board)
                self.split(boards)
                (boards / f'boot-{board}.bin').unlink()
                with self.assertRaisesRegex(ValueError, board):
                    prepare_ctxr.prepare(boards, self.root / ('ctxr-' + board))

    def test_chip_list_matches_the_installer(self):
        for chip in MACHO_CHIPS:
            self.assertTrue(prepare_ctxr.uses_macho([f'apple,{chip}']), chip)
        for chip in EARLIER_CHIPS:
            self.assertFalse(prepare_ctxr.uses_macho([f'apple,{chip}']), chip)

    def test_image_build_adds_the_ctxr_files_after_the_board_files(self):
        text = (ROOT / 'scripts/build-image').read_text()
        self.assertLess(text.index('prepare-stage2.py'), text.index('prepare-ctxr-stage2.py'))
        self.assertLess(text.index('prepare-ctxr-stage2.py'), text.index('-filesystems.tar.zst'))

    def test_image_build_adds_the_ctxr_files_only_with_the_marker(self):
        text = (ROOT / 'scripts/build-image').read_text()
        self.assertIn('if [[ -e $aura/share/aura/monitor-free ]]; then\n'
                      '  python3 "$root/scripts/prepare-ctxr-stage2.py"', text)
        self.assertEqual(text.count('prepare-ctxr-stage2.py'), 1)

    def test_the_installed_build_splits_boards_only_with_the_marker(self):
        text = (ROOT / 'modules/installed.nix').read_text()
        marker = text.index('if [[ -e ${aura}/share/aura/monitor-free ]]; then')
        self.assertLess(marker, text.index('touch $out/monitor-free'))
        self.assertLess(marker, text.index('scripts/build-ctxr-stage2.sh}'))

    def run_combined(self, dtbs, options=''):
        """Run the installed module's combined Stage 2 recipe on a kernel's dtbs/apple."""
        text = (ROOT / 'modules/installed.nix').read_text()
        recipe = re.search(
            r"(?ms)^  combined = pkgs\.runCommand \"boot\.bin\" \{ nativeBuildInputs = \[ pkgs\.dtc \]; \} ''\n(.*?)^  '';$",
            text)[1]
        extra = re.search(r'(?ms)^    \$\{lib\.optionalString .*?\}\n', recipe)[0]
        # The module's own filter and command, with the values Nix fills in.
        self.assertIn('extraOptions = lib.filter (line: builtins.match "[[:space:]]*(#.*)?" line == null)\n'
                      '    (lib.splitString "\\n" config.boot.m1n1ExtraOptions);', text)
        self.assertIn("\"printf '%s\\\\n' ${lib.escapeShellArgs extraOptions} >> $out\"", extra)
        lines = shlex.join(line for line in options.split('\n')
                           if not re.fullmatch(r'\s*(#.*)?', line))
        recipe = recipe.replace(extra, f"printf '%s\\n' {lines} >> $out\n" if lines else '')
        root = Path(self.recipe_dir.name)
        (root / 'aura/lib/m1n1').mkdir(parents=True, exist_ok=True)
        (root / 'aura/lib/m1n1/m1n1.bin').write_bytes(b'AURA-STAGE2-BINARY')
        (root / 'uboot').mkdir(exist_ok=True)
        (root / 'uboot/u-boot-nodtb.bin.gz').write_bytes(gzip.compress(b'u-boot', mtime=0))
        apple = root / 'dtbs/apple'
        shutil.rmtree(apple, ignore_errors=True)
        apple.mkdir(parents=True)
        for name, spec in dtbs.items():
            blob = spec if isinstance(spec, (bytes, bytearray)) else full_device_tree(*spec)
            (apple / name).write_bytes(blob)
        for name, value in (('aura', root / 'aura'), ('dtbs', apple), ('uboot', root / 'uboot')):
            recipe = recipe.replace('${' + name + '}', str(value))
        self.assertNotIn('${', recipe.replace("''${", ''))
        recipe = recipe.replace("''${", '${')
        out = root / 'boot.bin'
        result = subprocess.run(['bash', '-euc', recipe], capture_output=True, text=True,
                                env=dict(os.environ, out=str(out), LC_ALL='C'))
        self.assertEqual(result.returncode, 0, result.stderr)
        return out.read_bytes()

    def test_the_combined_stage2_carries_only_the_mac_device_trees(self):
        # The kernel builds iPhone, iPad and T2 trees too; update-m1n1 on Fedora
        # and ALARM takes t6*.dtb and t81*.dtb only, and so does this build.
        self.recipe_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.recipe_dir.cleanup)
        macs = {'t6000-j314s.dtb': ('j314s', 't6000'), 't6040-j614s.dtb': ('j614s', 't6040'),
                't6040-j616s.dtb': ('j616s', 't6040'), 't8103-j274.dtb': ('j274', 't8103'),
                't8140-j700.dtb': ('j700', 't8140')}
        others = {'s5l8960x-j71.dtb': ('j71', 's5l8960x'), 's8000-n71.dtb': ('n71', 's8000'),
                  't7000-n56.dtb': ('n56', 't7000'), 't8012-j132.dtb': ('j132', 't8012'),
                  't8015-n841.dtb': ('n841', 't8015')}
        image = self.run_combined(macs | others)
        found = check_stage2.check(image, b'AURA-STAGE2-BINARY', ['j700', 'j616s', 'j614s'])
        # None of these trees has /__symbols__, like the shared kernel's. Each gets
        # an empty one: an older generation's kernel needs it for its own overlay.
        for board, tree in stage2_parser.parse(image, b'AURA-STAGE2-BINARY')['trees']:
            with self.subTest(board=board):
                path = Path(self.recipe_dir.name) / 'tree.dtb'
                path.write_bytes(tree)
                nodes, symbols = (subprocess.run(['fdtget', option, str(path), node], check=True, capture_output=True,
                                                 text=True).stdout.split() for option, node in (('-l', '/'), ('-p', '/__symbols__')))
                self.assertEqual((nodes.count('__symbols__'), symbols), (1, []))
        self.assertEqual(found['boards'], sorted('apple,' + board for board, _ in macs.values()))
        self.assertTrue(image.startswith(b'AURA-STAGE2-BINARY'))
        self.assertTrue(image.endswith(gzip.compress(b'u-boot', mtime=0)))
        self.assertEqual(self.run_combined(macs, 'display=2560x1600'), image + b'display=2560x1600\n')
        self.assertEqual(self.run_combined(macs, 'chosen.a=1\n\nchosen.b=2\n'), image + b'chosen.a=1\nchosen.b=2\n')
        self.assertEqual(self.run_combined(macs, '\n'), image)
        self.assertEqual(self.run_combined(macs, '# a note\nchosen.a=#1\n  \n  # more\n'), image + b'chosen.a=#1\n')

    def test_the_combined_stage2_strips_dtb_symbols_and_keeps_trees_valid(self):
        # Nixpkgs compiles DTBs with DTC_FLAGS=-@, adding a populated /__symbols__
        # table to every tree. Emptying /__symbols__ (leaving an empty /__symbols__
        # node) keeps boot.bin within the 16 MiB CTXR slot while preserving every
        # board tree, its properties, and built-in -@ overlay compatibility.
        self.recipe_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.recipe_dir.cleanup)
        dts_dir = Path(self.recipe_dir.name) / 'src'
        dts_dir.mkdir()
        dts = dts_dir / 't8152-j804.dts'
        nodes = '\n'.join(f'    sym_{i}: dev@{i:x} {{ reg = <0x{i:x}>; status = "okay"; }};' for i in range(40))
        dts.write_text('/dts-v1/;\n/ {\n'
                       '    compatible = "apple,j804", "apple,t8152", "apple,arm-platform";\n'
                       f'{nodes}\n'
                       '};\n')
        with_symbols = subprocess.run(
            ['dtc', '-q', '-I', 'dts', '-O', 'dtb', '-@', str(dts)],
            check=True, capture_output=True).stdout
        orig_path = dts_dir / 'j804-orig.dtb'
        orig_path.write_bytes(with_symbols)
        orig_syms = subprocess.run(['fdtget', '-p', str(orig_path), '/__symbols__'],
                                   check=True, capture_output=True, text=True).stdout.splitlines()
        self.assertEqual(len(orig_syms), 40)
        image = self.run_combined({
            't6040-j614s.dtb': ('j614s', 't6040'),
            't6040-j616s.dtb': ('j616s', 't6040'),
            't8140-j700.dtb': ('j700', 't8140'),
            't8152-j804.dtb': with_symbols,
        })
        found = check_stage2.check(image, b'AURA-STAGE2-BINARY', ['j700', 'j616s', 'j614s', 'j804'])
        self.assertEqual(found['boards'], ['apple,j614s', 'apple,j616s', 'apple,j700', 'apple,j804'])
        parsed = stage2_parser.parse(image, b'AURA-STAGE2-BINARY')
        stripped = dict(parsed['trees'])['apple,j804']
        self.assertLess(len(stripped), len(with_symbols))
        self.assertEqual(len(stripped) % 8, 0)
        dtb_path = dts_dir / 'j804-stripped.dtb'
        dtb_path.write_bytes(stripped)
        subnodes = subprocess.run(['fdtget', '-l', str(dtb_path), '/'],
                                  check=True, capture_output=True, text=True).stdout.splitlines()
        self.assertIn('__symbols__', subnodes)
        self.assertIn('dev@0', subnodes)
        self.assertIn('dev@27', subnodes)
        stripped_syms = subprocess.run(['fdtget', '-p', str(dtb_path), '/__symbols__'],
                                       check=True, capture_output=True, text=True).stdout.splitlines()
        self.assertEqual(stripped_syms, [])

    def flag(self, name):
        return re.search(rf'(?m)^  {name} = (true|false);$', (ROOT / 'overlay.nix').read_text())[1] == 'true'

    def step(self, start, end, recipe):
        """Run the recipe's production flag check in the temporary fixture."""
        text = (ROOT / recipe).read_text()
        return re.search(rf'(?ms)^ +{re.escape(start)}.*?^ +{re.escape(end)}$', text)[0]

    def test_an_aura_without_the_monitor_needs_a_kernel_that_keeps_its_code_in_the_window(self):
        # Both flags are checked against the pinned source and the resolved
        # configuration when they build, and evaluation asserts the pair.
        if self.flag('auraMonitorFree'):
            self.assertTrue(self.flag('kernelCtxrExecmem'),
                            'aura without the monitor needs CONFIG_ARM64_CTXR_EXECMEM=y')
        self.assertIn('CONFIG_ARM64_CTXR_EXECMEM=y', (ROOT / 'kernel/config').read_text().splitlines())
        self.assertIn('final.lib.assertMsg (auraMonitorFree -> kernelCtxrExecmem)',
                      (ROOT / 'overlay.nix').read_text())

    def test_a_system_checks_the_kernel_it_boots_against_its_aura(self):
        # Not just the two constants: a system that overrides its kernel is checked too.
        self.assertIn('auroraCtxrExecmem = kernelCtxrExecmem;', (ROOT / 'pkgs/kernel.nix').read_text())
        self.assertIn('passthru = (old.passthru or { }) // { inherit auraMonitorFree; };',
                      (ROOT / 'pkgs/aura.nix').read_text())
        installed = (ROOT / 'modules/installed.nix').read_text()
        self.assertIn('assertion = !(aura.auroraMonitorFree or false)\n'
                      '        || (config.boot.kernelPackages.kernel.auroraCtxrExecmem or false);', installed)

    def test_the_kernel_build_refuses_a_flag_its_configuration_disagrees_with(self):
        check = self.step('ctxr=false', 'fi', 'pkgs/kernel.nix')
        for line, value, ok in (('CONFIG_ARM64_CTXR_EXECMEM=y', 'true', True), ('', 'false', True),
                                ('CONFIG_ARM64_CTXR_EXECMEM=y', 'false', False), ('', 'true', False)):
            with self.subTest(line=line, value=value), tempfile.TemporaryDirectory() as temporary:
                (Path(temporary) / '.config').write_text(line + '\n')
                script = check.replace('${lib.boolToString kernelCtxrExecmem}', value)
                result = subprocess.run(['bash', '-euc', script], capture_output=True, text=True,
                                        env=dict(os.environ, buildRoot=temporary))
                self.assertEqual(result.returncode == 0, ok, result.stderr)

    def test_the_aura_build_refuses_a_flag_the_pinned_source_disagrees_with(self):
        check = self.step('found=false', 'fi', 'pkgs/aura.nix')
        marker = '${lib.optionalString auraMonitorFree "touch $out/share/aura/monitor-free"}'
        self.assertIn(marker, (ROOT / 'pkgs/aura.nix').read_text())
        cases = {'monitor': (('monitor.c',), False), 'monitor-free': (('ctxr_exec.c',), True),
                 'both': (('monitor.c', 'ctxr_exec.c'), True), 'renamed': (('other.c',), True)}
        for name, (files, source) in cases.items():
            for value in (False, True):
                with self.subTest(name, value=value), tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    (root / 'src').mkdir()
                    for file in files:
                        (root / 'src' / file).write_text('')
                    script = check.replace('${lib.boolToString auraMonitorFree}', str(value).lower())
                    result = subprocess.run(['bash', '-euc', script], cwd=root, capture_output=True, text=True)
                    self.assertEqual(result.returncode == 0, value == source, result.stderr)

    def test_aura_builds_esp_stage2_from_main_pin_and_keeps_stage1_and_tools_pinned(self):
        pins = json.loads((ROOT / 'sources.json').read_text())['aura']
        stage1 = pins['extra_sources']['aura-stage1']
        expected_stage1 = {
            'commit': '11f47bfdc777da4dbbc44524ffe83883099c4c5e',
            'source_url': 'https://codeload.github.com/aurora-silicon/aura/tar.gz/11f47bfdc777da4dbbc44524ffe83883099c4c5e',
            'archive_root': 'aura-11f47bfdc777da4dbbc44524ffe83883099c4c5e',
            'sha256': 'a7323b6165518732707129550a40f2cdba53d3353c8f23012221581b7ec5c5ae',
            'nix_hash': 'sha256-pzI7YWVRhzJwcSlVCkDyzbpT0zU8jyMBIiFYG37Fxa4=',
        }
        self.assertEqual(stage1, expected_stage1)
        stage1_release = pins['extra_sources']['aura-stage1-release']
        self.assertEqual(stage1_release['commit'], expected_stage1['commit'])
        self.assertEqual(stage1_release['release_tag'], 'v1.0.0b23')
        self.assertRegex(pins['commit'], r'^[0-9a-f]{40}$')
        self.assertEqual(pins['archive_root'], f"aura-{pins['commit']}")
        self.assertEqual(pins['source_url'], f"https://codeload.github.com/aurora-silicon/aura/tar.gz/{pins['commit']}")
        if pins.get('release_tag') == 'v1.0.0b23':
            self.assertEqual(stage1, {key: pins[key] for key in stage1})
        overlay = (ROOT / 'overlay.nix').read_text()
        self.assertIn('src = source "aura";', overlay)
        self.assertIn('stage1Pin = pins.aura.extra_sources.aura-stage1;', overlay)
        recipe = (ROOT / 'pkgs/aura.nix').read_text()
        self.assertIn('buildFlags = [ "ESP_STAGE2=1" ];', recipe)
        self.assertIn('tar -xzf ${stage1Src} -C "$NIX_BUILD_TOP/stage1-src"', recipe)
        self.assertIn('stage1="$NIX_BUILD_TOP/stage1-src/${stage1Pin.archive_root}"', recipe)
        for tool in ('fill_stage1_config.py', 'secboot_sign.py', 'macho_boot_object.py', 'recovery/enroll-stage1.sh'):
            self.assertIn(f'"$stage1/tools/{tool}"', recipe)

    def test_track_sources_advancing_aura_keeps_stage1_pinned_and_passes_stage2_check(self):
        track_sources = load('track_sources_stage2', ROOT / 'scripts/track-sources.py')
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'pkgs').mkdir()
            (root / 'locks').mkdir()
            for rel in ('sources.json', 'overlay.nix', 'pkgs/aura.nix', 'locks/aura.Cargo.lock'):
                shutil.copyfile(ROOT / rel, root / rel)
            pins = track_sources.tl.load_pins(root)
            old_stage1 = dict(pins['aura']['extra_sources']['aura-stage1'])
            new_commit = 'cfc015bc' + '0' * 32
            new_sha = 'b' * 64
            info = {
                'source_url': f'https://codeload.github.com/aurora-silicon/aura/tar.gz/{new_commit}',
                'archive_root': f'aura-{new_commit}',
                'sha256': new_sha,
                'nix_hash': track_sources.lib.sri_from_hex(new_sha),
            }
            item = {
                'key': 'aura',
                'old': pins['aura']['commit'],
                'new': new_commit,
                'previous_version': pins['aura'].get('version'),
            }
            archive = root / 'aura.tar.gz'
            lock_bytes = (root / 'locks/aura.Cargo.lock').read_bytes()
            with tarfile.open(archive, 'w:gz') as tar:
                entry = tarfile.TarInfo(f'aura-{new_commit}/rust/Cargo.lock')
                entry.size = len(lock_bytes)
                tar.addfile(entry, io.BytesIO(lock_bytes))
            item['archive_path'] = str(archive)

            track_sources.tl.update_pin(pins, 'aura', item, info, nix=True)
            track_sources.tl.write_pins(root, pins)
            track_sources.update_recipe(root, item, datetime.date(2026, 12, 20))

            updated = json.loads((root / 'sources.json').read_text())['aura']
            self.assertEqual(updated['commit'], new_commit)
            self.assertNotIn('release_tag', updated)
            self.assertEqual(updated['extra_sources']['aura-stage1'], old_stage1)

            with patch.object(sys.modules[__name__], 'ROOT', root):
                self.test_aura_builds_esp_stage2_from_main_pin_and_keeps_stage1_and_tools_pinned()

                stale_tag = json.loads((root / 'sources.json').read_text())
                stale_tag['aura']['release_tag'] = 'v1.0.0b23'
                (root / 'sources.json').write_text(json.dumps(stale_tag, indent=2) + '\n')
                with self.assertRaises(AssertionError):
                    self.test_aura_builds_esp_stage2_from_main_pin_and_keeps_stage1_and_tools_pinned()

                drifted = json.loads((root / 'sources.json').read_text())
                drifted['aura'].pop('release_tag', None)
                drifted['aura']['extra_sources']['aura-stage1']['commit'] = new_commit
                (root / 'sources.json').write_text(json.dumps(drifted, indent=2) + '\n')
                with self.assertRaises(AssertionError):
                    self.test_aura_builds_esp_stage2_from_main_pin_and_keeps_stage1_and_tools_pinned()


class BuildCtxrStage2Tests(unittest.TestCase):
    AURA = b'AURA-STAGE2-BINARY'
    BOARDS = {'j274': 't8103', 'j700': 't8140', 'j616s': 't6040', 'j614s': 't6040', 'j713': 't8132'}

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.aura = self.root / 'aura.bin'
        self.aura.write_bytes(self.AURA)
        self.output = self.root / 'ctxr'

    def run_build(self, boards=None, padding=None, aura=None):
        padding = padding or {}
        trees = b''.join(full_device_tree(board, chip, padding.get(board, 0))
                         for board, chip in (boards or self.BOARDS).items())
        combined = self.root / 'boot.bin'
        combined.write_bytes((aura or self.AURA) + trees + gzip.compress(b'u-boot', mtime=0))
        scripts = ROOT / 'scripts'
        return subprocess.run(['bash', str(scripts / 'build-ctxr-stage2.sh'), str(scripts / 'check-stage2.py'),
                               str(scripts / 'prepare-stage2.py'), str(scripts / 'prepare-ctxr-stage2.py'),
                               str(combined), str(self.aura), str(self.output)],
                              capture_output=True, text=True, env=dict(os.environ, TMPDIR=str(self.root)))

    def built(self):
        return sorted(path.name for path in self.output.iterdir()) if self.output.is_dir() else []

    def test_each_macho_board_gets_its_file_and_digest(self):
        result = self.run_build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.built(), [f'boot-ctxr-{board}{suffix}' for board in ('j614s', 'j616s', 'j700', 'j713')
                                        for suffix in ('.bin', '.bin.sha256')])
        image = (self.output / 'boot-ctxr-j700.bin').read_bytes()
        self.assertEqual(check_stage2.check(image, self.AURA, ['j700'])['boards'], ['apple,j700'])
        self.assertEqual((self.output / 'boot-ctxr-j700.bin.sha256').read_text().strip(), hashlib.sha256(image).hexdigest())

    def test_k_boards_get_individual_macho_files_and_digests(self):
        boards = ('k114c', 'k114s', 'k116c', 'k116s')
        result = self.run_build(boards={board: 't6050' for board in boards})
        self.assertEqual(result.returncode, 0, result.stderr)
        for board in boards:
            with self.subTest(board=board):
                image = self.output / f'boot-ctxr-{board}.bin'
                data = image.read_bytes()
                self.assertEqual(check_stage2.check(data, self.AURA)['boards'], [f'apple,{board}'])
                self.assertEqual(image.with_suffix('.bin.sha256').read_text().strip(), hashlib.sha256(data).hexdigest())

    def test_a_missing_macho_board_does_not_stop_a_rebuild(self):
        result = self.run_build(boards={'j274': 't8103', 'j713': 't8132'})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.built(), ['boot-ctxr-j713.bin', 'boot-ctxr-j713.bin.sha256'])

    def test_a_macho_board_over_the_limit_is_left_out_and_warned_about(self):
        result = self.run_build(padding={'j700': prepare_ctxr.MAX_STAGE2_BYTES})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('boot-j700.bin', result.stderr)
        self.assertNotIn('boot-ctxr-j700.bin', self.built())
        self.assertIn('boot-ctxr-j713.bin', self.built())

    def test_a_stage2_that_cannot_be_split_does_not_stop_a_rebuild(self):
        result = self.run_build(aura=b'SOME-OTHER-AURA-BUILD')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('could not split', result.stderr)
        self.assertEqual([name for name in self.built() if name.endswith('.bin')], [])


class FollowChannelTests(unittest.TestCase):
    REV = 'a' * 40

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        (self.dir / 'flake.nix').write_text(
            '{\n  inputs.aurora.url = "github:aurora-silicon/nixos-aurora/' + self.REV + '";\n}\n')
        self.lock = {'nodes': {
            'aurora': {'inputs': {'nixpkgs': 'nixpkgs'},
                       'locked': {'lastModified': 1, 'narHash': 'sha256-x', 'owner': 'aurora-silicon',
                                  'repo': 'nixos-aurora', 'rev': self.REV, 'type': 'github'},
                       'original': {'owner': 'aurora-silicon', 'repo': 'nixos-aurora', 'rev': self.REV,
                                    'type': 'github'}},
            'nixpkgs': {'locked': {}, 'original': {}},
            'root': {'inputs': {'aurora': 'aurora'}}}, 'root': 'root', 'version': 7}
        (self.dir / 'flake.lock').write_text(json.dumps(self.lock))

    def test_channel_input_keeps_the_locked_commit(self):
        follow_channel.follow(self.dir, self.REV, 'testing')
        self.assertIn('"github:aurora-silicon/nixos-aurora/channel-testing"', (self.dir / 'flake.nix').read_text())
        lock = json.loads((self.dir / 'flake.lock').read_text())
        self.assertEqual(lock['nodes']['aurora']['locked']['rev'], self.REV)
        self.assertEqual(lock['nodes']['aurora']['original'],
                         {'owner': 'aurora-silicon', 'ref': 'channel-testing', 'repo': 'nixos-aurora', 'type': 'github'})
        self.assertIn('sudo aurora-update', (self.dir / 'README').read_text())

    def test_pinned_keeps_the_exact_commit_input(self):
        follow_channel.follow(self.dir, self.REV, 'pinned')
        self.assertIn(self.REV, (self.dir / 'flake.nix').read_text())
        self.assertEqual(json.loads((self.dir / 'flake.lock').read_text()), self.lock)

    def test_a_lock_for_another_commit_is_refused(self):
        with self.assertRaises(ValueError):
            follow_channel.follow(self.dir, 'b' * 40, 'testing')


if __name__ == '__main__':
    unittest.main()
