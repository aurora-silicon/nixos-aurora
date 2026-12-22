"""main takes over a pull request's Nix outputs only when they are provably the same build."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location('reuse_pr_build', ROOT / 'scripts/reuse-pr-build.py')
reuse = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(reuse)
REPO = 'aurora-silicon/nixos-aurora'
RUN = 500
DRV = '/nix/store/' + 'a' * 32 + '-fex.drv'
OUT = '/nix/store/' + 'b' * 32 + '-fex'


class ReuseTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root, self.out = Path(temporary.name) / 'repo', Path(temporary.name) / 'out'
        self.out.mkdir()
        for name in ('.github/workflows/checks.yml', 'scripts/build', 'fex.nix'):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text('1\n')
        subprocess.run(['git', 'init', '-q', '-b', 'main', str(self.root)], check=True)
        self.test_merge = self.commit('test merge')
        # Another pull request landed in between; it does not touch this package.
        (self.root / 'other.nix').write_text('2\n')
        self.merge = self.commit('merge')
        self.expected = {'drvPath': DRV, 'outputs': [OUT]}
        self.build = [{'drvPath': DRV, 'outputs': {'out': OUT}}]
        self.names = {'closure.json': '{}', f'cache/{"b" * 32}.narinfo': f'StorePath: {OUT}\n',
                      'cache/nix-cache-info': 'StoreDir: /nix/store\n'}
        repository = {'full_name': REPO}
        self.pull = {'number': 7, 'merged_at': '2026-12-23T00:00:00Z', 'merge_commit_sha': self.merge,
                     'base': {'ref': 'main', 'repo': repository}, 'head': {'sha': 'c' * 40, 'repo': repository}}
        self.run_data = {'id': RUN, 'head_sha': 'c' * 40, 'event': 'pull_request', 'path': reuse.WORKFLOW,
                         'status': 'completed', 'conclusion': 'success', 'head_repository': repository}
        self.runs = [self.run_data]
        self.certificate = {
            'sourceRepositoryRef': 'refs/pull/7/merge', 'githubWorkflowTrigger': 'pull_request',
            'runInvocationURI': f'https://github.com/{REPO}/actions/runs/{RUN}/attempts/1',
            'sourceRepositoryDigest': self.test_merge, 'buildSignerDigest': self.test_merge}
        self.wrong_digest = None
        self.expired = self.corrupt = False
        self.size = 1000
        self.api_calls = 0

    def commit(self, message):
        git = ['git', '-C', str(self.root), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid']
        subprocess.run([*git, 'add', '-A'], check=True)
        subprocess.run([*git, 'commit', '-qm', message], check=True)
        return subprocess.check_output([*git, 'rev-parse', 'HEAD'], text=True).strip()

    def gh_json(self, route):
        self.api_calls += 1
        if route.endswith('/pulls'):
            return [self.pull]
        if '/runs?event=pull_request' in route:
            return {'workflow_runs': self.runs}
        self.assertIn(f'/runs/{RUN}/artifacts', route)
        item = {'name': 'nix-fex-closure', 'expired': self.expired, 'size_in_bytes': self.size}
        return {'total_count': 2, 'artifacts': [
            {**item, 'id': 9, 'digest': self.digest, 'created_at': '2'},
            {**item, 'id': 8, 'digest': 'sha256:older', 'created_at': '1'}]}

    def run_command(self, args, **options):
        if args[0] == 'git':
            if 'fetch' in args:  # The test merge is already in the fixture.
                return subprocess.CompletedProcess(args, 0, '')
            return self.real_run(args, **options)
        if args[:2] == ['gh', 'api']:
            self.assertTrue(args[2].endswith('/artifacts/9/zip'))
            options['stdout'].write(self.archive)
            return subprocess.CompletedProcess(args, 0)
        if args[:3] == ['gh', 'attestation', 'verify']:
            self.assertEqual(args[args.index('--signer-workflow') + 1], f'{REPO}/{reuse.WORKFLOW}')
            self.assertEqual(args[args.index('--source-ref') + 1], 'refs/pull/7/merge')
            if self.certificate is None:
                raise subprocess.CalledProcessError(1, args)
            entry = {'verificationResult': {'signature': {'certificate': self.certificate}}}
            return subprocess.CompletedProcess(args, 0, json.dumps([entry]))
        self.assertEqual(args[:3], ['nix', 'store', 'verify'])
        if self.corrupt:
            raise subprocess.CalledProcessError(1, args)
        return subprocess.CompletedProcess(args, 0)

    def attempt(self, package='fex', source=None):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            for name, data in {'build.json': json.dumps(self.build), **self.names}.items():
                archive.writestr(name, data)
        self.archive = stream.getvalue()
        self.digest = self.wrong_digest or 'sha256:' + hashlib.sha256(self.archive).hexdigest()
        self.real_run = subprocess.run
        usage = mock.Mock(free=1 << 40)
        with mock.patch.object(reuse, 'ROOT', self.root), mock.patch.object(reuse, 'gh_json', self.gh_json), \
                mock.patch.object(subprocess, 'run', self.run_command), \
                mock.patch('shutil.disk_usage', return_value=usage), \
                mock.patch.object(reuse, 'expected_output', return_value=self.expected):
            if source is None:
                source = json.dumps(reuse.find(REPO, self.merge))
            self.api_calls = 0
            return reuse.reuse(REPO, self.merge, source, package, self.out)

    def refused(self, reason, **options):
        with self.assertRaisesRegex(reuse.ERRORS, reason):
            self.attempt(**options)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_takes_over_the_outputs_although_main_moved_on(self):
        self.assertEqual(self.attempt(), (RUN, 7))
        self.assertEqual(json.loads((self.out / 'build.json').read_text()), self.build)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ['build.json', 'cache', 'closure.json'])
        self.assertEqual(self.api_calls, 0)

    def test_a_changed_workflow_or_script_builds(self):
        for name in ('.github/workflows/checks.yml', 'scripts/build'):
            with self.subTest(name):
                (self.root / name).write_text('changed\n')
                self.merge = self.pull['merge_commit_sha'] = self.commit(name)
                self.refused('changed on main')
                self.certificate['sourceRepositoryDigest'] = self.certificate['buildSignerDigest'] = self.merge

    def test_another_derivation_or_output_builds(self):
        self.expected = {'drvPath': DRV.replace('a', 'd'), 'outputs': [OUT]}
        self.refused('another derivation')
        self.expected = {'drvPath': DRV, 'outputs': [OUT, OUT + '-dev']}
        self.refused('another derivation')

    def test_a_build_without_an_export_builds(self):
        self.names = {'closure.json': '{}'}
        self.refused('exported no cache')

    def test_damaged_or_incomplete_contents_build(self):
        self.corrupt = True
        self.refused('returned non-zero')
        self.corrupt = False
        del self.names[f'cache/{"b" * 32}.narinfo']
        self.refused('omits a declared output')

    def test_unexpected_files_build(self):
        self.names['cache/../../evil'] = 'x'
        self.refused('Unsafe')

    def test_a_wrong_digest_or_size_builds(self):
        self.wrong_digest = 'sha256:' + '0' * 64
        self.refused('digest')
        self.wrong_digest, self.size = None, reuse.LIMIT + 1
        self.refused('too large')

    def test_an_expired_artifact_builds(self):
        self.expired = True
        self.refused('did not build this package')

    def test_only_this_runs_attestation_counts(self):
        good = dict(self.certificate)
        for name, value in (('sourceRepositoryRef', 'refs/pull/8/merge'), ('githubWorkflowTrigger', 'push'),
                            ('runInvocationURI', good['runInvocationURI'].replace(str(RUN), '501')),
                            ('buildSignerDigest', 'e' * 40), ('sourceRepositoryDigest', None)):
            with self.subTest(name):
                self.certificate = {**good, name: value}
                self.refused('no attestation')
        self.certificate = None
        self.refused('no attestation')

    def test_only_merged_pull_requests_of_this_repository_count(self):
        for change in ({'merged_at': None}, {'merge_commit_sha': 'f' * 40},
                       {'head': {'sha': 'c' * 40, 'repo': {'full_name': 'someone/nixos-aurora'}}},
                       {'head': {'sha': 'c' * 40, 'repo': None}},
                       {'base': {'ref': 'other', 'repo': {'full_name': REPO}}}):
            with self.subTest(change):
                good, self.pull = self.pull, {**self.pull, **change}
                self.refused('not the merge')
                self.pull = good

    def test_the_newest_run_must_have_succeeded(self):
        self.runs = [self.run_data, {**self.run_data, 'id': RUN + 1, 'conclusion': 'failure'}]
        self.refused('no successful build')
        self.runs = []
        self.refused('no successful build')

    def test_kernel_mesa_and_graphics_always_build(self):
        for package in reuse.ALWAYS_BUILT:
            self.refused('always builds', package=package, source='{}')

    def test_no_source_builds(self):
        self.refused('no pull request build', source='')

    def test_existing_output_is_kept(self):
        (self.out / 'build.json').write_text('mine')
        with self.assertRaisesRegex(reuse.NotReusable, 'in use'):
            self.attempt()
        self.assertEqual((self.out / 'build.json').read_text(), 'mine')


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.text = (ROOT / '.github/workflows/checks.yml').read_text()
        self.steps = self.text.split('steps: &package-steps\n', 1)[1].split('\n  pool:\n', 1)[0].split('\n      - ')

    def step(self, name):
        step, = (step for step in self.steps if f'name: {name}\n' in step)
        return step

    def test_the_lists_of_packages_that_always_build_agree(self):
        names = json.dumps(sorted(reuse.ALWAYS_BUILT), separators=(',', ':'))
        self.assertEqual(self.text.count(f"!contains(fromJSON('{names}'), matrix.package)"), 2)

    def test_a_reused_package_skips_every_build_step(self):
        for name in ('Load the Flatpak SDKs into the Nix store', 'Prepare build capacity for Firefox',
                     'Fetch pinned sources with verification and rate-limit backoff',
                     'Build the pinned Aurora hardware package', 'Record output identity and closure',
                     'Export an unsigned candidate cache'):
            self.assertRegex(self.step(name), r"if: (>-\s+)?steps\.reuse\.outputs\.reused != 'true'")

    def test_only_a_push_to_main_reuses(self):
        condition = "github.event_name == 'push' && github.ref == 'refs/heads/main'"
        self.assertIn(condition, self.step("Reuse the pull request's build"))
        self.assertIn(condition, self.text.split("name: Find the merged pull request's build\n")[1].split('- ')[0])

    def test_only_a_pull_request_may_go_without_an_attestation(self):
        step, = (step for step in self.steps if 'attest-build-provenance@' in step)
        self.assertIn("continue-on-error: ${{ github.event_name == 'pull_request' }}\n", step)
        self.assertRegex(step, re.escape('github.event.pull_request.head.repo.full_name == github.repository'))


if __name__ == '__main__':
    unittest.main()
