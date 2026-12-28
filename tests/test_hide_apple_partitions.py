"""Internal Apple Silicon partition udev rule in modules/platform.nix and hardware.nix."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODULES = ROOT / 'modules'
RULE_FILE = MODULES / '85-aurora-hide-apple-partitions.rules'

READ_RULE_RE = re.compile(r'builtins\.readFile\s+\./([0-9]+-[^;\s)]+\.(?:rules|hwdb))')


class HideApplePartitionsTests(unittest.TestCase):
    def test_rule_file_hides_internal_apple_partitions_only(self):
        text = RULE_FILE.read_text()
        self.assertIn('SUBSYSTEMS=="nvme", ATTRS{transport}=="apple-nvme"', text)
        self.assertIn('ENV{UDISKS_IGNORE}="1"', text)
        for guid in (
            '69646961-6700-11aa-aa11-00306543ecac',  # iBootSystemContainer
            '52637672-7900-11aa-aa11-00306543ecac',  # RecoveryOSContainer
            '426f6f74-0000-11aa-aa11-00306543ecac',  # Apple Boot
            '7c3457ef-0000-11aa-aa11-00306543ecac',  # Apple APFS
        ):
            self.assertIn(guid, text)
        # Must run after 80-udisks2.rules so stock udisks2 rules cannot clear UDISKS_IGNORE.
        self.assertGreater(RULE_FILE.name, '80-udisks2.rules')

    def test_platform_and_hardware_modules_install_the_rule(self):
        for name in ('platform.nix', 'hardware.nix'):
            content = (MODULES / name).read_text()
            with self.subTest(module=name):
                self.assertIn('name = "aurora-hide-apple-partitions-rules";', content)
                self.assertIn(
                    'destination = "/lib/udev/rules.d/85-aurora-hide-apple-partitions.rules";',
                    content,
                )
                self.assertIn(
                    'text = builtins.readFile ./85-aurora-hide-apple-partitions.rules;',
                    content,
                )
        # platform.nix is imported by every Aurora profile (GNOME, KDE, minimal).
        self.assertIn('./platform.nix', (MODULES / 'aurora.nix').read_text())

    def test_hardware_and_platform_udev_rules_stay_in_sync(self):
        hw_rules = set(READ_RULE_RE.findall((MODULES / 'hardware.nix').read_text()))
        plat_rules = set(READ_RULE_RE.findall((MODULES / 'platform.nix').read_text()))
        self.assertEqual(
            plat_rules,
            hw_rules,
            'modules/platform.nix and modules/hardware.nix must install the same udev/hwdb files',
        )

    def test_fedora_parity_checks_the_rule_on_all_profiles(self):
        parity = (ROOT / 'checks' / 'fedora-parity.nix').read_text()
        self.assertIn('"aurora-hide-apple-partitions-rules"', parity)


if __name__ == '__main__':
    unittest.main()
