"""Transactions of the NixOS Stage 2 trial, mirroring fedora-aurora's.

Every ESP, profile and device-tree file is real, under a temporary root;
only the block-device check, the ESP flush and the boot-time mount queries
are replaced, as in test_bootchain.py.
"""
import fcntl
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    'nixos_stage2', Path(os.environ.get('NIXOS_STAGE2_MODULE', HERE / 'nixos_stage2.py')))
nixos_stage2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nixos_stage2)
bootchain = nixos_stage2.bootchain
Refused = nixos_stage2.Refused


def dtb(board, chip='t8112', cells=1):
    dts = f'''/dts-v1/; / {{ compatible = "apple,{board}", "apple,{chip}";
              dart {{ compatible = "apple,t8110-dart"; #iommu-cells = <{cells}>; }}; }};'''
    return subprocess.check_output(['dtc', '-q', '-I', 'dts', '-O', 'dtb'], input=dts.encode())


def image(*blobs, aura=b'AURA'):
    return aura + b''.join(blobs) + gzip.compress(b'U-BOOT', mtime=0)


@unittest.skipUnless(shutil.which('dtc') and shutil.which('fdtget'), 'requires dtc')
class NixosTrialTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.addCleanup(patch.stopall)
        patch.object(nixos_stage2.NixosUpdate, 'check_esp').start()
        self.flush = patch.object(nixos_stage2.NixosUpdate, 'flush_esp').start()
        self.env = {
            'AURORA_STAGE2_DIR': '/stage2', 'AURORA_STAGE2_SOURCE': '/stage2/boot.bin',
            'M1N1': '/stage2/aura.bin', 'AURORA_MONITOR_FREE_MARKER': '/stage2/monitor-free',
            'TARGET': '/esp/m1n1/boot.bin', 'ESP_ROOT': '/esp', 'ESP_DEVICE': '/dev/test-esp',
            'ESP_FSTYPE': 'vfat', 'AURORA_SYSTEM_PROFILES': '/nix/var/nix/profiles',
        }
        self.put('/stage2/aura.bin', b'AURA')
        self.target = self.put('/esp/m1n1/boot.bin', b'GOOD-STAGE2')
        self.backup = self.put('/esp/m1n1/boot.bin.old', b'OLDER-STAGE2')
        self.candidate = self.target.with_name('boot.bin.next')
        self.prev = self.target.with_name('boot.bin.prev')
        self.marker = self.root / 'esp/aura-try'
        self.attempts = self.root / 'var/lib/aurora-stage2/attempts'
        self.put('/proc/device-tree/compatible', b'apple,j413\0apple,t8112\0')
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b4\0')
        self.payload = self.stage2(image(dtb('j413', cells=5)))
        self.generation(1, 'kernel-7.3', abi=1)

    def put(self, path, content):
        path = self.root / path.lstrip('/')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def stage2(self, payload, abi=1):
        self.put('/stage2/boot.bin', payload)
        self.env['AURORA_STAGE2_SHA256'] = hashlib.sha256(payload).hexdigest()
        if abi is None:
            (self.root / 'stage2/dtb-abi').unlink(missing_ok=True)
        else:
            self.put('/stage2/dtb-abi', f'{abi}\n'.encode())
        return payload

    def generation(
        self,
        number,
        kernel,
        abi=None,
        profile='system',
        specialisations=(),
        nixos_version=True,
        bootspec=True,
    ):
        """A system profile link to a toplevel, as nixos-rebuild leaves it."""
        toplevel = self.root / f'nix/store/{profile}-{number}-toplevel'
        toplevel.mkdir(parents=True)
        if nixos_version:
            (toplevel / 'nixos-version').write_text('26.05\n')
        image = self.root / f'nix/store/{kernel}/Image'
        image.parent.mkdir(parents=True, exist_ok=True)
        image.touch()
        (toplevel / 'kernel').symlink_to(image)
        if abi is not None:
            (toplevel / 'aurora-dtb-abi').write_text(f'{abi}\n')
        spec_json = {}
        for name, special_kernel, special_abi in specialisations:
            special = self.root / f'nix/store/{profile}-{number}-{name}'
            special.mkdir()
            if nixos_version:
                (special / 'nixos-version').write_text('26.05\n')
            other = self.root / f'nix/store/{special_kernel}/Image'
            other.parent.mkdir(parents=True, exist_ok=True)
            other.touch()
            (special / 'kernel').symlink_to(other)
            if special_abi is not None:
                (special / 'aurora-dtb-abi').write_text(f'{special_abi}\n')
            (toplevel / 'specialisation').mkdir(exist_ok=True)
            (toplevel / 'specialisation' / name).symlink_to(special)
            spec_json[name] = {
                'org.nixos.bootspec.v1': {
                    'init': f'/nix/store/{profile}-{number}-{name}/init',
                    'initrd': f'/nix/store/{profile}-{number}-{name}/initrd',
                    'kernel': f'/nix/store/{special_kernel}/Image',
                    'kernelParams': [],
                    'label': f'NixOS {number} ({name})',
                    'system': 'aarch64-linux',
                    'toplevel': f'/nix/store/{profile}-{number}-{name}',
                },
                'org.nixos.specialisation.v1': {},
            }
        if bootspec:
            (toplevel / 'boot.json').write_text(json.dumps({
                'org.nixos.bootspec.v1': {
                    'init': f'/nix/store/{profile}-{number}-toplevel/init',
                    'initrd': f'/nix/store/{profile}-{number}-toplevel/initrd',
                    'kernel': f'/nix/store/{kernel}/Image',
                    'kernelParams': [],
                    'label': f'NixOS {number}',
                    'system': 'aarch64-linux',
                    'toplevel': f'/nix/store/{profile}-{number}-toplevel',
                },
                'org.nixos.specialisation.v1': spec_json,
            }))
        base = self.root / 'nix/var/nix/profiles'
        if profile != 'system':
            base = base / 'system-profiles'
        base.mkdir(parents=True, exist_ok=True)
        (base / f'{profile}-{number}-link').symlink_to(toplevel)
        current = base / profile
        current.unlink(missing_ok=True)
        current.symlink_to(f'{profile}-{number}-link')
        return toplevel

    def update(self):
        return nixos_stage2.NixosUpdate(self.root, self.env)

    def install(self):
        self.update().install()

    def commit(self):
        self.update().commit()

    def trial_boot(self, relative='m1n1/boot.bin.next'):
        self.marker.write_bytes(f'spent\n{relative}\n'.encode())
        self.put('/proc/device-tree/chosen/aurora,trial', relative.encode() + b'\0')

    def sane(self):
        self.put('/sys/kernel/debug/devices_deferred', b'')
        original = bootchain.subprocess.check_output

        def output(command, **kwargs):
            if command[0] == 'findmnt':
                return '/dev/mapper/root\n'
            if command[0] == 'lsblk':
                return 'dm-0\nnvme0n1p5\nnvme0n1\n'
            return original(command, **kwargs)
        patch.object(bootchain.subprocess, 'check_output', side_effect=output).start()

    def unchanged(self):
        self.assertEqual(self.target.read_bytes(), b'GOOD-STAGE2')
        self.assertEqual(self.backup.read_bytes(), b'OLDER-STAGE2')
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.candidate.exists())

    # Arm, commit, fall back, guard: the transactions fedora-aurora tests.

    def test_mirror_precedes_trial(self):
        def mirror(root, env):
            self.unchanged()

        with patch.object(nixos_stage2, 'mirror_identity', side_effect=mirror) as run:
            self.install()
            run.assert_called_once_with(self.root, self.env)
        self.assertTrue(self.marker.exists())

    def test_mirror_failure_stops_legacy_replacement(self):
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b3\0')
        with patch.object(nixos_stage2, 'mirror_identity', side_effect=subprocess.CalledProcessError(1, 'mirror')):
            with self.assertRaises(subprocess.CalledProcessError):
                self.install()
        self.unchanged()

    def test_mirror_failure_keeps_the_live_image_and_no_trial(self):
        with patch.object(nixos_stage2, 'mirror_identity', side_effect=subprocess.TimeoutExpired('mirror', 90)):
            with self.assertRaises(subprocess.TimeoutExpired):
                self.install()
        self.unchanged()

    def test_no_mirror_on_check_or_unchanged_image(self):
        with patch.object(nixos_stage2, 'mirror_identity') as run:
            self.update().check()
            self.stage2(self.target.read_bytes())
            self.install()
            run.assert_not_called()
        self.unchanged()

    def test_install_arms_a_trial_and_keeps_the_live_image(self):
        self.install()
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot.bin.next\n')
        self.assertEqual(self.candidate.read_bytes(), self.payload)
        self.assertEqual(self.target.read_bytes(), b'GOOD-STAGE2')
        self.assertEqual(self.backup.read_bytes(), b'OLDER-STAGE2')
        receipt = json.loads(self.target.with_name('boot.bin.next.json').read_text())
        digest = hashlib.sha256(self.payload).hexdigest()
        self.assertEqual(receipt, {'kernel': digest, 'path': 'm1n1/boot.bin.next', 'sha256': digest,
                                   'dtb_offset': 4, 'generation': 1})
        self.assertEqual(json.loads((self.attempts / digest).read_text()), receipt)
        self.commit()  # The boot that staged it is not a trial boot.
        self.assertTrue(self.marker.exists())
        self.assertEqual(self.target.read_bytes(), b'GOOD-STAGE2')

    def test_trial_boot_commits_the_candidate(self):
        self.install()
        self.trial_boot()
        self.sane()
        self.commit()
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertEqual(self.prev.read_bytes(), b'GOOD-STAGE2')
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.candidate.exists())
        self.install()  # The same image again is now the live one.
        self.assertFalse(self.marker.exists())

    def test_fallback_keeps_the_live_image_and_never_rearms_that_image(self):
        self.install()
        self.marker.write_bytes(b'spent\nm1n1/boot.bin.next\n')  # Stage 1 fell back.
        self.assertEqual(self.target.read_bytes(), b'GOOD-STAGE2')
        self.assertEqual(self.candidate.read_bytes(), self.payload)
        before = self.esp()
        for action, outcome in ((self.commit, 'fell back'), (self.install, 'not rearming')):
            with self.subTest(action=action.__name__), patch('builtins.print') as log:
                action()
                message = log.call_args.args[0]
                self.assertIn(outcome, message)
                self.assertNotIn('update-aura', message)
                self.assertNotIn('--retry', message)
                self.assertIn('journalctl -u aurora-stage2-commit -u aurora-stage2-guard', message)
                self.assertIn('different Stage 2 image', message)
                self.assertEqual(self.esp(), before)

    def test_a_new_image_after_a_fallback_gets_its_own_trial_and_keeps_the_evidence(self):
        self.install()
        failed = self.candidate.read_bytes()
        self.marker.write_bytes(b'spent\nm1n1/boot.bin.next\n')
        self.stage2(self.payload + b'chosen.bootargs=quiet\n')
        self.install()
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot.bin.next\n')
        saved = list(self.target.parent.glob('boot.bin.failed-*'))
        self.assertTrue(any(p.read_bytes() == failed for p in saved))

    def test_uncommitted_trial_guard_reboots_to_the_configured_image(self):
        self.install()
        self.trial_boot()
        with patch.object(bootchain.subprocess, 'run') as command:
            self.update().guard()
        command.assert_called_once_with(['systemctl', '--no-block', 'reboot'], check=True)
        self.assertEqual(self.target.read_bytes(), b'GOOD-STAGE2')

    def test_committed_trial_guard_does_nothing(self):
        self.install()
        self.trial_boot()
        self.sane()
        self.commit()
        with patch.object(bootchain.subprocess, 'run') as command:
            self.update().guard()
        command.assert_not_called()

    def test_failed_dt_checks_refuse_the_commit(self):
        self.install()
        self.trial_boot()
        self.sane()
        self.put('/sys/kernel/debug/devices_deferred', b'dcp\tplatform: waiting for supplier\n')
        dcp = self.root / 'sys/bus/platform/devices/dcp'
        dcp.mkdir(parents=True)
        (dcp / 'of_node').symlink_to(self.root / 'proc/device-tree')
        with self.assertRaisesRegex(Refused, 'DT device still deferred'):
            self.commit()
        self.assertEqual(self.target.read_bytes(), b'GOOD-STAGE2')
        self.assertTrue(self.candidate.exists())

    def test_old_stage1_replaces_directly_with_a_backup(self):
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b3\0')
        self.install()
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertEqual(self.backup.read_bytes(), b'GOOD-STAGE2')
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.candidate.exists())

    def test_unchanged_image_writes_nothing(self):
        self.target.write_bytes(self.payload)
        self.install()
        self.assertEqual(self.backup.read_bytes(), b'OLDER-STAGE2')
        self.assertFalse(self.marker.exists())

    def test_digest_mismatch_is_refused(self):
        self.env['AURORA_STAGE2_SHA256'] = '0' * 64
        with self.assertRaisesRegex(Refused, 'does not match its digest'):
            self.install()
        self.unchanged()

    def test_ctxr_slot_is_trialled_and_committed_alone(self):
        self.put('/stage2/monitor-free', b'')
        self.put('/proc/device-tree/compatible', b'apple,j700\0apple,t8140\0')
        ctxr = self.put('/esp/m1n1/boot-ctxr.bin', b'GOOD-CTXR')
        self.env['TARGET'] = '/esp/m1n1/boot-ctxr.bin'
        payload = self.stage2(image(dtb('j700', 't8140')))
        self.install()
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot-ctxr.bin.next\n')
        self.trial_boot('m1n1/boot-ctxr.bin.next')
        self.sane()
        self.env['TARGET'] = '/esp/m1n1/boot.bin'  # The boot service names boot.bin.
        self.commit()
        self.assertEqual(ctxr.read_bytes(), payload)
        self.assertEqual(self.target.read_bytes(), b'GOOD-STAGE2')
        self.assertEqual(ctxr.with_name('boot-ctxr.bin.prev').read_bytes(), b'GOOD-CTXR')

    # --boot-file: a checked destination for an enrolled Stage 1 that loads
    # another m1n1/ file than the packaged one (nixos-aurora#282).

    def explicit(self, name='boot.bin'):
        return nixos_stage2.NixosUpdate(self.root, self.env, boot_file=name)

    def macho(self):
        self.put('/stage2/monitor-free', b'')
        self.put('/proc/device-tree/compatible', b'apple,j614s\0apple,t6040\0')
        return self.put('/esp/m1n1/boot-ctxr.bin', b'UNUSED-CTXR')

    def test_explicit_boot_bin_is_trialled_and_committed_on_macho(self):
        ctxr = self.macho()
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b13\0')
        self.loaded(self.target.read_bytes())
        payload = self.stage2(image(dtb('j614s', 't6040')))
        self.explicit().install()
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot.bin.next\n')
        # The previous image stays live until the trial commits.
        self.assertEqual(self.target.read_bytes(), b'GOOD-STAGE2')
        self.trial_boot('m1n1/boot.bin.next')
        self.sane()
        # A recording Stage 1 (1.0.0b13) still reporting the old image's digest
        # must refuse to commit without touching the ESP or attempt state.
        esp_before = self.esp()
        attempts_before = {p.name: p.read_bytes() for p in sorted(self.attempts.iterdir())}
        with self.assertRaisesRegex(Refused, 'measurement'):
            self.explicit().commit()
        self.assertEqual(self.esp(), esp_before)
        self.assertEqual({p.name: p.read_bytes() for p in sorted(self.attempts.iterdir())}, attempts_before)
        # Once Stage 1 reports the trial candidate's digest, commit succeeds.
        self.loaded(payload)
        self.explicit().commit()
        self.assertEqual(self.target.read_bytes(), payload)
        self.assertEqual(self.prev.read_bytes(), b'GOOD-STAGE2')
        self.assertEqual(ctxr.read_bytes(), b'UNUSED-CTXR')

    def test_explicit_boot_file_fallback_keeps_the_previous_image(self):
        ctxr = self.macho()
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b13\0')
        self.loaded(self.target.read_bytes())
        self.stage2(image(dtb('j614s', 't6040')))
        self.explicit().install()
        self.marker.write_bytes(b'spent\nm1n1/boot.bin.next\n')  # Stage 1 fell back.
        with patch('builtins.print'):
            self.explicit().commit()
        self.assertEqual(self.target.read_bytes(), b'GOOD-STAGE2')
        self.assertEqual(ctxr.read_bytes(), b'UNUSED-CTXR')

    def test_check_compares_the_explicit_boot_file(self):
        self.macho()
        payload = image(dtb('j614s', 't6040'))
        self.put('/stage2/ctxr/boot-ctxr-j614s.bin', payload)
        self.target.write_bytes(payload)
        self.generation(2, 'kernel-old', abi=0)
        # No change to the file Stage 1 loads: the unused CTXR file must not
        # cause an ABI refusal before the boot menu is updated.
        self.explicit().check()

    def test_explicit_boot_ctxr_without_a_ctxr_selection_is_refused(self):
        # No monitor-free marker: this Mac's Stage 1 loads the combined boot.bin.
        self.put('/proc/device-tree/compatible', b'apple,j614s\0apple,t6040\0')
        self.put('/esp/m1n1/boot-ctxr.bin', b'UNUSED-CTXR')
        before = self.esp()
        for mode in ('install', 'check', 'commit'):
            with self.subTest(mode), self.assertRaisesRegex(Refused, 'needs a CTXR selection'):
                getattr(self.explicit('boot-ctxr.bin'), mode)()
        self.assertEqual(self.esp(), before)

    def test_explicit_boot_file_that_does_not_exist_is_refused(self):
        self.macho()
        self.stage2(image(dtb('j614s', 't6040')))
        self.target.unlink()
        before = self.esp()
        with self.assertRaisesRegex(Refused, 'm1n1/boot.bin does not exist'):
            self.explicit().install()
        self.assertEqual(self.esp(), before)

    def test_explicit_boot_file_needs_a_stage1_that_trials(self):
        # A direct replacement would drop the previous image before any boot proved the new one.
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b3\0')
        before = self.esp()
        for mode in ('install', 'check'):
            with self.subTest(mode), self.assertRaisesRegex(Refused, 'needs aura Stage 1 1.0.0b4 or later'):
                getattr(self.explicit(), mode)()
        self.assertEqual(self.esp(), before)

    def test_explicit_boot_bin_with_a_b5_stage1_running_it_is_accepted(self):
        self.macho()
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b5\0')
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage2-version', b'1.0.0b5\0')
        self.target.write_bytes(b'AURA##aura_ver##1.0.0b5\0GOOD-STAGE2')
        self.put('/stage2/aura.bin', b'AURA##aura_ver##1.0.0b10\0')
        self.stage2(image(dtb('j614s', 't6040'), aura=b'AURA##aura_ver##1.0.0b10\0'))
        self.explicit().install()
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot.bin.next\n')

    def test_explicit_boot_bin_holding_another_aura_than_the_running_one_is_held(self):
        ctxr = self.macho()
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b5\0')
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage2-version', b'1.0.0b5\0')
        self.target.write_bytes(b'AURA##aura_ver##1.0.0b10\0OTHER')
        self.stage2(image(dtb('j614s', 't6040'), aura=b'AURA##aura_ver##1.0.0b12\0'))
        before = self.esp()
        with patch('sys.stderr') as stderr:
            self.explicit().install()
        self.assertEqual(self.esp(), before)
        self.assertIn('Stage 2 1.0.0b5 booted, but m1n1/boot.bin holds aura 1.0.0b10',
                      ''.join(call.args[0] for call in stderr.write.call_args_list))
        self.assertEqual(ctxr.read_bytes(), b'UNUSED-CTXR')

    def test_explicit_boot_file_on_b5_requires_positive_enrollment_evidence(self):
        self.macho()
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b5\0')
        self.put('/stage2/aura.bin', b'AURA##aura_ver##1.0.0b10\0')
        self.stage2(image(dtb('j614s', 't6040'), aura=b'AURA##aura_ver##1.0.0b10\0'))
        stage2_ver = self.root / 'proc/device-tree/chosen/asahi,m1n1-stage2-version'
        cases = (
            ('missing running Stage 2 version', None, b'AURA##aura_ver##1.0.0b5\0GOOD-STAGE2', 'no running Stage 2 version'),
            ('untagged target file', b'1.0.0b5\0', b'GOOD-STAGE2', 'has no aura version tag'),
            ('empty target file', b'1.0.0b5\0', b'', 'has no aura version tag'),
        )
        for label, running, target_bytes, expected in cases:
            with self.subTest(label):
                if running is None:
                    stage2_ver.unlink(missing_ok=True)
                else:
                    self.put('/proc/device-tree/chosen/asahi,m1n1-stage2-version', running)
                self.target.write_bytes(target_bytes)
                before = self.esp()
                with patch('sys.stderr') as stderr:
                    self.explicit().install()
                self.assertEqual(self.esp(), before)
                self.assertFalse(self.marker.exists())
                self.assertFalse(self.candidate.exists())
                self.assertFalse(self.attempts.exists() and list(self.attempts.iterdir()))
                self.assertIn(expected, ''.join(call.args[0] for call in stderr.write.call_args_list))

        # Default (non---boot-file) behavior on Stage 1 b5 with missing evidence is preserved.
        stage2_ver.unlink(missing_ok=True)
        self.env['TARGET'] = '/esp/m1n1/boot-ctxr.bin'
        self.install()
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot-ctxr.bin.next\n')

    def test_switching_destination_refuses_while_other_trial_is_active(self):
        ctxr = self.macho()
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b13\0')
        payload = self.stage2(image(dtb('j614s', 't6040')))
        self.put('/stage2/ctxr/boot-ctxr-j614s.bin', payload)
        ctxr.write_bytes(payload)  # Default boot-ctxr.bin is already live.
        self.loaded(self.target.read_bytes())
        self.explicit('boot.bin').install()
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot.bin.next\n')

        # Removing --boot-file before reboot must be refused by both check and install.
        self.env['TARGET'] = '/esp/m1n1/boot-ctxr.bin'
        self.env['AURORA_STAGE2_SOURCE'] = '/stage2/ctxr/boot-ctxr-j614s.bin'
        for mode in ('check', 'install'):
            with self.subTest(state='armed', mode=mode), self.assertRaisesRegex(Refused, r'm1n1/boot\.bin\.next is armed'):
                getattr(self.update(), mode)()
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot.bin.next\n')

        # Pre-switch check must still refuse even if the new build omits this board's CTXR image.
        (self.root / 'stage2/ctxr/boot-ctxr-j614s.bin').unlink()
        with self.subTest(state='armed-missing-source'), self.assertRaisesRegex(Refused, r'm1n1/boot\.bin\.next is armed'):
            self.update().check()
        self.put('/stage2/ctxr/boot-ctxr-j614s.bin', payload)

        # An uncommitted running trial for the other destination is also refused.
        self.trial_boot('m1n1/boot.bin.next')
        for mode in ('check', 'install'):
            with self.subTest(state='spent', mode=mode), self.assertRaisesRegex(Refused, r'm1n1/boot\.bin\.next is running'):
                getattr(self.update(), mode)()

        # A foreign / hand-written marker without updater receipt or pending attempt is left alone.
        self.marker.write_bytes(b'armed\nm1n1/boot.bin.next\n')
        self.target.with_name('boot.bin.next.json').unlink()
        for p in self.attempts.iterdir():
            p.unlink()
        self.update().check()
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot.bin.next\n')

        # Reverse direction: arm boot-ctxr.bin.next, then switch to --boot-file boot.bin while boot.bin is live.
        self.marker.unlink()
        ctxr.write_bytes(b'UNUSED-CTXR')
        self.target.write_bytes(payload)
        self.loaded(ctxr.read_bytes())
        self.update().install()
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot-ctxr.bin.next\n')
        for mode in ('check', 'install'):
            with self.subTest(direction='reverse', mode=mode), self.assertRaisesRegex(Refused, r'm1n1/boot-ctxr\.bin\.next is armed'):
                getattr(self.explicit('boot.bin'), mode)()

    def test_explicit_boot_file_stage1_did_not_load_is_held(self):
        # With #352's check: the name must be the bytes /chosen/aurora,boot-security records.
        ctxr = self.macho()
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b13\0')
        self.loaded(ctxr.read_bytes())
        self.stage2(image(dtb('j614s', 't6040')))
        before = self.esp()
        with patch('sys.stderr') as stderr:
            self.explicit().install()
        self.assertEqual(self.esp(), before)
        self.assertIn('Stage 1 loads m1n1/boot-ctxr.bin, not m1n1/boot.bin',
                      ''.join(call.args[0] for call in stderr.write.call_args_list))
        self.loaded(self.target.read_bytes())
        self.explicit().install()
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot.bin.next\n')
        self.assertEqual(self.target.read_bytes(), b'GOOD-STAGE2')

    def test_an_inherited_boot_file_variable_is_ignored(self):
        # The name comes only from --boot-file; the commit and guard units start clean.
        ctxr = self.macho()
        self.env['AURORA_STAGE2_BOOT_FILE'] = 'boot.bin'
        self.env['TARGET'] = '/esp/m1n1/boot-ctxr.bin'
        self.stage2(image(dtb('j614s', 't6040')))
        self.install()
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot-ctxr.bin.next\n')
        self.assertEqual(ctxr.read_bytes(), b'UNUSED-CTXR')
        self.assertEqual(self.target.read_bytes(), b'GOOD-STAGE2')
        self.assertFalse(self.candidate.exists())

    def main_env(self):
        env = dict(self.env, AURORA_STAGE2_ROOT=str(self.root),
                   AURORA_STAGE2_LOCK=str(self.root / 'lock'))
        return patch.dict(os.environ, env, clear=True)

    def test_main_takes_the_boot_file_as_an_argument(self):
        with self.main_env(), patch('sys.stderr') as stderr:
            with self.assertRaises(SystemExit):
                nixos_stage2.main(['--boot-file', '../elsewhere', 'install'])
            self.assertEqual(nixos_stage2.main(['--boot-file', 'boot-ctxr.bin', 'install']), 1)
        written = ''.join(call.args[0] for call in stderr.write.call_args_list)
        self.assertIn('aurora-stage2 install: --boot-file boot-ctxr.bin needs a CTXR selection', written)
        self.unchanged()
        with self.assertRaisesRegex(Refused, 'invalid Stage 2 boot filename'):
            self.explicit('../elsewhere')

    # The newest bootloader install decides the trial.

    def test_a_second_install_before_reboot_replaces_the_untried_candidate(self):
        self.install()
        first = hashlib.sha256(self.payload).hexdigest()
        second = self.stage2(self.payload + b'chosen.bootargs=quiet\n')
        self.install()
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot.bin.next\n')
        self.assertEqual(self.candidate.read_bytes(), second)
        self.assertFalse((self.attempts / first).exists())
        self.assertFalse(list(self.target.parent.glob('boot.bin.failed-*')))
        self.install()  # The same bytes stay armed.
        self.assertEqual(self.candidate.read_bytes(), second)

    def test_rollback_to_the_live_image_withdraws_the_untried_candidate(self):
        self.install()
        self.stage2(b'GOOD-STAGE2')
        self.install()
        self.unchanged()
        self.assertFalse(list(self.attempts.iterdir()))

    def test_a_trial_boot_that_committed_may_arm_the_next_image(self):
        self.install()
        self.trial_boot()
        self.sane()
        self.commit()
        following = self.stage2(self.payload + b'chosen.bootargs=quiet\n')
        self.install()
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot.bin.next\n')
        self.assertEqual(self.candidate.read_bytes(), following)

    def test_a_committed_trial_boot_arms_again_after_withdrawing_an_image(self):
        self.install()
        committed = self.payload
        self.trial_boot()
        self.sane()
        self.commit()
        self.stage2(committed + b'chosen.bootargs=quiet\n')
        self.install()
        self.stage2(committed)
        self.install()  # Back to the live image: the untried one is withdrawn.
        self.assertFalse(self.marker.exists())
        following = self.stage2(committed + b'chosen.bootargs=splash\n')
        self.install()  # Same trial boot, receipt gone: still an ordinary boot.
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot.bin.next\n')
        self.assertEqual(self.candidate.read_bytes(), following)
        self.assertEqual(self.target.read_bytes(), committed)

    def test_an_uncommitted_trial_boot_refuses_a_new_image(self):
        self.install()
        self.trial_boot()
        before = self.candidate.read_bytes()
        self.stage2(self.payload + b'chosen.bootargs=quiet\n')
        with self.assertRaisesRegex(Refused, 'trial is running'):
            self.install()
        self.assertEqual(self.candidate.read_bytes(), before)

    def test_another_owners_marker_is_kept(self):
        self.marker.write_bytes(b'armed\nother/image.bin\n')
        with self.assertRaisesRegex(Refused, 'another aura-try'):
            self.install()
        self.assertEqual(self.marker.read_bytes(), b'armed\nother/image.bin\n')

    # The DT ABI generation guard over the generations GRUB lists.

    def test_an_older_listed_generation_refuses_before_any_esp_write(self):
        self.generation(2, 'kernel-7.1', abi=0)
        self.generation(3, 'kernel-7.3', abi=1)
        with self.assertRaises(Refused) as result:
            self.install()
        message = str(result.exception)
        self.assertIn('DT ABI generation 1', message)
        self.assertIn('sudo nixos-rebuild boot', message)
        self.assertNotIn('update-aura', message)
        self.assertNotIn('dnf', message)
        self.assertIn('system-2 (generation 0)', message)
        self.assertNotIn('system-1 ', message)
        self.assertIn('sudo nix-env --profile ' + str(self.root / 'nix/var/nix/profiles/system')
                      + ' --delete-generations 2', message)
        self.assertNotIn('\n', message)
        self.unchanged()
        self.assertFalse(self.attempts.exists())
        self.assertTrue((self.root / 'nix/var/nix/profiles/system-2-link').exists())

    def test_an_undeclared_generation_with_another_kernel_is_generation_one(self):
        self.generation(2, 'kernel-7.2')
        self.install()

    def test_an_undeclared_generation_still_refuses_a_later_generation(self):
        self.stage2(image(dtb('j413', cells=5)), abi=2)
        self.generation(2, 'kernel-7.2')
        self.generation(3, 'kernel-7.3', abi=2)
        with self.assertRaisesRegex(Refused, r'system-2 \(generation 1\)'):
            self.install()
        self.unchanged()

    def test_an_undeclared_generation_with_the_same_kernel_shares_its_generation(self):
        self.generation(2, 'kernel-7.3')
        self.install()
        self.assertTrue(self.marker.exists())

    def test_higher_or_equal_listed_generations_allow_the_change(self):
        self.generation(2, 'kernel-7.4', abi=2)
        self.stage2(self.payload, abi=1)
        self.install()
        self.assertTrue(self.marker.exists())

    def test_generations_beyond_the_grub_limit_are_not_listed(self):
        self.generation(2, 'kernel-7.1', abi=0)
        for number in (3, 4):
            self.generation(number, 'kernel-7.3', abi=1)
        self.env['AURORA_CONFIGURATION_LIMIT'] = '2'
        self.install()
        self.assertTrue(self.marker.exists())
        self.env['AURORA_CONFIGURATION_LIMIT'] = '3'
        with self.assertRaisesRegex(Refused, r'system-2 \(generation 0\)'):
            self.stage2(self.payload + b'chosen.bootargs=quiet\n')
            nixos_stage2.NixosUpdate(self.root, self.env).check_generations()
        # GRUB configurationLimit = 0 emits zero historical entries.
        self.env['AURORA_CONFIGURATION_LIMIT'] = '0'
        nixos_stage2.NixosUpdate(self.root, self.env).check_generations()

    def test_systemd_boot_configuration_limit_zero_is_unlimited(self):
        self.generation(2, 'kernel-7.1', abi=0)
        for number in (3, 4):
            self.generation(number, 'kernel-7.3', abi=1)
        self.env['AURORA_BOOTLOADER'] = 'systemd-boot'
        self.env['AURORA_CONFIGURATION_LIMIT'] = '2'
        self.update().check_generations()
        self.env['AURORA_CONFIGURATION_LIMIT'] = '0'
        with self.assertRaisesRegex(Refused, r'systemd-boot still lists system-2 \(generation 0\)'):
            self.update().check_generations()

    def test_loader_generation_eligibility_matches_grub_and_systemd_boot(self):
        # ABI 0 generation with a valid BootSpec (boot.json) and no GRUB marker.
        self.generation(2, 'kernel-7.1', abi=0, nixos_version=False, bootspec=True)
        # ABI 0 generation with only the GRUB marker and no BootSpec.
        self.generation(3, 'kernel-7.0', abi=0, nixos_version=True, bootspec=False)

        # GRUB sees system-3 (nixos-version) and skips system-2 (no nixos-version).
        with self.assertRaisesRegex(Refused, r'GRUB still lists system-3 \(generation 0\)'):
            self.update().check_generations()
        self.assertEqual(set(self.update().retained()), {'system-1', 'system-3'})

        # systemd-boot sees system-2 (boot.json) and skips system-3 (no boot.json).
        self.env['AURORA_BOOTLOADER'] = 'systemd-boot'
        with self.assertRaisesRegex(Refused, r'systemd-boot still lists system-2 \(generation 0\)'):
            self.update().check_generations()
        self.assertEqual(set(self.update().retained()), {'system-1', 'system-2'})

    def test_specialisations_and_named_profiles_are_listed(self):
        self.generation(2, 'kernel-7.3', abi=1, specialisations=[('old', 'kernel-7.1', 0)])
        with self.assertRaisesRegex(Refused, r'system-2/old \(generation 0\)'):
            self.install()
        shutil.rmtree(self.root / 'nix/store/system-2-toplevel/specialisation')
        self.generation(1, 'kernel-7.0', abi=0, profile='work')
        with self.assertRaisesRegex(Refused, r'work-1 \(generation 0\).*system-profiles/work --delete-generations 1'):
            self.install()
        self.unchanged()

    def test_systemd_boot_includes_hyphenated_named_profiles(self):
        self.generation(2, 'kernel-7.3', abi=1)
        self.generation(1, 'kernel-7.0', abi=0, profile='work-rescue')
        # GRUB ignores profile names outside [A-Za-z0-9_]+, while systemd-boot retains them.
        self.update().check_generations()
        self.env['AURORA_BOOTLOADER'] = 'systemd-boot'
        with self.assertRaisesRegex(
            Refused,
            r'systemd-boot still lists work-rescue-1 \(generation 0\).*system-profiles/work-rescue --delete-generations 1',
        ):
            self.install()
        self.unchanged()

    def test_invalid_declarations_refuse(self):
        self.generation(2, 'kernel-7.3')
        for value in (b'', b'-1\n', b'01\n', b'1 2\n', b'garbage'):
            with self.subTest(value=value):
                (self.root / 'nix/store/system-2-toplevel/aurora-dtb-abi').write_bytes(value)
                with self.assertRaisesRegex(Refused, 'invalid DT ABI generation'):
                    self.install()
                self.unchanged()

    def test_a_generation_added_after_arming_blocks_the_commit(self):
        self.install()
        self.trial_boot()
        self.sane()
        self.generation(2, 'kernel-7.1', abi=0)
        with self.assertRaisesRegex(Refused, 'retained kernels now require an older'):
            self.commit()
        self.assertEqual(self.target.read_bytes(), b'GOOD-STAGE2')
        self.assertFalse(self.prev.exists())

    def test_check_skips_an_unchanged_image_and_refuses_a_changed_one(self):
        self.generation(2, 'kernel-7.1', abi=0)
        self.target.write_bytes(self.payload)
        self.update().check()
        self.target.write_bytes(b'GOOD-STAGE2')
        with self.assertRaisesRegex(Refused, r'system-2 \(generation 0\)'):
            self.update().check()

    def test_check_includes_the_configuration_being_installed(self):
        toplevel = self.generation(9, 'kernel-6.9', abi=0, profile='scratch')
        (self.root / 'nix/var/nix/profiles/system-profiles/scratch-9-link').unlink()
        self.env['AURORA_TOPLEVEL'] = str(toplevel.relative_to(self.root))
        with self.assertRaisesRegex(Refused, r'the configuration being installed \(generation 0\)'):
            self.update().check()

    # Stage 2 signing: aurora-secboot's stage2 hook, when it is there.

    def signer(self, body, path='/usr/bin/aurora-secboot'):
        signer = self.put(path, f'#!{sys.executable}\n{body}'.encode())
        signer.chmod(0o755)
        return signer

    SIGN = ('import sys\n'
            'assert sys.argv[1:3] == ["stage2", "hook"]\n'
            'data = open(sys.argv[3], "rb").read()\n'
            'open(sys.argv[4], "wb").write(data + b"SIG" + b"AURSIGT1")\n')

    def test_without_a_signer_the_built_image_is_installed_unchanged(self):
        self.install()
        self.assertEqual(self.candidate.read_bytes(), self.payload)

    def test_the_signed_image_is_the_trial_candidate(self):
        self.signer(self.SIGN, '/run/current-system/sw/bin/aurora-secboot')
        self.env['AURORA_STAGE2_SIGNER'] = '/run/current-system/sw/bin/aurora-secboot'
        self.install()
        signed = self.payload + b'SIGAURSIGT1'
        self.assertEqual(self.candidate.read_bytes(), signed)
        self.assertEqual(self.target.read_bytes(), b'GOOD-STAGE2')
        receipt = json.loads(self.target.with_name('boot.bin.next.json').read_text())
        self.assertEqual(receipt['sha256'], hashlib.sha256(signed).hexdigest())

    def test_the_signed_image_replaces_directly_on_an_old_stage1(self):
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b3\0')
        self.signer(self.SIGN)
        self.install()
        self.assertEqual(self.target.read_bytes(), self.payload + b'SIGAURSIGT1')
        self.assertEqual(self.backup.read_bytes(), b'GOOD-STAGE2')

    def test_reinstalling_the_live_signed_image_writes_nothing(self):
        self.signer(self.SIGN)
        self.target.write_bytes(self.payload + b'SIGAURSIGT1')
        self.install()
        self.assertEqual(self.backup.read_bytes(), b'OLDER-STAGE2')
        self.assertFalse(self.marker.exists())

    def test_a_failing_signer_keeps_the_live_stage2(self):
        self.signer('import sys\nprint("aurora-secboot: there is no stage2.key", file=sys.stderr)\nsys.exit(1)\n')
        with self.assertRaisesRegex(Refused, 'Stage 2 signing failed: aurora-secboot: there is no stage2.key'):
            self.install()
        self.unchanged()

    def test_the_input_digest_is_checked_before_signing(self):
        self.signer(self.SIGN)
        self.env['AURORA_STAGE2_SHA256'] = hashlib.sha256(self.payload + b'SIGAURSIGT1').hexdigest()
        with self.assertRaisesRegex(Refused, 'does not match its digest'):
            self.install()
        self.unchanged()

    def test_check_compares_the_signed_image(self):
        self.signer(self.SIGN)
        self.generation(2, 'kernel-7.1', abi=0)
        self.target.write_bytes(self.payload + b'SIGAURSIGT1')
        self.update().check()
        self.target.write_bytes(self.payload)
        with self.assertRaisesRegex(Refused, r'system-2 \(generation 0\)'):
            self.update().check()

    def main_env(self):
        env = dict(self.env, AURORA_STAGE2_ROOT=str(self.root),
                   AURORA_STAGE2_LOCK=str(self.root / 'lock'))
        return patch.dict(os.environ, env, clear=True)

    def test_main_reports_a_refusal_and_keeps_the_esp(self):
        self.generation(2, 'kernel-7.1', abi=0)
        with self.main_env(), patch('sys.stderr') as stderr:
            self.assertEqual(nixos_stage2.main(['check']), 1)
        written = ''.join(call.args[0] for call in stderr.write.call_args_list)
        self.assertIn('aurora-stage2 check: this Stage 2 uses DT ABI generation 1', written)
        self.assertIn('the boot menu and Stage 2 were left unchanged', written)

        # If the fixture's Stage 1 loaded another image, check holds the
        # update instead. The host's own measurements must not decide this.
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b13\0')
        self.loaded(self.put('/esp/aura/stage2.bin', b'OTHER').read_bytes())
        before = self.esp()
        with self.main_env():
            self.assertEqual(nixos_stage2.main(['check']), 0)
        self.assertEqual(self.esp(), before)

    def test_inherited_aura_env_does_not_override_checked_stage2_aura(self):
        # An inherited AURA env var (preferred over M1N1 in bootchain.py) must
        # never override the checked build's AURORA_STAGE2_DIR/aura.bin, or
        # install would fail after withdrawing an already-armed trial.
        self.install()
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot.bin.next\n')
        second = self.stage2(self.payload + b'chosen.bootargs=quiet\n')
        self.put('/other/aura.bin', b'DIFFERENT-LENGTH-AURA')
        env = dict(self.env, AURA='/other/aura.bin', AURORA_STAGE2_ROOT=str(self.root),
                   AURORA_STAGE2_LOCK=str(self.root / 'lock'),
                   PATH=os.environ.get('PATH', ''))
        env.pop('M1N1', None)
        self.assertEqual(
            nixos_stage2.NixosUpdate(self.root, env).aura_path(),
            self.root / 'stage2/aura.bin',
        )
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(nixos_stage2.main(['check']), 0)
            self.assertEqual(nixos_stage2.main(['install']), 0)
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot.bin.next\n')
        self.assertEqual(self.candidate.read_bytes(), second)
        receipt = json.loads(self.target.with_name('boot.bin.next.json').read_text())
        self.assertEqual(receipt['sha256'], hashlib.sha256(second).hexdigest())
        self.assertEqual(receipt['dtb_offset'], len(b'AURA'))

    def test_main_waits_outside_the_commit_lock(self):
        self.install()
        self.trial_boot()
        lock = self.put('/lock', b'')
        env = dict(self.env, AURORA_STAGE2_ROOT=str(self.root), AURORA_STAGE2_LOCK=str(lock),
                   PATH=os.environ.get('PATH', ''))
        events = []

        def wait_probe():
            with lock.open('a') as stream:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            events.append('wait')

        def commit():
            with lock.open('a') as stream, self.assertRaises(BlockingIOError):
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            events.append('commit')

        with patch.dict(os.environ, env, clear=True), \
             patch.object(bootchain.Update, 'wait_probe', side_effect=wait_probe), \
             patch.object(nixos_stage2.NixosUpdate, 'commit', side_effect=commit):
            self.assertEqual(nixos_stage2.main(['commit']), 0)
        self.assertEqual(events, ['wait', 'commit'])

    def test_main_skips_probe_wait_for_manual_trials(self):
        env = dict(self.env, AURORA_STAGE2_ROOT=str(self.root), AURORA_STAGE2_LOCK=str(self.root / 'lock'),
                   PATH=os.environ.get('PATH', ''))
        for relative in ('m1n1/lab.bin', 'm1n1/boot.bin.next'):
            with self.subTest(relative=relative):
                self.trial_boot(relative)
                candidate = self.put(f'/esp/{relative}', b'MANUAL-STAGE2')
                with patch.dict(os.environ, env, clear=True), patch.object(bootchain.Update, 'wait_probe') as wait:
                    self.assertEqual(nixos_stage2.main(['commit']), 0)
                wait.assert_not_called()
                self.assertEqual(candidate.read_bytes(), b'MANUAL-STAGE2')
                self.assertEqual(self.marker.read_bytes(), f'spent\n{relative}\n'.encode())
                self.assertEqual(self.target.read_bytes(), b'GOOD-STAGE2')

    def test_main_checks_invalid_candidate_without_waiting(self):
        self.install()
        self.trial_boot()
        self.candidate.write_bytes(b'MANUAL-STAGE2')
        env = dict(self.env, AURORA_STAGE2_ROOT=str(self.root), AURORA_STAGE2_LOCK=str(self.root / 'lock'),
                   PATH=os.environ.get('PATH', ''))
        with patch.dict(os.environ, env, clear=True), patch.object(bootchain.Update, 'wait_probe') as wait, \
             patch('sys.stderr') as stderr:
            self.assertEqual(nixos_stage2.main(['commit']), 1)
        wait.assert_not_called()
        written = ''.join(call.args[0] for call in stderr.write.call_args_list)
        self.assertIn('trial candidate changed since it was armed', written)
        self.assertEqual(self.target.read_bytes(), b'GOOD-STAGE2')

    # fedora-aurora#452: only the file this boot's Stage 1 loads, never an older aura.

    def loaded(self, data):
        """This boot's record of the image Stage 1 loaded (aura 1.0.0b12 on, secboot.c)."""
        node = '/proc/device-tree/chosen/aurora,boot-security/measurement@0'
        for name, value in (('stage', 'stage1'), ('component', 'next-stage')):
            self.put(f'{node}/{name}', value.encode() + b'\0')
        self.put(f'{node}/sha256', hashlib.sha256(data).digest())

    def esp(self):
        esp = self.root / 'esp'
        return {p.relative_to(esp).as_posix(): p.read_bytes() for p in sorted(esp.rglob('*')) if p.is_file()}

    def test_stage1_loading_another_file_gets_no_trial(self):
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b13\0')
        self.loaded(self.put('/esp/aura/stage2.bin', b'LAB-STAGE2').read_bytes())
        before = self.esp()
        with patch('sys.stderr') as stderr:
            self.install()
        self.assertEqual(self.esp(), before)
        self.assertFalse(self.attempts.exists() and list(self.attempts.iterdir()))
        written = ''.join(call.args[0] for call in stderr.write.call_args_list)
        self.assertIn('Stage 1 loads aura/stage2.bin, not m1n1/boot.bin: not touching the boot chain', written)
        self.loaded(self.target.read_bytes())
        self.install()
        self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot.bin.next\n')

    def test_an_armed_candidate_stage1_does_not_load_is_withdrawn(self):
        # Armed by an adapter without the check; the same image installed again.
        self.install()
        digest = hashlib.sha256(self.payload).hexdigest()
        self.assertTrue((self.attempts / digest).exists())
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b13\0')
        self.loaded(self.put('/esp/aura/stage2.bin', b'LAB-STAGE2').read_bytes())
        with patch('sys.stderr'), patch('sys.stdout') as stdout:
            self.install()
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.candidate.exists())
        self.assertFalse((self.attempts / digest).exists())
        self.assertIn('withdrawn before it was booted: Stage 1 loads aura/stage2.bin',
                      ''.join(call.args[0] for call in stdout.write.call_args_list))
        self.unchanged()

    def test_an_older_aura_is_not_installed_without_aura_try_either(self):
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b3\0')
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage2-version', b'1.0.0b13\0')
        self.payload = self.stage2(image(dtb('j413', cells=5), aura=b'AURA##aura_ver##1.0.0b12\0'))
        with patch('sys.stderr'):
            self.install()
        self.unchanged()
        self.env['AURORA_STAGE2_ALLOW_DOWNGRADE'] = '1'
        self.install()
        self.assertEqual(self.target.read_bytes(), self.payload)


    def test_a_downgrade_flag_file_allows_one_run(self):
        # nixos-rebuild drops the environment, so the override is a file install consumes.
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b3\0')
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage2-version', b'1.0.0b13\0')
        self.payload = self.stage2(image(dtb('j413', cells=5), aura=b'AURA##aura_ver##1.0.0b12\0'))
        flag = self.put('/var/lib/aurora-stage2/allow-downgrade', b'')
        self.install()
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertFalse(flag.exists())

    def test_a_held_downgrade_skips_the_dt_abi_check(self):
        # The ESP is left as it is, so an older listed generation keeps its trees.
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b3\0')
        self.put('/proc/device-tree/chosen/asahi,m1n1-stage2-version', b'1.0.0b13\0')
        self.payload = self.stage2(image(dtb('j413', cells=5), aura=b'AURA##aura_ver##1.0.0b12\0'))
        self.generation(2, 'kernel-7.1', abi=0)
        self.update().check()
        with patch('sys.stderr'):
            self.install()
        self.unchanged()

    def test_sep_identity_mirror_guard_on_nixos_trial_and_direct_write(self):
        hi = 0x1122334455667788
        lo = 0x99aabbccddeeff01
        want = b'11223344-5566-7788-99aa-bbccddeeff01\n'
        modprobe_out = f'options apple_sep os_uuid_hi=0x{hi:016x} os_uuid_lo=0x{lo:016x}\n'.encode()
        original_run = bootchain.subprocess.run

        def fake_run(cmd, *args, **kwargs):
            if cmd and cmd[0] == 'modprobe':
                return bootchain.subprocess.CompletedProcess(cmd, 0, stdout=modprobe_out, stderr=b'')
            return original_run(cmd, *args, **kwargs)

        self.put('/sys/bus/platform/devices/240000000.sep/diag/os_identity', b'explicit\n')
        mirror = self.root / 'esp/aurora/sep-os-identity'
        helper = self.put('/helper/mirror', f'#!{sys.executable}\nimport sys\nsys.exit(0)\n'.encode())
        helper.chmod(0o755)
        self.env['AURORA_SEP_MIRROR'] = str(helper)
        with patch.object(bootchain.subprocess, 'run', side_effect=fake_run):
            # Helper exits 0 without writing -> refused, ESP untouched.
            with self.assertRaisesRegex(Refused, 'missing on the Stage 1 ESP'):
                self.install()
            self.unchanged()
            # Helper writes matching bytes -> read-back verifies -> trial armed.
            helper.write_text(
                f'#!{sys.executable}\nfrom pathlib import Path\n'
                f'p = Path({str(mirror)!r})\np.parent.mkdir(parents=True, exist_ok=True)\n'
                f'p.write_bytes({want!r})\n'
            )
            self.install()
            self.assertEqual(mirror.read_bytes(), want)
            self.assertEqual(self.marker.read_bytes(), b'armed\nm1n1/boot.bin.next\n')

            # Legacy direct-write also refuses when mirror is missing.
            self.marker.unlink()
            self.candidate.unlink()
            mirror.unlink()
            self.put('/proc/device-tree/chosen/asahi,m1n1-stage1-version', b'1.0.0b3\0')
            helper.write_text(f'#!{sys.executable}\nimport sys\nsys.exit(0)\n')
            with self.assertRaisesRegex(Refused, 'missing on the Stage 1 ESP'):
                self.install()
            self.assertEqual(self.target.read_bytes(), b'GOOD-STAGE2')

            # Saved-only /etc/kernel/cmdline while diag=chosen -> refuses without synthesizing pin.
            self.put('/sys/bus/platform/devices/240000000.sep/diag/os_identity', b'chosen\n')
            self.put(
                '/etc/kernel/cmdline',
                f'root=UUID=abc apple_sep.os_uuid_hi=0x{hi:016x} apple_sep.os_uuid_lo=0x{lo:016x}\n'.encode(),
            )
            with self.assertRaisesRegex(Refused, 'diag/os_identity=chosen'):
                self.install()
            self.assertFalse(mirror.exists())


class MirrorTests(unittest.TestCase):
    def test_live_attached_driver_runs_helper_synchronously(self):
        with tempfile.TemporaryDirectory() as directory:
            helper = Path(directory) / 'mirror'
            record = Path(directory) / 'done'
            helper.write_text(f'#!{sys.executable}\nfrom pathlib import Path\n'
                              f'Path({str(record)!r}).touch()\n')
            helper.chmod(0o755)
            env = {'AURORA_SEP_MIRROR': str(helper)}
            with patch.object(Path, 'is_dir', return_value=True), \
                    patch.object(nixos_stage2.glob, 'glob', return_value=['diag']):
                nixos_stage2.mirror_identity(Path('/'), env)
                self.assertTrue(record.is_file())
                helper.write_text(f'#!{sys.executable}\nraise SystemExit(19)\n')
                with self.assertRaises(subprocess.CalledProcessError) as error:
                    nixos_stage2.mirror_identity(Path('/'), env)
                self.assertEqual(error.exception.returncode, 19)

    def test_image_offline_and_absent_driver_skip_mirror(self):
        with patch.object(Path, 'is_dir', return_value=True) as live, \
                patch.object(nixos_stage2.glob, 'glob', return_value=['diag']) as driver, \
                patch.object(subprocess, 'run') as run:
            nixos_stage2.mirror_identity(Path('/image'), {})
            nixos_stage2.mirror_identity(Path('/'), {'AURORA_DEVICE_TREE_ESP': '/run/aurora-image-esp-partuuid'})
            live.return_value = False
            nixos_stage2.mirror_identity(Path('/'), {})
            live.return_value = True
            driver.return_value = []
            nixos_stage2.mirror_identity(Path('/'), {})
            run.assert_not_called()

class ProvenanceTests(unittest.TestCase):
    def test_bootchain_is_fedora_auroras_unchanged(self):
        provenance = json.loads((HERE / 'provenance.json').read_text())
        for name, digest in provenance['upstream_files_sha256'].items():
            with self.subTest(name):
                self.assertEqual(hashlib.sha256((HERE / name).read_bytes()).hexdigest(), digest)


if __name__ == '__main__':
    unittest.main()
