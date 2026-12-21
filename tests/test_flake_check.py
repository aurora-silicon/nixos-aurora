"""scripts/flake-check builds the derivations nix flake check evaluated."""
import importlib.machinery
import importlib.util
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('flake_check', str(ROOT / 'scripts/flake-check'))
module = importlib.util.module_from_spec(importlib.util.spec_from_loader('flake_check', loader))
loader.exec_module(module)

LOG = """checking flake output 'checks'...
checking derivation checks.aarch64-linux.profiles...
derivation evaluated to /nix/store/70yf8jf2nv167dj0mnj4zm2a9b7hca0c-aurora-profile-evaluation.drv
checking derivation checks.x86_64-linux.userpages...
derivation evaluated to /nix/store/0dfp55wj7yrdsjkf6kd2s8nfs8swdn3j-other-system.drv
checking derivation packages.aarch64-linux.kernel...
derivation evaluated to /nix/store/8dyz5z8885wh67yfyi7vhpriczn7p3h9-linux.drv
"""


class FlakeCheck(unittest.TestCase):
    def test_only_this_systems_checks_are_taken(self):
        self.assertEqual(module.derivations(LOG.splitlines(), 'aarch64-linux'), {
            'profiles': '/nix/store/70yf8jf2nv167dj0mnj4zm2a9b7hca0c-aurora-profile-evaluation.drv'})

    def test_the_workflow_names_existing_checks(self):
        workflow = (ROOT / '.github/workflows/checks.yml').read_text()
        command = workflow.split('scripts/flake-check', 1)[1].split('- name:', 1)[0]
        names = re.findall(r'[\w-]+', command)
        self.assertGreater(len(names), 15)
        checks = (ROOT / 'checks/default.nix').read_text()
        self.assertEqual([n for n in names if not re.search(rf'\b{re.escape(n)}\b', checks)], [])


if __name__ == '__main__':
    unittest.main()
