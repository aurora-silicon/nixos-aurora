from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'pkgs/aurora-gnome-topbar/aurora-gdm-monitors-sync'


class GdmMonitorsSyncTests(unittest.TestCase):
    def test_monitors_sync_uses_only_the_systems_python(self):
        self.assertEqual(SCRIPT.read_text().splitlines()[0], '#!/usr/bin/python3 -I')


if __name__ == '__main__':
    unittest.main()
