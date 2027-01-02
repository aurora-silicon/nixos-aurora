"""NixOS factory mounts consume only the shared adapter's accepted identities."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LAYOUTS = json.loads((ROOT / 'images/layouts.json').read_text())


class FactoryMountTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.entry = self.base / 'aurora-initrd-root'
        shutil.copyfile(ROOT / 'scripts/aurora-nixos-root', self.entry)
        self.rules = self.base / '61-aurora-factory.rules'
        self.events = self.base / 'events'

    def boot(self, adapter, factory=True):
        (self.base / 'aurora-initrd-root.sh').write_text('''
udevadm() { echo "$*" >> "$AURORA_UDEV_RULES/events"; }
aurora_root_main() {
''' + adapter + '\n}\n')
        args = ['--factory-efi', '1FE0-7AA4'] if factory else []
        return subprocess.run(['bash', self.entry, *args], capture_output=True, text=True,
                              env=dict(os.environ, AURORA_UDEV_RULES=str(self.base)))

    def test_two_copies_and_a_repeated_boot_select_only_their_own_filesystems(self):
        for layout in (LAYOUTS['kde'], LAYOUTS['gnome'], LAYOUTS['gnome']):
            with self.subTest(layout=layout):
                root, boot, esp = (layout[k] for k in ('rootUUID', 'bootUUID', 'efiUUID'))
                self.events.unlink(missing_ok=True)
                result = self.boot(f'ESP_DEVICE=/dev/test ESP_UUID={esp.lower()} BOOT_UUID={boot} AURORA_ROOT_UUID={root}')
                self.assertEqual(result.returncode, 0, result.stderr)
                rules = self.rules.read_text().splitlines()
                self.assertEqual(len(rules), 3)
                for line, name, uuid in zip(rules, ('root', 'boot', 'efi'), (root, boot, esp)):
                    self.assertIn(f'ENV{{ID_FS_UUID}}=="{uuid}", SYMLINK+="disk/aurora/{name}"', line)
                events = self.events.read_text().splitlines()
                self.assertEqual(events[0], 'control --reload')
                self.assertEqual(events[2::2], [f'trigger --action=change /dev/disk/by-uuid/{u}' for u in (root, boot, esp)])
                self.assertEqual(events[-1], 'wait --timeout=60 /dev/disk/aurora/root /dev/disk/aurora/boot /dev/disk/aurora/efi')

    def test_without_esp_handoff_uses_layout_serial(self):
        result = self.boot('ESP_DEVICE= ESP_UUID=0000-0000 BOOT_UUID=boot AURORA_ROOT_UUID=root')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('ENV{ID_FS_UUID}=="1FE0-7AA4"', self.rules.read_text())

    def test_rejected_handoff_never_publishes_device_links(self):
        self.assertEqual(self.boot('return 17').returncode, 17)
        self.assertFalse(self.rules.exists())
        self.assertFalse(self.events.exists())

    def test_installed_layout_uses_shared_unlock_without_factory_rules(self):
        self.assertEqual(self.boot('return 0', factory=False).returncode, 0)
        self.assertFalse(self.rules.exists())
        self.assertFalse(self.events.exists())

    def test_apfs_root_uses_partuuid_and_masks_factory_home_mount(self):
        partuuid = '0f0e0d0c-0b0a-4908-8706-050403020100'
        boot = '3429647d-29a2-411c-8924-2545fda1ec34'
        esp = '1E08-14ED'
        runtime_units = self.base / 'systemd'
        (self.base / 'aurora-initrd-root.sh').write_text(
            'udevadm() { echo "$*" >> "$AURORA_UDEV_RULES/events"; }\n'
            'aurora_root_main() {\n'
            f'  AURORA_ROOT_FSTYPE=apfs; AURORA_APFS_HANDLED=1; AURORA_APFS_PARTUUID={partuuid.upper()}\n'
            f'  ESP_DEVICE=/dev/test; ESP_UUID={esp.lower()}; BOOT_UUID={boot}\n'
            '}\n'
        )
        result = subprocess.run(
            ['bash', self.entry, '--factory-efi', '1FE0-7AA4'],
            capture_output=True, text=True,
            env=dict(os.environ, AURORA_UDEV_RULES=str(self.base),
                     AURORA_SYSTEMD_RUNTIME_DIR=str(runtime_units)),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        rules = self.rules.read_text().splitlines()
        self.assertEqual(len(rules), 3)
        self.assertIn(f'ENV{{ID_PART_ENTRY_UUID}}=="{partuuid}", SYMLINK+="disk/aurora/root"', rules[0])
        self.assertIn(f'ENV{{ID_FS_UUID}}=="{boot}", SYMLINK+="disk/aurora/boot"', rules[1])
        self.assertIn(f'ENV{{ID_FS_UUID}}=="{esp}", SYMLINK+="disk/aurora/efi"', rules[2])
        home_mask = runtime_units / 'home.mount'
        self.assertTrue(home_mask.is_symlink())
        self.assertEqual(os.readlink(home_mask), '/dev/null')
        events = self.events.read_text().splitlines()
        self.assertIn(f'wait --timeout=60 /dev/disk/by-partuuid/{partuuid}', events)
        self.assertEqual(events[-1], 'wait --timeout=60 /dev/disk/aurora/root /dev/disk/aurora/boot /dev/disk/aurora/efi')

    def test_builder_records_handoff_capability_and_original_ids(self):
        builder = (ROOT / 'scripts/build-image').read_text()
        script = builder.split('python3 - "$out" "$profile" "$root_uuid" "$boot_uuid" "$efi_uuid" <<\'PY\'\n')[1].split('\nPY\n')[0]
        for name in ('boot.img', 'root.img'):
            (self.base / name).touch()
        for desktop, layout in LAYOUTS.items():
            ids = [layout[k] for k in ('rootUUID', 'bootUUID', 'efiUUID')]
            subprocess.run(['python3', '-', self.base, f'nixos-{desktop}', *ids], input=script, text=True, check=True)
            record = json.loads((self.base / 'image.json').read_text())
            self.assertEqual(record['install_ids'], 1)
            self.assertEqual(record['apfs_root'], 1)
            self.assertEqual([record[k] for k in ('root_uuid', 'boot_uuid', 'efi_uuid')], ids)

    def test_builder_machine_nix_preserves_per_install_devices(self):
        builder = (ROOT / 'scripts/build-image').read_text()
        script = builder.split(
            'python3 - "$target/etc/nixos" "$revision" "$desktop" "$root/images/layouts.json" "$channel" <<\'PY\'\n'
        )[1].split('\nPY\n')[0]
        for desktop, layout in LAYOUTS.items():
            out = self.base / f'etc-nixos-{desktop}'
            out.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                ['python3', '-', out, '1' * 40, desktop, ROOT / 'images/layouts.json', 'testing'],
                input=script, text=True, check=True,
            )
            machine = (out / 'machine.nix').read_text()
            self.assertIn('perInstallDevices = true;', machine)
            rewritten = (
                machine
                .replace(layout['rootUUID'], 'eb688499-cc41-4c4c-b00b-dbf33e05427c')
                .replace(layout['bootUUID'], '3429647d-29a2-411c-8924-2545fda1ec34')
                .replace(layout['efiUUID'], '1E08-14ED')
            )
            self.assertIn('perInstallDevices = true;', rewritten)
            self.assertIn('rootUUID = "eb688499-cc41-4c4c-b00b-dbf33e05427c";', rewritten)
            self.assertIn('bootUUID = "3429647d-29a2-411c-8924-2545fda1ec34";', rewritten)
            self.assertIn('efiUUID = "1E08-14ED";', rewritten)
