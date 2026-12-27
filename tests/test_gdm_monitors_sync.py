from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'pkgs/aurora-gnome-topbar/aurora-gdm-monitors-sync'
MODULE = ROOT / 'modules/aurora.nix'


class GdmMonitorsSyncTests(unittest.TestCase):
    def test_monitors_sync_uses_only_the_systems_python(self):
        self.assertEqual(SCRIPT.read_text().splitlines()[0], '#!/usr/bin/python3 -I')

    def test_logout_sync_uses_root_template_unit(self):
        text = MODULE.read_text(encoding='utf-8')
        user_match = re.search(
            r'systemd\.services\."user@"\s*=\s*lib\.mkIf\s+config\.services\.displayManager\.gdm\.enable\s*\{(.*?)\n    \};',
            text,
            re.DOTALL,
        )
        self.assertIsNotNone(user_match, 'missing systemd.services."user@" declaration')
        user_block = user_match.group(1)
        self.assertIn('"aurora-gdm-monitors-sync-logout@%i.service"', user_block)
        self.assertIn('aurora-gdm-monitors-sync --uid %i', user_block)
        self.assertNotIn('ExecStopPost', user_block)

        logout_match = re.search(
            r'systemd\.services\."aurora-gdm-monitors-sync-logout@"\s*=\s*lib\.mkIf\s+config\.services\.displayManager\.gdm\.enable\s*\{(.*?)\n    \};',
            text,
            re.DOTALL,
        )
        self.assertIsNotNone(logout_match, 'missing systemd.services."aurora-gdm-monitors-sync-logout@" declaration')
        logout_block = logout_match.group(1)
        self.assertIn('bindsTo = [ "user@%i.service" ];', logout_block)
        self.assertIn('after = [ "user@%i.service" ];', logout_block)
        self.assertIn('Type = "oneshot";', logout_block)
        self.assertIn('RemainAfterExit = true;', logout_block)
        self.assertIn('ExecStart = "${pkgs.coreutils}/bin/true";', logout_block)
        self.assertIn('ExecStop = "-${pkgs.aurora-gnome-topbar}/libexec/aurora-gdm-monitors-sync --from-uid %i";', logout_block)
        self.assertNotIn('User =', logout_block)

        if shutil.which('systemd-analyze'):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                sysdir = root / 'usr/lib/systemd/system'
                (sysdir / 'user@.service.d').mkdir(parents=True)
                (root / 'usr/bin').mkdir(parents=True)
                (root / 'usr/libexec').mkdir(parents=True)
                (sysdir / 'user@.service').write_text(
                    '[Unit]\nDescription=User Manager for UID %i\n\n'
                    '[Service]\nUser=%i\nExecStart=/usr/bin/true\n',
                    encoding='utf-8',
                )
                for stub in ('sysinit.target', 'basic.target', 'shutdown.target', 'system.slice', '-.slice'):
                    (sysdir / stub).write_text('[Unit]\nDefaultDependencies=no\n', encoding='utf-8')
                (sysdir / 'user@.service.d/overrides.conf').write_text(
                    '[Unit]\nWants=aurora-gdm-monitors-sync-logout@%i.service\n\n'
                    '[Service]\nExecStartPre=+-/usr/libexec/aurora-gdm-monitors-sync --uid %i\n',
                    encoding='utf-8',
                )
                (sysdir / 'aurora-gdm-monitors-sync-logout@.service').write_text(
                    '[Unit]\nDescription=Sync monitors.xml to the GDM greeter when UID %i logs out\n'
                    'BindsTo=user@%i.service\nAfter=user@%i.service\n\n'
                    '[Service]\nType=oneshot\nRemainAfterExit=yes\n'
                    'ExecStart=/usr/bin/true\n'
                    'ExecStop=-/usr/libexec/aurora-gdm-monitors-sync --from-uid %i\n',
                    encoding='utf-8',
                )
                for exe in (root / 'usr/bin/true', root / 'usr/libexec/aurora-gdm-monitors-sync'):
                    exe.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
                    exe.chmod(0o755)
                res = subprocess.run(
                    ['systemd-analyze', f'--root={root}', '--man=no', 'verify',
                     'aurora-gdm-monitors-sync-logout@1000.service', 'user@1000.service'],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == '__main__':
    unittest.main()
