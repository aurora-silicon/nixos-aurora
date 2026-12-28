import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('vm_plan', ROOT / 'scripts/vm-plan.py')
plan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plan)


def drvs(digit='1'):
    return {check: f'/nix/store/{digit * 32}-{check}.drv' for check in plan.CHECKS}


class VmPlanTests(unittest.TestCase):
    def run_main(self, event, caches, digit='1'):
        env = {'GITHUB_EVENT_NAME': event, 'GITHUB_REPOSITORY': 'o/r', 'GITHUB_SHA': 'a' * 40,
               'GITHUB_REF': 'refs/pull/7/merge' if event == 'pull_request' else 'refs/heads/main'}
        output = io.StringIO()
        answer = {'side_effect': caches} if isinstance(caches, Exception) else {
            'return_value': json.dumps([{'actions_caches': caches}])}
        with patch.dict(os.environ, env), patch.object(plan, 'derivations', return_value=drvs(digit)), \
             patch.object(plan.subprocess, 'check_output', **answer), \
             patch('sys.stdout', output), patch('sys.stderr', io.StringIO()):
            plan.main()
        return [row['check'] for row in json.loads(output.getvalue().removeprefix('vm='))]

    def entries(self, ref, checks=plan.CHECKS):
        return [{'ref': ref, 'key': plan.key(check, drvs()[check])} for check in checks]

    def test_a_pass_on_main_counts_for_the_same_derivation_only(self):
        caches = self.entries('refs/heads/main')
        self.assertEqual(self.run_main('push', caches), [])
        self.assertEqual(self.run_main('pull_request', caches), [])
        self.assertEqual(self.run_main('push', caches, digit='2'), list(plan.CHECKS))

    def test_a_pull_request_pass_counts_only_in_that_pull_request(self):
        caches = self.entries('refs/pull/7/merge', ['steam-packaging'])
        self.assertNotIn('steam-packaging', self.run_main('pull_request', caches))
        self.assertIn('steam-packaging', self.run_main('push', caches))
        self.assertIn('steam-packaging', self.run_main('pull_request', self.entries('refs/pull/8/merge')))

    def test_a_manual_run_and_a_failed_lookup_run_everything(self):
        self.assertEqual(self.run_main('workflow_dispatch', self.entries('refs/heads/main')), list(plan.CHECKS))
        self.assertEqual(self.run_main('push', subprocess.CalledProcessError(1, 'gh')), list(plan.CHECKS))

    def test_every_vm_test_exists_and_the_workflow_uses_the_plan(self):
        checks = (ROOT / 'checks/default.nix').read_text()
        for check in plan.CHECKS:
            self.assertRegex(checks, rf'(?m)^  {check} = ')
        workflow = (ROOT / '.github/workflows/checks.yml').read_text()
        self.assertIn('fromJSON(needs.plan.outputs.vm)', workflow)
        self.assertIn('key: ${{ matrix.vm.key }}', workflow)


if __name__ == '__main__':
    unittest.main()
