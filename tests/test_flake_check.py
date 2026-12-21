"""scripts/flake-check fails when either of its two commands fails."""
import importlib.machinery
import importlib.util
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('flake_check', str(ROOT / 'scripts/flake-check'))
module = importlib.util.module_from_spec(importlib.util.spec_from_loader('flake_check', loader))
loader.exec_module(module)

LARGE, SMALL = 64 << 30, 16 << 30


class FlakeCheck(unittest.TestCase):
    def run_script(self, memory, check=0, build=0):
        """Return (status, events) with both nix commands replaced."""
        events = []

        class Process:
            def __init__(self, command):
                self.name = command[1]
                self.command = command
                events.append(f'start {self.name}')

            def wait(self):
                self.returncode = check if self.name == 'flake' else build
                events.append(f'wait {self.name}')
                return self.returncode

        return module.main(['profiles'], memory=memory, start=Process), events

    def test_a_large_machine_starts_both_before_waiting(self):
        status, events = self.run_script(LARGE)
        self.assertEqual((status, events[:2]), (0, ['start flake', 'start build']))

    def test_a_small_machine_checks_first(self):
        status, events = self.run_script(SMALL)
        self.assertEqual((status, events[:3]), (0, ['start flake', 'wait flake', 'start build']))
        status, events = self.run_script(SMALL, check=1)
        self.assertEqual((status, events), (1, ['start flake', 'wait flake']))

    def test_either_failure_fails_the_job(self):
        for memory in (LARGE, SMALL):
            self.assertEqual(self.run_script(memory, check=3)[0], 3)
            self.assertEqual(self.run_script(memory, build=4)[0], 4)

    def test_the_workflow_names_existing_checks(self):
        workflow = (ROOT / '.github/workflows/checks.yml').read_text()
        command = workflow.split('scripts/flake-check', 1)[1].split('- name:', 1)[0]
        names = re.findall(r'[\w-]+', command)
        self.assertGreater(len(names), 15)
        checks = (ROOT / 'checks/default.nix').read_text()
        self.assertEqual([n for n in names if not re.search(rf'\b{re.escape(n)}\b', checks)], [])


if __name__ == '__main__':
    unittest.main()
