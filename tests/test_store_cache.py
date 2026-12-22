"""scripts/store-cache and verify-closure, and the checks.yml jobs that carry store paths with them."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
STORE_PATH = '/nix/store/' + 'a' * 32 + '-tool'


class StoreCacheTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.log = self.root / 'nix.log'
        nix = self.root / 'bin/nix'
        nix.parent.mkdir()
        nix.write_text('#!/bin/sh\nif [ "$1" = path-info ]; then exit "$NIX_ABSENT"; fi\n'
                       'printf "%s\\n" "$*" >> "$NIX_LOG"\nexit "$NIX_STATUS"\n')
        nix.chmod(0o755)

    def run_script(self, *args, status=0, absent=0, script='store-cache'):
        env = {**os.environ, 'PATH': f'{self.root}/bin:{os.environ["PATH"]}',
               'NIX_LOG': str(self.log), 'NIX_STATUS': str(status), 'NIX_ABSENT': str(absent)}
        result = subprocess.run(['bash', str(ROOT / 'scripts' / script), *args],
                                cwd=self.root, env=env, capture_output=True, text=True)
        return result, self.log.read_text().splitlines() if self.log.exists() else []

    def saved(self):
        directory = self.root / 'saved'
        directory.mkdir()
        (directory / 'nix-cache-info').write_text('StoreDir: /nix/store\n')
        (directory / ('a' * 32 + '.narinfo')).write_text(f'StorePath: {STORE_PATH}\nURL: nar/x.nar\n')
        return directory

    def test_a_missing_or_empty_directory_leaves_the_work_to_nix(self):
        (self.root / 'empty').mkdir()
        for name in ('missing', 'empty'):
            result, calls = self.run_script('load', name)
            self.assertEqual((result.returncode, calls), (0, []), result.stderr)

    def test_load_checks_signatures_unless_told_otherwise_and_frees_the_space(self):
        directory = self.saved()
        result, calls = self.run_script('load', 'saved')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, [f'copy --from file://{directory} {STORE_PATH}'])
        self.assertFalse(directory.exists())
        self.saved()
        _, calls = self.run_script('load', 'saved', '--no-check-sigs')
        self.assertEqual(calls[-1], f'copy --no-check-sigs --from file://{directory} {STORE_PATH}')

    def test_an_unusable_directory_warns_and_does_not_fail_the_job(self):
        directory = self.saved()
        result, _ = self.run_script('load', 'saved', status=1)
        self.assertEqual(result.returncode, 0)
        self.assertIn('::warning', result.stdout)
        self.assertFalse(directory.exists())

    def test_save_skips_paths_that_nix_never_needed(self):
        result, calls = self.run_script('save', 'new', STORE_PATH, absent=1)
        self.assertEqual((result.returncode, calls), (0, []))

    def test_save_reports_failure_and_never_mixes_with_an_older_directory(self):
        result, calls = self.run_script('save', 'new', STORE_PATH)
        self.assertEqual((result.returncode, calls),
                         (0, [f'copy --to file://{self.root}/new?compression=none {STORE_PATH}']))
        self.assertEqual(self.run_script('save', 'new', STORE_PATH, status=1)[0].returncode, 1)
        self.saved()
        self.assertEqual(self.run_script('save', 'saved', STORE_PATH)[0].returncode, 2)
        self.assertEqual(self.run_script('save', 'new')[0].returncode, 2)


    def verify(self, other, **kwargs):
        here = {'/nix/store/mesa': 'sha256-mesa', '/nix/store/glibc': 'sha256-glibc', '/nix/store/graphics': 'sha256-g'}
        for name, paths in (('here', {path: (value, 'graphics' in path) for path, value in here.items()}), ('other', other)):
            (self.root / name).write_text(json.dumps(
                {path: {'narHash': value, 'ultimate': built} for path, (value, built) in paths.items()}))
        self.log.unlink(missing_ok=True)
        return self.run_script('here', 'other', script='verify-closure', **kwargs)

    def test_only_what_the_other_job_built_needs_no_trust(self):
        result, calls = self.verify({'/nix/store/mesa': ('sha256-mesa', True), '/nix/store/glibc': ('sha256-glibc', False),
                                     '/nix/store/mesa-debug': ('sha256-debug', True)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, ['store verify /nix/store/glibc /nix/store/graphics',
                                 'store verify --no-trust /nix/store/mesa'])

    def test_another_hash_or_an_unrecorded_path_must_be_trusted_as_usual(self):
        for other in ({'/nix/store/mesa': ('sha256-other', True)}, {}):
            _, calls = self.verify(other)
            self.assertEqual(calls, ['store verify /nix/store/glibc /nix/store/graphics /nix/store/mesa'])

    def test_a_failed_verification_fails_the_job(self):
        self.assertNotEqual(self.verify({'/nix/store/mesa': ('sha256-mesa', True)}, status=2)[0].returncode, 0)
        (self.root / 'broken').write_text('{')
        self.assertNotEqual(self.run_script('here', 'broken', script='verify-closure')[0].returncode, 0)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        text = (ROOT / '.github/workflows/checks.yml').read_text()
        self.loads = re.findall(r'scripts/store-cache load (.+)', text)
        jobs = re.split(r'(?m)^  ([a-z]+):\n', text.split('\njobs:\n', 1)[1])
        self.jobs = dict(zip(jobs[1::2], jobs[2::2]))

    def step(self, job, name):
        return self.jobs[job].split(f'name: {name}\n', 1)[1].split('\n      - ', 1)[0]

    def test_only_unsigned_input_addressed_paths_skip_the_signature_check(self):
        self.assertEqual(self.loads, ['docs-tools --no-check-sigs', 'flatpak-sdks', 'mesa-build/cache --no-check-sigs'])

    def test_cache_keys_name_the_files_that_pin_the_content(self):
        for job, name, files in (
                ('hardware', 'Restore the pinned Flatpak SDKs', ('flatpak-gl/sdk-lock.json', 'flatpak-gl/sdk.nix')),
                ('documentation', "Restore the option browser's build tools", ('flake.lock', 'docs/site.nix'))):
            step = self.step(job, name)
            self.assertIn('uses: actions/cache/restore@', step)
            self.assertNotIn('restore-keys', step)
            self.assertIn('hashFiles(' + ', '.join(f"'{file}'" for file in files) + ')', step)
            for file in files:
                self.assertTrue((ROOT / file).is_file(), file)

    def test_pull_requests_only_read_the_large_caches(self):
        for job, collect, save, directory in (
                ('hardware', 'Collect the Flatpak SDKs for later runs', 'Save the Flatpak SDKs', 'flatpak-sdks'),
                ('documentation', 'Collect the build tools for later runs', 'Save the build tools', 'docs-tools')):
            self.assertRegex(self.step(job, collect), r"if: .* && github\.event_name != 'pull_request'\n")
            self.assertIn('uses: actions/cache/save@', self.step(job, save))
            self.assertIn(f"if: hashFiles('{directory}/nix-cache-info') != ''\n", self.step(job, save))

    def test_graphics_installs_the_mesa_build_of_the_same_run(self):
        self.assertIn('needs: [plan, mesa]\n', self.jobs['graphics'])
        self.assertIn('runs-on: *pool-runner\n', self.jobs['mesa'])
        for job in ('mesa', 'graphics'):
            self.assertIn(f'fromJSON(needs.plan.outputs.{job})', self.jobs[job])
            self.assertIn('steps: *package-steps\n', self.jobs[job])
        # A pattern, unlike a name, may match nothing; without a run-id only this run is searched.
        download = self.step('hardware', 'Download the Mesa build of this run')
        self.assertIn('pattern: nix-mesa-closure\n', download)
        self.assertNotIn('run-id', download)
        self.assertIn("|| matrix.package == 'mesa')\n", self.step('hardware', 'Export an unsigned candidate cache'))
        self.assertIn('scripts/verify-closure closure.json mesa-build/closure.json\n',
                      self.step('hardware', 'Record output identity and closure'))
        order = [self.jobs['hardware'].index(f'name: {name}\n') for name in (
            'Download the Mesa build of this run', 'Load the Mesa build into the Nix store',
            'Build the pinned Aurora hardware package')]
        self.assertEqual(order, sorted(order))


if __name__ == '__main__':
    unittest.main()
