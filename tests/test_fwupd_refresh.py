"""Verify fwupd-refresh.service time-sync ordering and retry settings in system-fixes.nix."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / 'modules' / 'system-fixes.nix'
CHECK = ROOT / 'checks' / 'clean-boot.nix'


class FwupdRefreshModuleTests(unittest.TestCase):
    def test_module_and_check_define_fwupd_refresh_retry(self):
        module_text = MODULE.read_text()
        self.assertIn('lib.mkIf config.services.fwupd.enable', module_text)
        self.assertIn('systemd.services.fwupd-refresh = {', module_text)
        self.assertIn('after = [ "time-sync.target" ];', module_text)
        self.assertIn('startLimitIntervalSec = lib.mkDefault 600;', module_text)
        self.assertIn('startLimitBurst = lib.mkDefault 3;', module_text)
        self.assertIn('Restart = lib.mkDefault "on-failure";', module_text)
        self.assertIn('RestartSec = lib.mkDefault "15s";', module_text)

        check_text = CHECK.read_text()
        self.assertIn('profile.config.systemd.services.fwupd-refresh', check_text)
        self.assertIn('!(profile.config.systemd.services ? fwupd-refresh)', check_text)

    def test_systemd_analyze_accepts_rendered_dropin_on_oneshot(self):
        if shutil.which('systemd-analyze') is None:
            self.skipTest('systemd-analyze not installed')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            unit = root / 'fwupd-refresh.service'
            unit.write_text(
                '[Unit]\n'
                'Description=Refresh fwupd metadata\n'
                'Wants=network-online.target\n'
                'After=network-online.target\n'
                '\n'
                '[Service]\n'
                'Type=oneshot\n'
                'TimeoutStartSec=300\n'
                'SuccessExitStatus=2 101\n'
                'ExecStart=/bin/true\n'
            )
            dropin_dir = root / 'fwupd-refresh.service.d'
            dropin_dir.mkdir()
            (dropin_dir / 'overrides.conf').write_text(
                '[Unit]\n'
                'After=time-sync.target\n'
                'StartLimitIntervalSec=600\n'
                'StartLimitBurst=3\n'
                '\n'
                '[Service]\n'
                'Restart=on-failure\n'
                'RestartSec=15s\n'
                'StateDirectory=fwupd\n'
                'StandardError=inherit\n'
            )
            res = subprocess.run(
                ['systemd-analyze', 'verify', str(unit)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)


if __name__ == '__main__':
    unittest.main()
