"""2 MiB contpte mTHP tmpfiles drop-in in modules/platform.nix."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODULES = ROOT / 'modules'


class Mthp2mTmpfilesTests(unittest.TestCase):
    def test_mthp_2m_tmpfiles_dropin(self):
        # 16 KiB Apple Silicon kernels: demote 32 MiB PMD THP to madvise,
        # enable 2 MiB contpte mTHP unconditionally, and cap khugepaged
        # empty-PTE collapse at 256 without touching global THP or 64 KiB mTHP.
        lines = [
            line for line in (MODULES / '99-aurora-mthp-2m.conf').read_text().splitlines()
            if line and not line.startswith('#')
        ]
        self.assertEqual(lines, [
            'w- /sys/kernel/mm/transparent_hugepage/hugepages-32768kB/enabled - - - - madvise',
            'w- /sys/kernel/mm/transparent_hugepage/hugepages-2048kB/enabled - - - - always',
            'w- /sys/kernel/mm/transparent_hugepage/khugepaged/max_ptes_none - - - - 256',
        ])
        platform = (MODULES / 'platform.nix').read_text()
        block = platform.split('name = "aurora-mthp-2m";', 1)[1].split('};', 1)[0]
        self.assertIn('destination = "/lib/tmpfiles.d/99-aurora-mthp-2m.conf";', block)
        self.assertIn('text = builtins.readFile ./99-aurora-mthp-2m.conf;', block)
        self.assertIn('systemd.tmpfiles.packages = [ mthp2mTmpfiles ];', platform)
        self.assertIn('"aurora-mthp-2m"', (ROOT / 'checks' / 'fedora-parity.nix').read_text())


if __name__ == '__main__':
    unittest.main()
