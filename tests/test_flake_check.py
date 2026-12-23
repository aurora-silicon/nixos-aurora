"""scripts/flake-check fails when anything it evaluates or builds fails, and skips only checks that passed."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/flake-check'
loader = importlib.machinery.SourceFileLoader('flake_check', str(SCRIPT))
module = importlib.util.module_from_spec(importlib.util.spec_from_loader('flake_check', loader))
loader.exec_module(module)

PROFILES, LINT, MESA = (f'/nix/store/{digit * 32}-{name}.drv' for digit, name in (
    ('1', 'profiles'), ('2', 'lint'), ('3', 'mesa')))
EVALUATED = [{'attr': 'checks.profiles', 'drvPath': PROFILES}, {'attr': 'checks.lint', 'drvPath': LINT},
             {'attr': 'packages.mesa', 'drvPath': MESA}]
# Both commands record their arguments. "nix flake check" also records the flake it was given.
NIX = '''#!/bin/sh
echo "nix $*" >> "$LOG"
case $1 in
  flake) for last; do :; done; cat "${last#path:}/flake.nix" >> "$LOG.flake"; exit "$CHECK_STATUS";;
  build) exit "$BUILD_STATUS";;
esac
'''
EVAL_JOBS = '''#!/bin/sh
echo "nix-eval-jobs $*" >> "$LOG"
cat "$RESULTS"
exit "$EVAL_STATUS"
'''


class FlakeCheck(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.dir = Path(temporary.name)
        self.passed = self.dir / 'passed'
        for name, text in (('nix', NIX), ('nix-eval-jobs', EVAL_JOBS)):
            (self.dir / name).write_text(text)
            (self.dir / name).chmod(stat.S_IRWXU)

    def run_script(self, *arguments, results=EVALUATED, check=0, evaluation=0, build=0):
        """Return (status, builds) with both Nix commands replaced."""
        log = self.dir / 'log'
        log.unlink(missing_ok=True)
        (self.dir / 'results').write_text(''.join(json.dumps(result) + '\n' for result in results))
        environment = {'PATH': f'{self.dir}:{os.environ["PATH"]}', 'LOG': str(log), 'RESULTS': str(self.dir / 'results'),
                       'CHECK_STATUS': str(check), 'EVAL_STATUS': str(evaluation), 'BUILD_STATUS': str(build),
                       'GITHUB_OUTPUT': str(self.dir / 'output')}
        with patch.dict(os.environ, environment), contextlib.redirect_stdout(io.StringIO()), \
             contextlib.redirect_stderr(io.StringIO()) as self.errors:
            status = module.main(list(arguments))
        commands = log.read_text().splitlines()
        self.assertEqual(sum(command.startswith('nix flake check --no-build ') for command in commands), 1)
        self.assertEqual(sum(command.startswith('nix-eval-jobs ') for command in commands), 1)
        return status, [command.split()[3:] for command in commands if command.startswith('nix build ')]

    def test_builds_the_named_checks_from_the_evaluated_derivations(self):
        self.assertEqual(self.run_script('profiles', 'lint'), (0, [[f'{PROFILES}^*', f'{LINT}^*']]))

    def test_any_evaluation_error_fails_before_a_build(self):
        broken = {'attr': 'packages.fex', 'error': 'packages.aarch64-linux.fex is not a derivation'}
        for failure in ({'check': 1}, {'evaluation': 1}, {'results': [*EVALUATED, broken]}, {'results': []}):
            with self.subTest(failure):
                self.assertEqual(self.run_script('--passed', str(self.passed), 'profiles', **failure), (1, []))
                self.assertFalse(self.passed.exists())
        self.run_script('profiles', results=[*EVALUATED, broken])
        self.assertIn('packages.fex: ' + broken['error'], self.errors.getvalue())

    def test_an_unknown_check_fails(self):
        self.assertEqual(self.run_script('profiles', 'mesa'), (1, []))
        self.assertIn('no such check: mesa', self.errors.getvalue())

    def test_a_derivation_that_passed_is_not_built_again(self):
        arguments = '--passed', str(self.passed), 'profiles', 'lint'
        self.assertEqual(self.run_script(*arguments)[0], 0)
        self.assertEqual(self.passed.read_text().splitlines(), [PROFILES, LINT])
        self.assertEqual((self.dir / 'output').read_text(), 'built=true\n')
        self.assertEqual(self.run_script(*arguments), (0, []))
        self.assertEqual((self.dir / 'output').read_text(), 'built=true\n')
        # The same check with another derivation is built, and the older pass is kept.
        changed = PROFILES.replace('1' * 32, '4' * 32)
        results = [{'attr': 'checks.profiles', 'drvPath': changed}, *EVALUATED[1:]]
        self.assertEqual(self.run_script(*arguments, results=results), (0, [[f'{changed}^*']]))
        self.assertEqual(self.passed.read_text().splitlines(), [changed, PROFILES, LINT])

    def test_a_failed_build_fails_and_records_nothing(self):
        self.passed.write_text(LINT + '\n')
        status, builds = self.run_script('--passed', str(self.passed), 'profiles', 'lint', build=3)
        self.assertEqual((status, builds), (3, [[f'{PROFILES}^*']]))
        self.assertEqual(self.passed.read_text(), LINT + '\n')
        self.assertFalse((self.dir / 'output').exists())

    def test_the_list_of_passes_stays_short(self):
        self.passed.write_text('\n'.join(f'old-{number}' for number in range(module.KEEP)) + '\n')
        self.run_script('--passed', str(self.passed), 'profiles')
        kept = self.passed.read_text().splitlines()
        self.assertEqual((len(kept), kept[:2]), (module.KEEP, [PROFILES, 'old-0']))

    def test_nix_flake_check_still_gets_every_other_output(self):
        self.run_script('profiles')
        flake = (self.dir / 'log.flake').read_text()
        self.assertIn(f'inputs.aurora.url = "git+{ROOT.as_uri()}";', flake)
        self.assertIn('removeAttrs aurora.outputs [ "packages" "checks" ];', flake)
        for kind in module.PARALLEL:
            self.assertIn(f'{kind} = derivations "{kind}";', module.SELECT)

    def test_workers_fit_the_memory(self):
        self.assertEqual([module.workers(16, 32 << 10), module.workers(4, 16 << 10), module.workers(8, 4 << 10)],
                         [(11, 2606), (4, 3072), (1, 2560)])

    def test_the_workflow_names_existing_checks(self):
        workflow = (ROOT / '.github/workflows/checks.yml').read_text()
        command = workflow.split('scripts/flake-check --passed flake-checks-passed', 1)[1].split('- name:', 1)[0]
        names = re.findall(r'[\w-]+', command)
        self.assertGreater(len(names), 15)
        self.assertIn("if: steps.checks.outputs.built == 'true'", workflow)
        checks = (ROOT / 'checks/default.nix').read_text()
        self.assertEqual([n for n in names if not re.search(rf'\b{re.escape(n)}\b', checks)], [])


if __name__ == '__main__':
    unittest.main()
