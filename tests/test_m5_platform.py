import configparser
import hashlib
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT / 'm5-platform'


def ini(path):
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    parser.read_string(path.read_text())
    return parser


class M5PlatformTests(unittest.TestCase):
    def test_files_are_the_recorded_fedora_copies(self):
        provenance = json.loads((FILES / 'provenance.json').read_text())
        names = {p.name for p in FILES.iterdir()} - {'provenance.json'}
        self.assertEqual(set(provenance['upstream_files_sha256']), names)
        for name, digest in provenance['upstream_files_sha256'].items():
            self.assertEqual(hashlib.sha256((FILES / name).read_bytes()).hexdigest(), digest, name)

    def test_policy_follows_the_kernel_sleep_selection(self):
        unit = ini(FILES / 'aurora-m5-sleep-policy.service')
        self.assertNotIn('ConditionFirmware', unit['Unit'])
        self.assertEqual(unit['Service']['RemainAfterExit'], 'yes')
        self.assertIn('systemd-logind.service', unit['Unit']['Before'].split())
        self.assertIn('grep -Fq "[deep]" /sys/power/mem_sleep', unit['Service']['ExecStart'])
        self.assertIn('/run/systemd/logind.conf.d/90-aurora-m5-lid.conf', unit['Service']['ExecStart'])
        self.assertIn('/run/systemd/logind.conf.d/01-aurora-m5-lid.conf', unit['Service']['ExecStart'])
        login = ini(FILES / '01-aurora-m5-lid.conf')['Login']
        self.assertEqual(dict(login), {
            'HandleLidSwitch': 'suspend',
            'HandleLidSwitchExternalPower': 'suspend',
        })
        self.assertNotIn('HandleLidSwitchDocked', login)

    def test_module_is_imported_and_the_unit_gets_store_paths(self):
        module = (ROOT / 'modules/m5-platform.nix').read_text()
        self.assertIn('systemd.services.aurora-m5-sleep-policy.wantedBy = [ "sysinit.target" ];', module)
        self.assertNotIn('system-sleep', module)
        self.assertIn('./m5-platform.nix', (ROOT / 'modules/aurora.nix').read_text())
        overlay = (ROOT / 'overlay.nix').read_text()
        package = overlay.split('aurora-m5-platform-config = final.stdenvNoCC.mkDerivation {', 1)[1].split('\n  };\n', 1)[0]
        unit = (FILES / 'aurora-m5-sleep-policy.service').read_text()
        for replaced in ('/usr/bin/sh', '/usr/bin/rm', '/usr/bin/grep', '/usr/bin/install',
                         '/usr/share/aurora-m5-platform-config', '/usr/share/doc'):
            self.assertIn('--replace-fail ' + replaced + ' ', package)
            self.assertIn(replaced, unit)

if __name__ == '__main__':
    unittest.main()
