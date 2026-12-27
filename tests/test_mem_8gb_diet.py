"""Low-RAM (<= 9 GiB) memory diet module in modules/mem-8gb.nix."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODULES = ROOT / 'modules'


def settings(path):
    return [line for line in path.read_text().splitlines() if line and not line.startswith('#')]


class Mem8GBDietTests(unittest.TestCase):
    def test_module_wired_into_system_fixes_and_parity(self):
        system_fixes = (MODULES / 'system-fixes.nix').read_text()
        self.assertIn('./mem-8gb.nix', system_fixes)
        mod = (MODULES / 'mem-8gb.nix').read_text()
        for snippet in (
            'options.aurora.systemFixes.mem8gbDiet',
            'systemd.services.aurora-mem-8gb',
            'systemd.services.aurora-journald-8gb',
            'ConditionMemory = "<=9G";',
            'ConditionPathExists = "!/etc/aurora/no-mem-8gb";',
            'systemd/system-environment-generators/50-aurora-mem-8gb',
            'systemd/user-environment-generators/50-aurora-mem-8gb',
            '"kde-baloo.service" "localsearch-3.service" "tracker-miner-fs-3.service"',
        ):
            self.assertIn(snippet, mod)
        parity = (ROOT / 'checks/fedora-parity.nix').read_text()
        self.assertIn('config.systemd.services.aurora-mem-8gb.enable', parity)

    def test_config_file_contents(self):
        self.assertEqual(settings(MODULES / 'mthp-8gb.conf'), [
            'w- /sys/kernel/mm/transparent_hugepage/hugepages-32768kB/enabled - - - - madvise',
            'w- /sys/kernel/mm/transparent_hugepage/hugepages-2048kB/enabled - - - - madvise',
            'w- /sys/kernel/mm/transparent_hugepage/khugepaged/max_ptes_none - - - - 0',
        ])
        self.assertEqual(settings(MODULES / 'journald-8gb.conf'), [
            '[Journal]',
            'RuntimeMaxUse=32M',
            'RuntimeMaxFileSize=8M',
        ])
        self.assertEqual(settings(MODULES / 'aurora-indexer-8gb.conf'), [
            '[Unit]',
            'ConditionMemory=|>9G',
            'ConditionPathExists=|/etc/aurora/no-mem-8gb',
        ])

    def test_env_generator_behavior(self):
        gen = MODULES / '50-aurora-mem-8gb'
        subprocess.run(['sh', '-n', str(gen)], check=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            meminfo = root / 'meminfo'
            etc = root / 'etc'
            etc.mkdir()
            base_env = {
                'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
                'AURORA_MEM_8GB_MEMINFO': str(meminfo),
                'AURORA_MEM_8GB_ETC': str(etc),
            }
            meminfo.write_text('MemTotal:        7651440 kB\n')
            res = subprocess.run([str(gen)], capture_output=True, text=True, env=base_env, check=True)
            self.assertEqual(res.stdout.splitlines(), [
                'GLIBC_TUNABLES=glibc.malloc.hugetlb=0:glibc.malloc.arena_max=2:glibc.malloc.trim_threshold=65536',
                'MALLOC_ARENA_MAX=2',
                'MALLOC_TRIM_THRESHOLD_=65536',
            ])
            meminfo.write_text('MemTotal:       16777216 kB\n')
            res = subprocess.run([str(gen)], capture_output=True, text=True, env=base_env, check=True)
            self.assertEqual(res.stdout, '')


if __name__ == '__main__':
    unittest.main()
